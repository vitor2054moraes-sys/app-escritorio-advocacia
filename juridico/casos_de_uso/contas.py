"""Contas e acesso: primeiro administrador, usuários, entrar e sair, sessões, troca de senha.

- **Primeiro acesso:** sem administrador ativo, o app grava um código de uso único em `primeiro-acesso.txt` na pasta
  local (fora do git e do OneDrive). Quem está no computador lê o código e cria o 1º administrador.
- **Usuários** são criados pelo administrador com uma senha PROVISÓRIA (mostrada uma vez, vale SENHA_PROVISORIA_HORAS),
  trocada no 1º login. O administrador pode gerar uma provisória nova (derruba as sessões da pessoa).
- **Entrar** não revela se a conta existe: e-mail sem conta, senha errada, provisória vencida e conta desativada
  respondem igual, no mesmo tempo (scrypt sempre roda), com o mesmo limite de tentativas (pelo HMAC do e-mail — o
  e-mail não é guardado). A tentativa é gravada ANTES do scrypt, na mesma transação que conta (sem corrida), e há um
  teto geral de falhas por minuto.
- **Segundo fator (TOTP), obrigatório para todos** (`segundo_fator.py`): senha certa de quem já tem o fator → DESAFIO
  (uso único, DESAFIO_MINUTOS, DESAFIO_TENTATIVAS) → código do aplicativo ou de recuperação → sessão. Quem ainda não
  cadastrou entra com a senha numa sessão que SÓ serve para cadastrar o fator (`cadastrar_segundo_fator`).
- **Sessão:** dois segredos — o token no cookie (HttpOnly, SameSite=Strict) e a CHAVE DE PEDIDO, que a tela guarda no
  sessionStorage (isolado por origem, com a porta) e manda no cabeçalho em todo pedido. Cookie de 127.0.0.1 vale para
  qualquer porta; sem a chave, o cookie sozinho não abre a sessão. No banco, só o SHA-256 dos dois.
Toda ação vai para a auditoria, sem e-mail nem nome.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import queue
import re
import secrets
import threading
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import and_, delete, func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from .. import config
from ..dominio import documentos
from ..dominio.papeis import PAPEIS_USUARIO
from ..infra import chaves, cofre, relogio, senhas, totp
from ..infra.auditoria import Auditoria
from ..infra.banco import Banco, serializar_escrita
from ..infra.mensagens import CaixaLocal, Mensagem
from ..locais import Local
from .segundo_fator import BLOQUEIO_TOTP, SegundoFator

log = logging.getLogger("juridico")
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
CODIGO = re.compile(r"^[0-9A-F]{6}-[0-9A-F]{6}-[0-9A-F]{6}$")
CHAVE_PRIMEIRO_ACESSO = "primeiro-acesso"
SENHA_PROVISORIA_HORAS = 72
MAX_FALHAS_GLOBAL_POR_MIN = 30
# o teto geral por minuto é POR GRUPO: pedidos de cadastro/esqueci/redefinir (que dão certo e não são apagados) não
# podem travar o login de todo mundo, e vice-versa
GRUPOS_DE_LIMITE = (("login:", "2fa:", "troca:", "primeiro-acesso"), ("cadastro:", "esqueci:", "redefinir:"))
REDEFINICAO_MINUTOS = 30
CADASTRO_MINUTOS = 120          # o link de confirmação do cadastro do cliente
VERSAO_TERMO = "2026-11-28-rascunho"   # web_simples/termo.html (rascunho para revisão jurídica)
DESAFIO_MINUTOS = 5
DESAFIO_TENTATIVAS = 5


class ErroConta(ValueError):
    status_http = 422


class NaoAutorizado(ErroConta):
    status_http = 401


class Proibido(ErroConta):
    status_http = 403


class MuitasTentativas(ErroConta):
    status_http = 429

    def __init__(self, msg: str, geral: bool = False):
        super().__init__(msg)
        self.geral = geral      # True = o teto GERAL do grupo (não é culpa desta conta: não derruba sessão nem avisa)


@dataclass(frozen=True)
class Usuario:
    id: str
    nome: str
    papel: str
    trocar_senha: bool
    areas: frozenset
    cadastrar_segundo_fator: bool      # sem default de propósito: quem cria o Usuario tem de dizer (falha fechada)
    guia_visto: bool = False           # o guia de primeiro acesso já foi visto NESTA conta (sessão 17)

    @property
    def titular_tipo(self) -> str:
        return "cliente" if self.papel == "cliente" else "usuario"


@dataclass(frozen=True)
class Sessao:
    token: str          # vai no cookie
    chave: str          # vai no cabeçalho X-Advocacia-Chave (a tela guarda no sessionStorage)
    usuario: Usuario


@dataclass(frozen=True)
class Desafio:
    """Senha certa de quem tem segundo fator: falta o código. O token vai para a tela (só na memória da página)."""
    token: str


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _email(email: str) -> str:
    e = (email or "").strip().lower()
    if not EMAIL.match(e):
        raise ErroConta("e-mail inválido")
    return e


class Contas:
    def __init__(self, banco: Banco, auditoria: Auditoria, local: Local, chave_dados: bytes, entregador=None):
        self.banco = banco
        self.auditoria = auditoria
        self.local = local
        self._chave_dados = chave_dados
        self._entregador = entregador or CaixaLocal(local.raiz / "caixa-de-saida")
        self.fator = SegundoFator(banco, chave_dados)
        # mensagens saem por uma fila, fora do caminho da resposta: o tempo de "esqueci" e do cadastro não depende de
        # haver conta (nem de o SMTP estar lento ou fora do ar)
        self._fila: queue.Queue = queue.Queue()
        self._carteiro: threading.Thread | None = None
        self._trava_carteiro = threading.Lock()

    # ---------------------------------------------------------------- limite de tentativas (sem corrida)
    def _tentativa(self, chave: str) -> None:
        """Conta e grava a tentativa NA MESMA transação (uma por vez: BEGIN IMMEDIATE no SQLite, trava no PostgreSQL), ANTES de conferir a senha.
        Passou do limite (por chave ou no geral do grupo dela): MuitasTentativas, sem nem rodar o scrypt."""
        t = self.banco.t("tentativas_login")
        agora = relogio.agora()
        janela = relogio.iso(agora - timedelta(minutes=config.LOGIN_JANELA_MIN))
        minuto = relogio.iso(agora - timedelta(minutes=1))
        grupo = next((g for g in GRUPOS_DE_LIMITE if chave.startswith(g)), (chave,))
        with self.banco.transacao() as c:
            serializar_escrita(c, "tentativas_login")         # PostgreSQL: conta e grava uma de cada vez
            por_chave = c.execute(select(func.count()).select_from(t).where(
                and_(t.c.chave_hmac == chave, t.c.em >= janela))).scalar()
            geral = c.execute(select(func.count()).select_from(t).where(
                and_(t.c.em >= minuto, or_(*[t.c.chave_hmac.like(p + "%") for p in grupo])))).scalar()
            if por_chave >= config.LOGIN_MAX_FALHAS or geral >= MAX_FALHAS_GLOBAL_POR_MIN:
                raise MuitasTentativas(f"muitas tentativas; espere {config.LOGIN_JANELA_MIN} minutos",
                                       geral=por_chave < config.LOGIN_MAX_FALHAS)
            c.execute(insert(t).values(chave_hmac=chave, em=relogio.iso(agora)))
            c.execute(delete(t).where(t.c.em < relogio.iso(agora - timedelta(days=1))))

    def _limpar_tentativas(self, c, chave: str) -> None:
        t = self.banco.t("tentativas_login")
        c.execute(delete(t).where(t.c.chave_hmac == chave))

    def _apagar_desafios(self, c, tipo: str, tid: str) -> None:
        """Login pela metade (senha certa, esperando o código) não sobrevive a troca de senha, fator zerado etc."""
        d = self.banco.t("desafios_login")
        c.execute(delete(d).where(and_(d.c.titular_tipo == tipo, d.c.titular_id == tid)))

    def _primeira_vez_na_janela(self, chave: str) -> bool:
        """True só na 1ª vez dentro de LOGIN_JANELA_MIN (para um aviso não virar enxurrada na caixa da pessoa)."""
        t = self.banco.t("tentativas_login")
        agora = relogio.agora()
        with self.banco.transacao() as c:
            if c.execute(select(t.c.em).where(and_(t.c.chave_hmac == chave, t.c.em >= relogio.iso(
                    agora - timedelta(minutes=config.LOGIN_JANELA_MIN))))).first():
                return False
            c.execute(insert(t).values(chave_hmac=chave, em=relogio.iso(agora)))
        return True

    def _auditar(self, acao: str, ator_id: str | None = None, ator_tipo: str = "sistema", **detalhe) -> None:
        with self.banco.transacao() as c:
            self.auditoria.registrar(c, ator_tipo=ator_tipo, ator_id=ator_id, acao=acao, detalhe=detalhe or None)

    # ---------------------------------------------------------------- primeiro acesso
    def primeiro_acesso_pendente(self) -> bool:
        u = self.banco.t("usuarios")
        with self.banco.leitura() as c:
            n = c.execute(select(func.count()).select_from(u).where(and_(u.c.papel == "admin", u.c.ativo == 1))).scalar()
        return n == 0

    def garantir_codigo_primeiro_acesso(self) -> bool:
        """Grava o código se falta administrador e o arquivo não existe. True = há código esperando."""
        if not self.primeiro_acesso_pendente():
            self.local.primeiro_acesso.unlink(missing_ok=True)
            return False
        if not self.local.primeiro_acesso.exists():
            self.local.raiz.mkdir(parents=True, exist_ok=True)
            codigo = "-".join(secrets.token_hex(3).upper() for _ in range(3))
            self.local.primeiro_acesso.write_text(
                f"Código do primeiro acesso (uso único): {codigo}\n"
                "Abra o app neste computador e crie o administrador com ele. Este arquivo some depois.\n",
                encoding="utf-8")
        return True

    def _codigo_guardado(self) -> str | None:
        try:
            texto = self.local.primeiro_acesso.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        m = re.search(r"([0-9A-F]{6}-[0-9A-F]{6}-[0-9A-F]{6})", texto)
        return m.group(1) if m else None

    def criar_primeiro_admin(self, codigo: str, nome: str, email: str, senha: str) -> Usuario:
        self._tentativa(CHAVE_PRIMEIRO_ACESSO)
        guardado = self._codigo_guardado()
        dado = (codigo or "").strip().upper()
        if not self.primeiro_acesso_pendente() or not guardado or not CODIGO.match(dado) or \
                not hmac.compare_digest(guardado.encode("ascii"), dado.encode("ascii")):
            self._auditar("conta.falha_primeiro_acesso")
            raise NaoAutorizado("código do primeiro acesso inválido")
        e = _email(email)
        problemas = senhas.problemas(senha, e, nome)
        if problemas:
            raise ErroConta("; ".join(problemas))
        uid = self._inserir_usuario(nome, e, "admin", senhas.gerar_hash(senha), trocar_senha=False, ator=None,
                                    so_sem_admin=True)
        with self.banco.transacao() as c:
            self._limpar_tentativas(c, CHAVE_PRIMEIRO_ACESSO)
        self.local.primeiro_acesso.unlink(missing_ok=True)
        return self.usuario(uid)

    # ---------------------------------------------------------------- usuários (administrador)
    def _so_admin(self, ator: Usuario) -> None:
        if ator.papel != "admin":
            raise Proibido("só o administrador gerencia usuários")

    def _areas_validas(self, c, papel: str, areas: list[str]) -> list[str]:
        pedidas = sorted(set(areas or []))
        if pedidas and papel not in ("advogado", "assistente"):
            raise ErroConta("só advogado e assistente têm áreas")
        t_areas = self.banco.t("areas")
        validas = {r.codigo for r in c.execute(select(t_areas.c.codigo).where(t_areas.c.ativa == 1))}
        if not set(pedidas) <= validas:
            raise ErroConta(f"área desconhecida: {', '.join(sorted(set(pedidas) - validas))}")
        return pedidas

    def _inserir_usuario(self, nome: str, email: str, papel: str, senha_hash: str, trocar_senha: bool,
                         ator: Usuario | None, oab_numero: str | None = None, oab_uf: str | None = None,
                         areas: list[str] | None = None, so_sem_admin: bool = False) -> str:
        """Usuário e áreas numa transação só: área inválida não deixa usuário criado pela metade.
        `so_sem_admin` (primeiro acesso): confere DENTRO da transação (BEGIN IMMEDIATE) que ainda não há administrador
        ativo — dois pedidos juntos com o mesmo código não criam dois."""
        u, t_ua = self.banco.t("usuarios"), self.banco.t("advogado_areas")
        uid = str(uuid.uuid4())
        agora = relogio.iso(relogio.agora())
        with self.banco.transacao() as c:
            pedidas = self._areas_validas(c, papel, areas or [])
            if so_sem_admin:
                serializar_escrita(c, "usuarios")             # PostgreSQL: só um primeiro acesso confere por vez
            if so_sem_admin and c.execute(select(u.c.id).where(and_(u.c.papel == "admin", u.c.ativo == 1))).first():
                raise NaoAutorizado("código do primeiro acesso inválido")
            if c.execute(select(u.c.id).where(u.c.email == email)).first():
                raise ErroConta("já existe um usuário com esse e-mail")
            cl = self.banco.t("clientes")
            if c.execute(select(cl.c.id).where(and_(cl.c.email_hmac == self._email_hmac(email),
                                                    cl.c.anonimizado_em.is_(None)))).first():
                raise ErroConta("esse e-mail já é de uma conta de cliente: use outro para a equipe")
            c.execute(insert(u).values(id=uid, nome=nome.strip(), email=email, papel=papel, oab_numero=oab_numero,
                                       oab_uf=oab_uf, senha_hash=senha_hash, trocar_senha=int(trocar_senha),
                                       senha_definida_em=agora, criado_em=agora))
            for a in pedidas:
                c.execute(insert(t_ua).values(usuario_id=uid, area_codigo=a))
            self.auditoria.registrar(c, ator_tipo="usuario" if ator else "sistema", ator_id=ator.id if ator else None,
                                     acao="usuario.criado", detalhe={"usuario_id": uid, "papel": papel, "areas": pedidas})
        return uid

    def criar_usuario(self, ator: Usuario, nome: str, email: str, papel: str, oab_numero: str | None = None,
                      oab_uf: str | None = None, areas: list[str] | None = None) -> tuple[Usuario, str]:
        """Devolve (usuário, senha provisória). A senha aparece só aqui; a troca é obrigatória no 1º login."""
        self._so_admin(ator)
        if papel not in PAPEIS_USUARIO:
            raise ErroConta(f"papel deve ser um de {PAPEIS_USUARIO}")
        if not (nome or "").strip():
            raise ErroConta("informe o nome")
        if papel == "advogado" and not ((oab_numero or "").strip() and re.fullmatch(r"[A-Z]{2}", (oab_uf or "").upper())):
            raise ErroConta("advogado precisa do número e da UF da OAB")
        provisoria = senhas.senha_provisoria()
        uid = self._inserir_usuario(nome, _email(email), papel, senhas.gerar_hash(provisoria), trocar_senha=True,
                                    ator=ator, oab_numero=(oab_numero or "").strip() or None,
                                    oab_uf=(oab_uf or "").upper() or None, areas=areas)
        return self.usuario(uid), provisoria

    def nova_senha_provisoria(self, ator: Usuario, uid: str) -> str:
        """O administrador gera outra provisória (a pessoa esqueceu ou a anterior venceu): derruba as sessões dela."""
        self._so_admin(ator)
        u = self.banco.t("usuarios")
        provisoria = senhas.senha_provisoria()
        novo_hash = senhas.gerar_hash(provisoria)        # fora da transação: o scrypt não segura a trava de escrita
        agora = relogio.iso(relogio.agora())
        with self.banco.transacao() as c:
            feito = c.execute(update(u).where(and_(u.c.id == uid, u.c.ativo == 1)).values(
                senha_hash=novo_hash, trocar_senha=1, senha_definida_em=agora)).rowcount
            if feito != 1:
                raise ErroConta("usuário não encontrado ou desativado")
            self._encerrar_sessoes(c, uid)
            self._apagar_desafios(c, "usuario", uid)
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=ator.id, acao="usuario.senha_provisoria",
                                     detalhe={"usuario_id": uid})
        self._avisar("usuario", uid, "Senha provisória nova",
                     "O administrador gerou uma senha provisória nova para a sua conta (vale 72 horas).")
        return provisoria

    def definir_areas(self, ator: Usuario, uid: str, areas: list[str]) -> Usuario:
        self._so_admin(ator)
        t_ua, u = self.banco.t("advogado_areas"), self.banco.t("usuarios")
        with self.banco.transacao() as c:
            alvo = c.execute(select(u.c.papel).where(u.c.id == uid)).first()
            if alvo is None:
                raise ErroConta("usuário não encontrado")
            if alvo.papel not in ("advogado", "assistente"):
                raise ErroConta("só advogado e assistente têm áreas")
            pedidas = self._areas_validas(c, alvo.papel, areas)
            c.execute(delete(t_ua).where(t_ua.c.usuario_id == uid))
            for a in pedidas:
                c.execute(insert(t_ua).values(usuario_id=uid, area_codigo=a))
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=ator.id, acao="usuario.areas",
                                     detalhe={"usuario_id": uid, "areas": pedidas})
        return self.usuario(uid)

    def _encerrar_sessoes(self, c, uid: str, exceto_token: str | None = None, tipo: str = "usuario") -> None:
        s = self.banco.t("sessoes")
        cond = and_(s.c.titular_tipo == tipo, s.c.titular_id == uid, s.c.encerrada_em.is_(None))
        if exceto_token:
            cond = and_(cond, s.c.token_sha256 != _sha(exceto_token))
        c.execute(update(s).where(cond).values(encerrada_em=relogio.iso(relogio.agora())))

    def desativar(self, ator: Usuario, uid: str) -> None:
        self._so_admin(ator)
        if uid == ator.id:
            raise ErroConta("não dá para desativar a si mesmo")
        u = self.banco.t("usuarios")
        with self.banco.transacao() as c:
            if c.execute(update(u).where(u.c.id == uid).values(ativo=0)).rowcount != 1:
                raise ErroConta("usuário não encontrado")
            self._encerrar_sessoes(c, uid)
            self._apagar_desafios(c, "usuario", uid)
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=ator.id, acao="usuario.desativado",
                                     detalhe={"usuario_id": uid})

    def listar(self, ator: Usuario) -> list[dict]:
        self._so_admin(ator)
        u, ua = self.banco.t("usuarios"), self.banco.t("advogado_areas")
        with self.banco.leitura() as c:
            areas: dict[str, list[str]] = {}
            for r in c.execute(select(ua)):
                areas.setdefault(r.usuario_id, []).append(r.area_codigo)
            return [{"id": r.id, "nome": r.nome, "email": r.email, "papel": r.papel, "ativo": bool(r.ativo),
                     "oab": f"{r.oab_numero}/{r.oab_uf}" if r.oab_numero else None, "areas": sorted(areas.get(r.id, [])),
                     "trocar_senha": bool(r.trocar_senha), "segundo_fator": self.fator.confirmado(c, "usuario", r.id)}
                    for r in c.execute(select(u).order_by(u.c.nome)).all()]

    def usuario(self, uid: str) -> Usuario:
        u, ua = self.banco.t("usuarios"), self.banco.t("advogado_areas")
        with self.banco.leitura() as c:
            r = c.execute(select(u).where(u.c.id == uid)).first()
            if r is None:
                raise ErroConta("usuário não encontrado")
            areas = frozenset(x.area_codigo for x in c.execute(select(ua.c.area_codigo).where(ua.c.usuario_id == uid)))
            sem_fator = not self.fator.confirmado(c, "usuario", uid)
            visto = self._guia_visto(c, "usuario", uid)
        return Usuario(r.id, r.nome, r.papel, bool(r.trocar_senha), areas, sem_fator, visto)

    def prova_da_copia(self, r: dict, ator: Usuario | None = None) -> None:
        """Registra a prova da cópia de segurança. Se a automática falhou, avisa os administradores por e-mail (sem dado de cliente)."""
        u = self.banco.t("usuarios")
        with self.banco.transacao() as c:
            self.auditoria.registrar(c, ator_tipo="usuario" if ator else "sistema", ator_id=ator.id if ator else None, acao="copia.provada",
                                     detalhe={"copia": r["copia"], "ok": r["ok"]})
            emails = [x.email for x in c.execute(select(u.c.email).where(and_(u.c.papel == "admin", u.c.ativo == 1)))]
        if not r["ok"] and ator is None:
            for email in emails:
                self.enviar(email, "A cópia de segurança não passou na prova",
                            f"O sistema restaurou a cópia de segurança {r['copia']} num lugar à parte, e ela não passou: {r['motivo']}.\n\n"
                            "O site continua funcionando. Entre como administrador, faça uma cópia nova em Casos e prove de novo. Se falhar outra vez, "
                            "chame quem cuida do computador antes de precisar da cópia.")

    def para_resumo(self, uid: str) -> tuple[Usuario, str] | None:
        """A pessoa da equipe e o e-mail dela, para o resumo da manhã. None: conta desativada ou que não existe."""
        u = self.banco.t("usuarios")
        with self.banco.leitura() as c:
            r = c.execute(select(u.c.email, u.c.ativo).where(u.c.id == uid)).first()
        return (self.usuario(uid), r.email) if r is not None and r.ativo else None

    # ---------------------------------------------------------------- entrar, sessão, sair
    def _chave_email(self, email: str) -> str:
        return "login:" + chaves.hmac_hex(self._chave_dados, "login:" + (email or "").strip().lower())

    def _provisoria_vencida(self, r) -> bool:
        if not r.trocar_senha:
            return False
        return relogio.de_iso(r.senha_definida_em) + timedelta(hours=SENHA_PROVISORIA_HORAS) < relogio.agora()

    def _email_hmac(self, email: str) -> str:
        """Busca do CLIENTE pelo e-mail sem guardar o e-mail em claro (o e-mail fica cifrado em email_cifrado)."""
        return chaves.hmac_hex(self._chave_dados, "email:" + (email or "").strip().lower())

    def _titular_por_email(self, email: str, c=None):
        """('usuario', linha) | ('cliente', linha) | (None, None). A equipe tem prioridade (o e-mail é único na equipe
        e a equipe não pode usar o e-mail de um cliente). `c`: a transação de quem chama (sem corrida)."""
        if c is None:
            with self.banco.leitura() as c2:
                return self._titular_por_email(email, c2)
        u, cl = self.banco.t("usuarios"), self.banco.t("clientes")
        e = (email or "").strip().lower()
        r = c.execute(select(u).where(u.c.email == e)).first()
        if r is not None:
            return "usuario", r
        r = c.execute(select(cl).where(and_(cl.c.email_hmac == self._email_hmac(e), cl.c.anonimizado_em.is_(None)))).first()
        return ("cliente", r) if r is not None else (None, None)

    def entrar(self, email: str, senha: str) -> Sessao | Desafio:
        """Equipe ou cliente, pela mesma porta. Falha = NaoAutorizado, sempre com a mesma mensagem (conta inexistente,
        senha errada, provisória vencida, conta desativada); limite = MuitasTentativas, igual para todos.
        Senha certa: com segundo fator ativo → Desafio (falta o código); sem → Sessao que só cadastra o fator."""
        chave = self._chave_email(email)
        self._tentativa(chave)
        tipo, r = self._titular_por_email(email)
        if tipo == "usuario":
            utilizavel = bool(r.ativo) and not self._provisoria_vencida(r)
        else:
            utilizavel = tipo == "cliente" and bool(r.senha_hash)
        guardado = r.senha_hash if utilizavel else senhas.hash_falso()
        if not (senhas.verificar(senha or "", guardado) and utilizavel):
            self._auditar("conta.falha_login")
            raise NaoAutorizado("e-mail ou senha incorretos")
        tabela = self.banco.t("usuarios" if tipo == "usuario" else "clientes")
        rehash = senhas.gerar_hash(senha) if senhas.precisa_rehash(r.senha_hash) else None
        agora = relogio.agora()
        with self.banco.transacao() as c:
            # a senha pode ter mudado (redefinição, provisória nova) ou a conta saído durante o scrypt: confere de novo
            agora_linha = c.execute(select(tabela).where(tabela.c.id == r.id)).first()
            ainda = agora_linha is not None and agora_linha.senha_hash == r.senha_hash and (
                bool(agora_linha.ativo) if tipo == "usuario" else agora_linha.anonimizado_em is None)
            if not ainda:
                raise NaoAutorizado("e-mail ou senha incorretos")
            self._limpar_tentativas(c, chave)
            if rehash:
                c.execute(update(tabela).where(tabela.c.id == r.id).values(senha_hash=rehash))
            if self.fator.confirmado(c, tipo, r.id):
                desafio = secrets.token_urlsafe(32)
                d = self.banco.t("desafios_login")
                c.execute(delete(d).where(d.c.expira_em < relogio.iso(agora - timedelta(days=1))))
                c.execute(insert(d).values(token_sha256=_sha(desafio), titular_tipo=tipo, titular_id=r.id,
                                           criado_em=relogio.iso(agora),
                                           expira_em=relogio.iso(agora + timedelta(minutes=DESAFIO_MINUTOS))))
                self.auditoria.registrar(c, ator_tipo=tipo, ator_id=r.id, acao="conta.senha_conferida")
                return Desafio(desafio)
            token, chave_pedido = self._abrir_sessao(c, tipo, r.id)
            self.auditoria.registrar(c, ator_tipo=tipo, ator_id=r.id, acao="conta.entrou", detalhe={"fator": "cadastrar"})
        return Sessao(token, chave_pedido, self._titular(tipo, r.id))

    def _titular(self, tipo: str, tid: str) -> Usuario:
        return self.usuario(tid) if tipo == "usuario" else self.cliente(tid)

    def _abrir_sessao(self, c, tipo: str, tid: str) -> tuple[str, str]:
        s = self.banco.t("sessoes")
        token, chave_pedido = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        agora = relogio.agora()
        c.execute(insert(s).values(token_sha256=_sha(token), chave_sha256=_sha(chave_pedido), titular_tipo=tipo,
                                   titular_id=tid, criada_em=relogio.iso(agora), ultimo_uso_em=relogio.iso(agora),
                                   expira_em=relogio.iso(agora + timedelta(hours=config.SESSAO_MAX_HORAS))))
        return token, chave_pedido

    def documento_do_cliente_em(self, cliente_id: str, cpfs: list[str], cnpjs: list[str]) -> bool:
        """Algum dos números achados num documento (CPF de pessoa física, CNPJ de empresa) é o do cadastro do cliente?
        Compara pelo HMAC (sessão 07, coleta): o número do cadastro nem sai do cofre."""
        cl = self.banco.t("clientes")
        with self.banco.leitura() as c:
            r = c.execute(select(cl.c.tipo, cl.c.documento_hmac).where(cl.c.id == cliente_id)).first()
        if r is None or r.tipo not in ("pf", "pj"):
            return False
        numeros = cpfs if r.tipo == "pf" else cnpjs
        return any(hmac.compare_digest(chaves.hmac_hex(self._chave_dados, f"doc:{r.tipo}:{n}"), r.documento_hmac)
                   for n in numeros)

    def email_do_titular(self, tipo: str, tid: str) -> str | None:
        tabela = self.banco.t("usuarios" if tipo == "usuario" else "clientes")
        with self.banco.leitura() as c:
            r = c.execute(select(tabela).where(tabela.c.id == tid)).first()
        if r is None:
            return None
        return r.email if tipo == "usuario" else (cofre.abrir_texto(r.email_cifrado) if r.email_cifrado else None)

    def enviar(self, email: str | None, assunto: str, corpo: str) -> None:
        """Põe a mensagem na fila (sai em segundo plano). Falhar o envio não desfaz a ação (já gravada e auditada)."""
        if not email:
            return
        with self._trava_carteiro:
            if self._carteiro is None or not self._carteiro.is_alive():
                self._carteiro = threading.Thread(target=self._entregar_da_fila, daemon=True, name="carteiro")
                self._carteiro.start()
        self._fila.put(Mensagem(email, assunto, corpo))

    def _entregar_da_fila(self) -> None:
        while True:
            m = self._fila.get()
            try:
                self._entregador.enviar(m)
            except Exception:   # noqa: BLE001 — o conteúdo não vai para o log (pode ter um link de uso único)
                log.warning("mensagem não enviada (%s)", m.assunto)
            finally:
                self._fila.task_done()

    def esquecer_mensagens(self, email: str | None) -> None:
        """Apaga da caixa de saída LOCAL as cópias das mensagens para este e-mail (anonimização). SMTP: nada a fazer."""
        self.aguardar_mensagens()
        esquecer = getattr(self._entregador, "esquecer", None)
        if email and esquecer:
            esquecer(email)

    def aguardar_mensagens(self) -> None:
        """Espera a fila esvaziar (testes e a demonstração)."""
        self._fila.join()

    def _avisar(self, tipo: str, tid: str, assunto: str, corpo: str) -> None:
        """Aviso de segurança no e-mail da conta (ASVS 6.3.5 e 6.3.7)."""
        self.enviar(self.email_do_titular(tipo, tid), assunto,
                    corpo + "\n\nSe não foi você, troque a senha e fale com o escritório.")

    # ---------------------------------------------------------------- segundo fator
    def concluir_segundo_fator(self, desafio: str, codigo: str) -> Sessao:
        """2ª etapa do login. Limites: DESAFIO_TENTATIVAS por desafio e LOGIN_MAX_FALHAS por conta na janela (quem
        tem a senha não fica pedindo desafios novos para chutar o código). Estourou: a pessoa recebe um aviso."""
        d = self.banco.t("desafios_login")
        agora = relogio.agora()
        with self.banco.leitura() as c:
            r = c.execute(select(d).where(d.c.token_sha256 == _sha(desafio or ""))).first()
        if r is None or r.usado_em or relogio.de_iso(r.expira_em) < agora or r.tentativas >= DESAFIO_TENTATIVAS:
            raise NaoAutorizado("o código venceu: entre de novo com a senha")
        chave = f"2fa:{r.titular_tipo}:{r.titular_id}"
        try:
            self._tentativa(chave)
        except MuitasTentativas as e:
            if not e.geral and self._primeira_vez_na_janela(f"aviso:{chave}"):
                self._avisar(r.titular_tipo, r.titular_id, "Código do segundo fator errado várias vezes",
                             "A senha da sua conta foi digitada certa, mas o código do aplicativo errou várias vezes.")
            raise
        with self.banco.transacao() as c:
            atual = c.execute(select(d).where(d.c.token_sha256 == r.token_sha256)).first()
            vivo = not atual.usado_em and atual.tentativas < DESAFIO_TENTATIVAS   # outro pedido pode ter usado antes
            fator = self.fator.conferir(c, r.titular_tipo, r.titular_id, codigo) if vivo else None
            if fator is None:
                if vivo:
                    c.execute(update(d).where(d.c.token_sha256 == r.token_sha256).values(tentativas=d.c.tentativas + 1))
                    falhas = self.fator.falhas(c, r.titular_tipo, r.titular_id)
                    self.auditoria.registrar(c, ator_tipo=r.titular_tipo, ator_id=r.titular_id,
                                             acao="conta.falha_segundo_fator", detalhe={"falhas_seguidas": falhas})
            else:
                c.execute(update(d).where(d.c.token_sha256 == r.token_sha256).values(usado_em=relogio.iso(agora)))
                self._limpar_tentativas(c, chave)
                token, chave_pedido = self._abrir_sessao(c, r.titular_tipo, r.titular_id)
                restantes = self.fator.codigos_restantes(c, r.titular_tipo, r.titular_id)
                self.auditoria.registrar(c, ator_tipo=r.titular_tipo, ator_id=r.titular_id, acao="conta.entrou",
                                         detalhe={"fator": fator})
        if fator is None and vivo:
            # ASVS 6.3.5: senha certa + código errado é suspeito — avisa (uma vez por janela) e no bloqueio
            if falhas == BLOQUEIO_TOTP:
                self._avisar(r.titular_tipo, r.titular_id, "Código do aplicativo bloqueado",
                             f"O código do aplicativo errou {BLOQUEIO_TOTP} vezes seguidas e foi bloqueado. Entre com "
                             "um código de recuperação (isso desbloqueia) e troque a senha.")
            elif self._primeira_vez_na_janela(f"aviso:2fa-errado:{r.titular_tipo}:{r.titular_id}"):
                self._avisar(r.titular_tipo, r.titular_id, "Código do aplicativo errado",
                             "A senha da sua conta foi digitada certa, mas o código do aplicativo estava errado.")
            if falhas >= BLOQUEIO_TOTP:
                raise NaoAutorizado("o código do aplicativo está bloqueado: use um código de recuperação")
        if fator is None:
            raise NaoAutorizado("código incorreto" if vivo else "o código venceu: entre de novo com a senha")
        if fator == "recuperacao":
            self._avisar(r.titular_tipo, r.titular_id, "Código de recuperação usado",
                         f"Um código de recuperação foi usado para entrar na sua conta. Restam {restantes}.")
        return Sessao(token, chave_pedido, self._titular(r.titular_tipo, r.titular_id))

    def iniciar_segundo_fator(self, ator: Usuario) -> dict:
        with self.banco.transacao() as c:
            try:
                dados = self.fator.iniciar(c, ator.titular_tipo, ator.id, (ator.nome or "conta").split()[0])
            except ValueError as e:
                raise ErroConta(str(e)) from None
            self.auditoria.registrar(c, ator_tipo=ator.titular_tipo, ator_id=ator.id, acao="conta.segundo_fator_iniciado")
        return dados

    def confirmar_segundo_fator(self, ator: Usuario, codigo: str) -> tuple[list[str], Sessao]:
        """Devolve os códigos de recuperação (só agora) e uma SESSÃO NOVA: todas as anteriores caem, inclusive a que
        foi aberta só com a senha (ASVS 7.2.4 e 7.4.3)."""
        chave = f"2fa:{ator.titular_tipo}:{ator.id}"
        self._tentativa(chave)
        with self.banco.transacao() as c:
            codigos = self.fator.confirmar(c, ator.titular_tipo, ator.id, codigo)
            if codigos is not None:
                self._limpar_tentativas(c, chave)
                self._encerrar_sessoes(c, ator.id, tipo=ator.titular_tipo)
                token, chave_pedido = self._abrir_sessao(c, ator.titular_tipo, ator.id)
                self.auditoria.registrar(c, ator_tipo=ator.titular_tipo, ator_id=ator.id,
                                         acao="conta.segundo_fator_ativado")
        if codigos is None:
            raise ErroConta("código incorreto: confira a hora do celular e digite o código que aparece agora")
        self._avisar(ator.titular_tipo, ator.id, "Segundo fator ativado",
                     "A verificação em duas etapas foi ativada na sua conta.")
        return codigos, Sessao(token, chave_pedido, self._titular(ator.titular_tipo, ator.id))

    def novos_codigos_recuperacao(self, ator: Usuario, senha: str, codigo: str) -> list[str]:
        """Pede a senha E um código do APLICATIVO de novo (ASVS 7.5.1). Os códigos antigos deixam de valer."""
        chave = f"2fa:{ator.titular_tipo}:{ator.id}"
        self._tentativa(chave)
        tabela = self.banco.t("usuarios" if ator.titular_tipo == "usuario" else "clientes")
        with self.banco.leitura() as c:
            r = c.execute(select(tabela.c.senha_hash).where(tabela.c.id == ator.id)).first()
        senha_ok = bool(r and r.senha_hash and senhas.verificar(senha or "", r.senha_hash))
        codigos: list[str] = []
        with self.banco.transacao() as c:
            fator = None
            if senha_ok and totp.parece_totp(codigo):
                fator = self.fator.conferir(c, ator.titular_tipo, ator.id, codigo)
            if fator is not None:
                codigos = self.fator.novos_codigos(c, ator.titular_tipo, ator.id)
                self._limpar_tentativas(c, chave)
                self.auditoria.registrar(c, ator_tipo=ator.titular_tipo, ator_id=ator.id,
                                         acao="conta.codigos_recuperacao_novos")
            else:
                self.auditoria.registrar(c, ator_tipo=ator.titular_tipo, ator_id=ator.id,
                                         acao="conta.falha_codigos_recuperacao")
        if fator is None:
            raise NaoAutorizado("senha ou código do aplicativo incorretos")
        self._avisar(ator.titular_tipo, ator.id, "Códigos de recuperação trocados",
                     "Os códigos de recuperação da sua conta foram trocados; os antigos não valem mais.")
        return codigos

    def zerar_segundo_fator(self, ator: Usuario, uid: str) -> None:
        """O administrador zera o fator de alguém da equipe (perdeu o celular E os códigos), DEPOIS de conferir a
        identidade pessoalmente. Derruba as sessões; no próximo login a pessoa cadastra de novo."""
        self._so_admin(ator)
        if uid == ator.id:
            raise ErroConta("o próprio fator não se zera por aqui: use um código de recuperação")
        u = self.banco.t("usuarios")
        with self.banco.transacao() as c:
            alvo = c.execute(select(u.c.papel).where(u.c.id == uid)).first()
            if alvo is None:
                raise ErroConta("usuário não encontrado")
            if alvo.papel == "admin":    # um administrador não assume a conta de outro pela tela
                raise Proibido("o fator de um administrador só se zera pela linha de comando, no computador do app")
            self.fator.zerar(c, "usuario", uid)
            self._encerrar_sessoes(c, uid)
            self._apagar_desafios(c, "usuario", uid)
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=ator.id, acao="usuario.segundo_fator_zerado",
                                     detalhe={"usuario_id": uid})
        self._avisar("usuario", uid, "Segundo fator zerado",
                     "O administrador zerou a verificação em duas etapas da sua conta. No próximo login, cadastre de novo.")

    def zerar_segundo_fator_local(self, email: str) -> bool:
        """Pela linha de comando, NESTE computador (quem está nele já tem a pasta das chaves): para o administrador
        único que perdeu o celular e os códigos. True = havia fator."""
        tipo, r = self._titular_por_email(email)
        if tipo is None:
            return False
        with self.banco.transacao() as c:
            havia = self.fator.zerar(c, tipo, r.id)
            self._encerrar_sessoes(c, r.id, tipo=tipo)
            self._apagar_desafios(c, tipo, r.id)
            self.auditoria.registrar(c, ator_tipo="sistema", ator_id=None, acao="conta.segundo_fator_zerado_local",
                                     detalhe={"titular_tipo": tipo, "titular_id": r.id})
        self._avisar(tipo, r.id, "Segundo fator zerado neste computador",
                     "A verificação em duas etapas da sua conta foi zerada pela linha de comando do computador do app.")
        return havia

    def cliente(self, cid: str) -> Usuario:
        """O cliente visto como 'Usuario' de papel 'cliente' (sem áreas; só o próprio caso, no módulo 1)."""
        cl = self.banco.t("clientes")
        with self.banco.leitura() as c:
            r = c.execute(select(cl).where(cl.c.id == cid)).first()
            sem_fator = not self.fator.confirmado(c, "cliente", cid)
            visto = self._guia_visto(c, "cliente", cid)
        if r is None or r.anonimizado_em:
            raise ErroConta("cliente não encontrado")
        return Usuario(r.id, cofre.abrir_texto(r.nome_cifrado), "cliente", False, frozenset(), sem_fator, visto)

    # ---------------------------------------------------------------- guia de primeiro acesso (sessão 17)
    def _guia_visto(self, c, tipo: str, tid: str) -> bool:
        g = self.banco.t("guias_vistos")
        return c.execute(select(g.c.visto_em).where(and_(g.c.titular_tipo == tipo, g.c.titular_id == tid))).first() is not None

    def marcar_guia(self, u: Usuario) -> None:
        """Marca o guia como visto nesta conta (vale em qualquer navegador). Repetir não muda a data."""
        g = self.banco.t("guias_vistos")
        try:
            with self.banco.transacao() as c:
                if self._guia_visto(c, u.titular_tipo, u.id):
                    return
                c.execute(insert(g).values(titular_tipo=u.titular_tipo, titular_id=u.id, visto_em=relogio.iso(relogio.agora())))
        except IntegrityError:
            pass   # dois pedidos ao mesmo tempo: o outro já marcou

    def validar_sessao(self, token: str | None, chave_pedido: str | None) -> Usuario | None:
        if not token or not chave_pedido:
            return None
        s, u, cl = self.banco.t("sessoes"), self.banco.t("usuarios"), self.banco.t("clientes")
        agora = relogio.agora()
        with self.banco.transacao() as c:
            r = c.execute(select(s).where(s.c.token_sha256 == _sha(token))).first()
            if r is None or r.encerrada_em:
                return None
            if not hmac.compare_digest(r.chave_sha256, _sha(chave_pedido)):
                return None
            inativa = relogio.de_iso(r.ultimo_uso_em) + timedelta(minutes=config.SESSAO_INATIVIDADE_MIN) < agora
            if inativa or relogio.de_iso(r.expira_em) < agora:
                c.execute(update(s).where(s.c.token_sha256 == r.token_sha256).values(encerrada_em=relogio.iso(agora)))
                return None
            if r.titular_tipo == "usuario":
                if not c.execute(select(u.c.ativo).where(u.c.id == r.titular_id)).scalar():
                    return None
            elif c.execute(select(cl.c.id).where(and_(cl.c.id == r.titular_id, cl.c.anonimizado_em.is_(None)))).first() is None:
                return None
            c.execute(update(s).where(s.c.token_sha256 == r.token_sha256).values(ultimo_uso_em=relogio.iso(agora)))
            tipo, tid = r.titular_tipo, r.titular_id
        return self.usuario(tid) if tipo == "usuario" else self.cliente(tid)

    def sair(self, token: str | None) -> None:
        if not token:
            return
        s = self.banco.t("sessoes")
        with self.banco.transacao() as c:
            r = c.execute(select(s.c.titular_id, s.c.titular_tipo).where(
                and_(s.c.token_sha256 == _sha(token), s.c.encerrada_em.is_(None)))).first()
            if r:
                c.execute(update(s).where(s.c.token_sha256 == _sha(token)).values(encerrada_em=relogio.iso(relogio.agora())))
                self.auditoria.registrar(c, ator_tipo=r.titular_tipo, ator_id=r.titular_id, acao="conta.saiu")

    # ---------------------------------------------------------------- cadastro do cliente (confirmado pelo e-mail)
    def cadastrar_cliente(self, tipo: str, nome: str, email: str, documento: str, senha: str, aceite_atendimento: bool,
                          aceite_ia: bool, telefone: str | None = None, url_base: str = "") -> None:
        """1ª etapa do cadastro do CLIENTE (a equipe é criada só pelo administrador): valida, guarda o pedido CIFRADO
        e manda para o e-mail digitado um link de uso único (CADASTRO_MINUTOS). A conta só nasce quando a pessoa abre o
        link — prova que o e-mail é dela. A resposta é sempre a mesma; e-mail que já tem conta recebe um aviso no lugar
        do link. Consentimento LGPD por finalidade, com a versão do termo (o de IA é separado e opcional)."""
        if not aceite_atendimento:
            raise ErroConta("para continuar, aceite o termo de privacidade para o atendimento jurídico")
        e = _email(email)
        if not (nome or "").strip():
            raise ErroConta("informe o nome")
        if any(ch in "<>" or (ord(ch) < 32) for ch in nome):   # defesa a mais contra script no nome (a tela já usa só texto)
            raise ErroConta("o nome tem caracteres que não são aceitos (< > ou de controle)")
        try:
            doc = documentos.validar(tipo, documento)
        except ValueError as erro:
            raise ErroConta(str(erro)) from None
        problemas = senhas.problemas(senha or "", e, nome)
        if problemas:
            raise ErroConta("; ".join(problemas))
        self._tentativa("cadastro:" + self._email_hmac(e))
        p = self.banco.t("cadastros_pendentes")
        novo_hash = senhas.gerar_hash(senha)
        agora = relogio.agora()
        token = secrets.token_urlsafe(32)
        dados = {"tipo": tipo, "nome": nome.strip(), "email": e, "documento": doc,
                 "telefone": (telefone or "").strip() or None, "aceite_ia": bool(aceite_ia), "termo": VERSAO_TERMO}
        with self.banco.transacao() as c:
            c.execute(delete(p).where(p.c.expira_em < relogio.iso(agora)))     # vencidos saem (minimização)
            existente, _ = self._titular_por_email(e, c)
            if existente is None:
                c.execute(insert(p).values(token_sha256=_sha(token), dados_cifrados=cofre.proteger_texto(json.dumps(dados)),
                                           senha_hash=novo_hash, criado_em=relogio.iso(agora),
                                           expira_em=relogio.iso(agora + timedelta(minutes=CADASTRO_MINUTOS))))
            self.auditoria.registrar(c, ator_tipo="sistema", ator_id=None, acao="cliente.cadastro_pedido",
                                     detalhe={"email_ja_tinha_conta": existente is not None})
        if existente is None:
            self.enviar(e, "Confirme o seu cadastro — App de Advocacia",
                        f"Para criar a sua conta, abra este link (vale {CADASTRO_MINUTOS // 60} horas e só uma vez):\n"
                        f"{url_base}/#/confirmar-cadastro/{token}\n\nSe não foi você, ignore: nada será criado.")
        else:   # o dono do e-mail fica sabendo (se não pediu, sabe que alguém tentou)
            self.enviar(e, "Tentativa de cadastro no App de Advocacia",
                        "Alguém tentou criar um cadastro com este e-mail, que já tem conta.\n"
                        "Se foi você, entre com a sua senha ou use \"Esqueci a senha\": "
                        f"{url_base}/#/esqueci\nSe não foi você, ignore esta mensagem.")

    def confirmar_cadastro(self, token: str, url_base: str = "") -> None:
        """2ª etapa: o link abre a conta. Documento (CPF/CNPJ) que já tem conta: NÃO cria; avisa o e-mail JÁ
        cadastrado do dono do documento (nunca o digitado agora) e pede para a pessoa falar com o escritório.
        O vínculo da conta com CASOS é do escritório, depois de conferir a identidade (módulo 1): o documento
        digitado no portal é declaração, não prova."""
        p, cl, cs = self.banco.t("cadastros_pendentes"), self.banco.t("clientes"), self.banco.t("consentimentos")
        agora = relogio.iso(relogio.agora())
        dono_email = None
        with self.banco.transacao() as c:
            r = c.execute(select(p).where(p.c.token_sha256 == _sha(token or ""))).first()
            if r is None or r.expira_em < agora:
                raise NaoAutorizado("link inválido ou vencido: faça o cadastro de novo")
            c.execute(delete(p).where(p.c.token_sha256 == r.token_sha256))      # uso único; os dados saem daqui
            d = json.loads(cofre.abrir_texto(r.dados_cifrados))
            doc_hmac = chaves.hmac_hex(self._chave_dados, f"doc:{d['tipo']}:{d['documento']}")
            existente, _ = self._titular_por_email(d["email"], c)
            dono = c.execute(select(cl.c.email_cifrado).where(cl.c.documento_hmac == doc_hmac)).first()
            criado = existente is None and dono is None
            if criado:
                cid = str(uuid.uuid4())
                c.execute(insert(cl).values(
                    id=cid, tipo=d["tipo"], nome_cifrado=cofre.proteger_texto(d["nome"]), documento_hmac=doc_hmac,
                    documento_cifrado=cofre.proteger_texto(d["documento"]), documento_final=d["documento"][-2:],
                    email_hmac=self._email_hmac(d["email"]), email_cifrado=cofre.proteger_texto(d["email"]),
                    telefone_cifrado=cofre.proteger_texto(d["telefone"]) if d.get("telefone") else None,
                    senha_hash=r.senha_hash, criado_em=agora))
                for finalidade, aceito in (("atendimento_juridico", True), ("analise_por_ia", d["aceite_ia"])):
                    if aceito:
                        c.execute(insert(cs).values(id=str(uuid.uuid4()), cliente_id=cid, finalidade=finalidade,
                                                    versao_termo=d["termo"], aceito_em=agora))
                self.auditoria.registrar(c, ator_tipo="cliente", ator_id=cid, acao="cliente.cadastrado",
                                         detalhe={"tipo": d["tipo"], "aceite_ia": d["aceite_ia"], "termo": d["termo"]})
            else:
                motivo = "email" if existente is not None else "documento"
                dono_email = cofre.abrir_texto(dono.email_cifrado) if dono is not None and dono.email_cifrado else None
                self.auditoria.registrar(c, ator_tipo="sistema", ator_id=None, acao="cliente.cadastro_recusado",
                                         detalhe={"motivo": motivo})
        if not criado:
            self.enviar(dono_email, "Tentativa de cadastro com o seu documento",
                        "Alguém confirmou um cadastro no portal com o CPF/CNPJ da sua conta, usando OUTRO e-mail. "
                        "Nada foi criado. Se não foi você, fale com o escritório.")
            raise ErroConta("não foi possível concluir o cadastro pelo portal: fale com o escritório")

    # ---------------------------------------------------------------- esqueci a senha
    def pedir_redefinicao(self, email: str, url_base: str) -> None:
        """Sempre a mesma resposta (não revela se há conta). Com conta: link de USO ÚNICO, válido por
        REDEFINICAO_MINUTOS, pela caixa de saída local ou pelo e-mail. Pedidos antigos da pessoa deixam de valer."""
        self._tentativa("esqueci:" + self._chave_email(email))
        tipo, r = self._titular_por_email(email)
        if tipo is None or (tipo == "usuario" and not r.ativo):
            self._auditar("conta.redefinicao_sem_conta")
            return
        t = self.banco.t("redefinicoes_senha")
        token = secrets.token_urlsafe(32)
        agora = relogio.agora()
        with self.banco.transacao() as c:
            c.execute(update(t).where(and_(t.c.titular_tipo == tipo, t.c.titular_id == r.id, t.c.usada_em.is_(None)))
                      .values(usada_em=relogio.iso(agora)))
            c.execute(insert(t).values(token_sha256=_sha(token), titular_tipo=tipo, titular_id=r.id, criada_em=relogio.iso(agora),
                                       expira_em=relogio.iso(agora + timedelta(minutes=REDEFINICAO_MINUTOS))))
            self.auditoria.registrar(c, ator_tipo=tipo, ator_id=r.id, acao="conta.redefinicao_pedida")
        self.enviar((email or "").strip().lower(), "Redefinir a senha — App de Advocacia",
                    f"Para criar uma senha nova, abra este link (vale {REDEFINICAO_MINUTOS} minutos e só uma vez):\n"
                    f"{url_base}/#/redefinir/{token}\n\nSe não foi você que pediu, ignore: a sua senha continua a mesma.")

    def redefinir_senha(self, token: str, nova: str) -> None:
        t = self.banco.t("redefinicoes_senha")
        agora = relogio.agora()
        with self.banco.leitura() as c:
            r = c.execute(select(t).where(t.c.token_sha256 == _sha(token or ""))).first()
        if r is None or r.usada_em or relogio.de_iso(r.expira_em) < agora:
            raise NaoAutorizado("link inválido ou vencido: peça outro em \"Esqueci a senha\"")
        tabela = self.banco.t("usuarios" if r.titular_tipo == "usuario" else "clientes")
        with self.banco.leitura() as c:
            alvo = c.execute(select(tabela).where(tabela.c.id == r.titular_id)).first()
        email = alvo.email if r.titular_tipo == "usuario" else cofre.abrir_texto(alvo.email_cifrado)
        nome = alvo.nome if r.titular_tipo == "usuario" else cofre.abrir_texto(alvo.nome_cifrado)
        problemas = senhas.problemas(nova or "", email or "", nome or "")
        if problemas:
            raise ErroConta("; ".join(problemas))
        # o token tem 256 bits (não há chute a frear): o limite, por pessoa, só segura o scrypt de pedidos repetidos
        limite = f"redefinir:{r.titular_tipo}:{r.titular_id}"
        self._tentativa(limite)
        novo_hash = senhas.gerar_hash(nova)
        valores = {"senha_hash": novo_hash}
        if r.titular_tipo == "usuario":
            valores.update(trocar_senha=0, senha_definida_em=relogio.iso(agora))
        with self.banco.transacao() as c:
            feito = c.execute(update(t).where(and_(t.c.token_sha256 == r.token_sha256, t.c.usada_em.is_(None)))
                              .values(usada_em=relogio.iso(agora))).rowcount
            if feito != 1:   # dois pedidos com o mesmo link: só o primeiro vale
                raise NaoAutorizado("link inválido ou vencido: peça outro em \"Esqueci a senha\"")
            c.execute(update(tabela).where(tabela.c.id == r.titular_id).values(**valores))
            self._limpar_tentativas(c, limite)
            self._limpar_tentativas(c, self._chave_email(email or ""))   # a senha nova destrava o login
            self._apagar_desafios(c, r.titular_tipo, r.titular_id)
            s = self.banco.t("sessoes")
            c.execute(update(s).where(and_(s.c.titular_tipo == r.titular_tipo, s.c.titular_id == r.titular_id,
                                           s.c.encerrada_em.is_(None))).values(encerrada_em=relogio.iso(agora)))
            self.auditoria.registrar(c, ator_tipo=r.titular_tipo, ator_id=r.titular_id, acao="conta.senha_redefinida")
        self._avisar(r.titular_tipo, r.titular_id, "Senha redefinida",
                     "A senha da sua conta foi redefinida pelo link de \"Esqueci a senha\". O segundo fator continua ativo.")

    def trocar_senha(self, ator: Usuario, atual: str, nova: str, token_atual: str | None = None) -> Usuario:
        """Também com limite: quem acha uma sessão aberta não fica chutando a senha atual. Passou do limite, as
        sessões da pessoa caem."""
        if ator.papel == "cliente":
            raise ErroConta("para trocar a senha, use \"Esqueci a senha\" na tela de entrada")
        chave = "troca:" + ator.id
        try:
            self._tentativa(chave)
        except MuitasTentativas as e:
            if not e.geral:       # o teto GERAL não é culpa desta pessoa: não derruba as sessões dela
                with self.banco.transacao() as c:
                    self._encerrar_sessoes(c, ator.id)
                    self.auditoria.registrar(c, ator_tipo="usuario", ator_id=ator.id,
                                             acao="conta.troca_senha_bloqueada")
            raise
        u = self.banco.t("usuarios")
        with self.banco.leitura() as c:
            r = c.execute(select(u).where(u.c.id == ator.id)).first()
        if not senhas.verificar(atual or "", r.senha_hash):
            self._auditar("conta.falha_troca_senha", ator_id=ator.id, ator_tipo="usuario")
            raise NaoAutorizado("a senha atual não confere")
        problemas = senhas.problemas(nova or "", r.email, r.nome)
        if problemas:
            raise ErroConta("; ".join(problemas))
        if senhas.verificar(nova, r.senha_hash):
            raise ErroConta("a nova senha precisa ser diferente da atual")
        novo_hash = senhas.gerar_hash(nova)
        with self.banco.transacao() as c:
            c.execute(update(u).where(u.c.id == ator.id).values(senha_hash=novo_hash, trocar_senha=0,
                                                                 senha_definida_em=relogio.iso(relogio.agora())))
            self._limpar_tentativas(c, chave)
            self._encerrar_sessoes(c, ator.id, exceto_token=token_atual)   # quem tinha a senha antiga perde o acesso
            self._apagar_desafios(c, "usuario", ator.id)
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=ator.id, acao="conta.trocou_senha")
        self._avisar("usuario", ator.id, "Senha trocada", "A senha da sua conta foi trocada.")
        return self.usuario(ator.id)
