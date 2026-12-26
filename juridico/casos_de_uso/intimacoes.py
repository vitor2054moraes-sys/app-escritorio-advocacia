"""Intimações do DJEN (sessão 27): o advogado liga a própria OAB, as publicações chegam sozinhas e viram prazo num passo.

O caminho: publicação nova → o advogado liga a um caso (ou o sistema liga, se o processo já está cadastrado nele) → confere
o rito e os dias, que vêm sugeridos com o trecho do texto → a calculadora do módulo 5 faz a conta → o prazo entra na agenda.

O que eu escolhi (sem pergunta jurídica; dá para mudar):
- **só o dono liga a OAB dele**, com um botão que diz o que sai do computador; o administrador não liga por outra pessoa;
- **quem vê:** quem recebeu a publicação e o administrador. Depois de ligada a um caso, também a equipe que vê o caso;
- **nenhum prazo nasce sozinho:** o texto sugere, o advogado confirma. Publicação que ele não tratou continua em "novas";
- a primeira leitura pega os últimos 30 dias, e TODAS entram como novas: uma de 20 dias atrás ainda pode ter prazo correndo;
- quatro leituras por dia, com 3 dias de sobra para trás (publicação que o tribunal lança com atraso não se perde);
- **leitura incompleta aparece na tela.** Um "nada novo" que esconde uma falha é o pior erro possível aqui;
- publicação cancelada pelo tribunal continua na lista, marcada: pode já ter virado prazo;
- o e-mail avisa quantas chegaram, sem o número do processo nem o texto;
- a auditoria registra ligar, ler, ver e tratar, sem número de processo.
"""
from __future__ import annotations

import json
import uuid
from datetime import date, timedelta

from sqlalchemy import and_, delete, insert, or_, select, update

from ..dominio import intimacoes as di
from ..dominio.papeis import pode_ver_caso
from ..infra import cofre, djen as dj, relogio
from ..infra.auditoria import Auditoria
from ..infra.banco import Banco
from ..infra.fila import Fila, Tarefa, TentarDeNovo
from .calculos import Calculos, hoje_brasilia
from .casos import Casos
from .contas import Contas, ErroConta, Usuario

TIPO_FILA = "intimacoes"
A_CADA = timedelta(hours=6)
INTERVALO_MANUAL = timedelta(minutes=10)
INTERVALO_GRAVADO = timedelta(seconds=5)
PEDIDO_ESQUECIDO = timedelta(hours=24)
PRIMEIRA_LEITURA_DIAS = 30
SOBRA_DIAS = 3
ATRASO_AVISO = timedelta(hours=30)          # sem leitura boa há mais que isto: a tela avisa em destaque
LISTA_MAX = 300
FILTROS = ("novas", "tratadas", "todas")


class IntimacaoNaoEncontrada(ErroConta):
    status_http = 404


class ConsultaRecente(ErroConta):
    status_http = 429


class Intimacoes:
    def __init__(self, banco: Banco, auditoria: Auditoria, casos: Casos, contas: Contas, calculos: Calculos, fila: Fila,
                 djen=None):
        self.banco, self.auditoria, self.casos, self.contas = banco, auditoria, casos, contas
        self.calculos, self.fila, self.djen = calculos, fila, djen
        fila.registrar(TIPO_FILA, self._executar, self._desistir)
        fila.agenda(self.agendar_vencidas)

    # ------------------------------------------------------------------ a OAB vigiada
    def _oab(self, c, usuario_id: str):
        o = self.banco.t("oabs_vigiadas")
        return c.execute(select(o).where(o.c.usuario_id == usuario_id)).first()

    def _estado(self, r) -> dict:
        if r is None:
            return {"ligada": False}
        agora = relogio.agora()
        base = relogio.de_iso(r.ultima_em or r.criado_em)
        return {"ligada": bool(r.ativa), "oab": f"{r.uf} {r.numero}", "ultima_em": r.ultima_em, "lida_ate": r.lida_ate,
                "proxima_em": r.proxima_em if r.ativa else None, "na_fila": r.consulta_pedida_em is not None,
                "erro": r.erro, "incompleta": bool(r.incompleta), "atrasada": bool(r.ativa) and agora - base > ATRASO_AVISO}

    def acompanhar(self, usuario: Usuario, ligar: bool) -> dict:
        """O advogado liga ou desliga a PRÓPRIA OAB. Desligar mantém o que já chegou."""
        o, u = self.banco.t("oabs_vigiadas"), self.banco.t("usuarios")
        agora_dt = relogio.agora()
        agora = relogio.iso(agora_dt)
        with self.banco.transacao() as c:
            pessoa = c.execute(select(u.c.oab_numero, u.c.oab_uf).where(u.c.id == usuario.id)).first()
            r = self._oab(c, usuario.id)
            if ligar:
                if self.djen is None:
                    raise ErroConta("a consulta ao DJEN está desligada neste computador")
                try:
                    numero, uf = di.normalizar_oab(pessoa.oab_numero if pessoa else None, pessoa.oab_uf if pessoa else None)
                except di.OabInvalida as e:
                    if getattr(self.djen, "modo", "") != "gravado":
                        raise ErroConta(str(e)) from e
                    numero, uf = "000000", (pessoa.oab_uf if pessoa else None) or "SP"     # demonstração: nada sai daqui
                if r is None:
                    oid = str(uuid.uuid4())
                    c.execute(insert(o).values(id=oid, usuario_id=usuario.id, numero=numero, uf=uf, ativa=1, criado_em=agora,
                                               proxima_em=relogio.iso(agora_dt + A_CADA), consulta_pedida_em=agora, incompleta=0))
                else:
                    oid = r.id
                    trocou = (r.numero, r.uf) != (numero, uf)      # OAB corrigida no cadastro: lê desde o começo
                    c.execute(update(o).where(o.c.id == oid).values(
                        numero=numero, uf=uf, ativa=1, consulta_pedida_em=agora, erro=None,
                        proxima_em=relogio.iso(agora_dt + A_CADA), **({"lida_ate": None} if trocou else {})))
                self.fila.por(c, TIPO_FILA, None, {"oab_id": oid})
            elif r is not None:
                c.execute(update(o).where(o.c.id == r.id).values(ativa=0))
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="intimacoes.acompanhamento",
                                     detalhe={"ligado": bool(ligar)})
            return self._estado(self._oab(c, usuario.id))

    def consultar_agora(self, usuario: Usuario) -> dict:
        o = self.banco.t("oabs_vigiadas")
        agora_dt = relogio.agora()
        intervalo = INTERVALO_GRAVADO if getattr(self.djen, "modo", "") == "gravado" else INTERVALO_MANUAL
        with self.banco.transacao() as c:
            r = self._oab(c, usuario.id)
            if r is None or not r.ativa:
                raise ErroConta("ligue primeiro o acompanhamento da sua OAB")
            if self.djen is None:
                raise ErroConta("a consulta ao DJEN está desligada neste computador")
            if r.consulta_pedida_em and relogio.de_iso(r.consulta_pedida_em) > agora_dt - PEDIDO_ESQUECIDO:
                raise ConsultaRecente("a leitura já está na fila")
            if r.ultima_em and not r.erro and relogio.de_iso(r.ultima_em) > agora_dt - intervalo:
                raise ConsultaRecente("o Diário foi lido há poucos minutos: ele limita os pedidos, tente daqui a pouco")
            c.execute(update(o).where(o.c.id == r.id).values(consulta_pedida_em=relogio.iso(agora_dt)))
            self.fila.por(c, TIPO_FILA, None, {"oab_id": r.id})
            return self._estado(self._oab(c, usuario.id))

    # ------------------------------------------------------------------ quem vê
    def _caso_visivel(self, usuario: Usuario, caso) -> bool:
        return caso is not None and usuario.papel != "cliente" and Casos._permitido(usuario, caso)

    def _linhas(self, c, usuario: Usuario, *condicoes, limite: int = LISTA_MAX):
        """As publicações que a pessoa pode ver: as dela, as dos casos que ela vê e, para o administrador, todas."""
        i, d, k = self.banco.t("intimacoes"), self.banco.t("intimacoes_destinos"), self.banco.t("casos")
        q = select(i, k.c.numero_interno, k.c.area_codigo, k.c.advogado_id).select_from(i.outerjoin(k, k.c.id == i.c.caso_id))
        if usuario.papel != "admin":
            minhas = select(d.c.intimacao_id).where(d.c.usuario_id == usuario.id)
            areas = sorted(usuario.areas)
            do_caso = [k.c.advogado_id == usuario.id] + ([k.c.area_codigo.in_(areas)] if areas else [])
            q = q.where(or_(i.c.id.in_(minhas), and_(i.c.caso_id.is_not(None), or_(*do_caso))))
        for cond in condicoes:
            q = q.where(cond)
        return c.execute(q.order_by(i.c.disponibilizada_em.desc(), i.c.recebida_em.desc(), i.c.id).limit(limite)).all()

    def _uma(self, c, usuario: Usuario, iid: str):
        i = self.banco.t("intimacoes")
        achadas = self._linhas(c, usuario, i.c.id == iid, limite=1)
        if not achadas:
            raise IntimacaoNaoEncontrada("publicação não encontrada")
        return achadas[0]

    def _para_tela(self, r, usuario: Usuario, completa: bool = False) -> dict:
        k = json.loads(cofre.abrir_texto(r.conteudo_cifrado))
        ve_caso = r.caso_id is not None and pode_ver_caso(usuario.papel, usuario.id, set(usuario.areas), r.area_codigo,
                                                          r.advogado_id)
        out = {"id": r.id, "tribunal": r.tribunal, "disponibilizada_em": r.disponibilizada_em, "cancelada": bool(r.cancelada),
               "situacao": r.situacao, "tratada_em": r.tratada_em, "recebida_em": r.recebida_em, "prazo_id": r.prazo_id,
               "numero": k["numero_formatado"], "tipo": k["tipo"], "documento": k["documento"], "orgao": k["orgao"],
               "classe": k["classe"],
               "caso": {"id": r.caso_id, "numero": r.numero_interno} if ve_caso else None, "ligada": r.caso_id is not None}
        if completa:
            out |= {"texto": k["texto"], "cortado": k["cortado"], "link": k["link"],
                    "sugestoes": di.sugestoes_de_prazo(k["texto"]),
                    "rito_sugerido": di.rito_sugerido(k["numero"], k["classe"], k["orgao"])}
        return out

    # ------------------------------------------------------------------ ver
    def painel(self, usuario: Usuario, filtro: str = "novas") -> dict:
        i = self.banco.t("intimacoes")
        cond = {"novas": [i.c.situacao == "nova"], "tratadas": [i.c.situacao != "nova"]}.get(filtro, [])
        with self.banco.leitura() as c:
            linhas = self._linhas(c, usuario, *cond, limite=LISTA_MAX + 1)
            estado = self._estado(self._oab(c, usuario.id))
            u = self.banco.t("usuarios")
            tem_oab = c.execute(select(u.c.oab_numero).where(u.c.id == usuario.id)).scalar()
        return {"djen": dj.situacao(self.djen), "minha_oab": estado, "pode_ligar": bool(tem_oab), "filtro": filtro,
                "intimacoes": [self._para_tela(r, usuario) for r in linhas[:LISTA_MAX]], "ha_mais": len(linhas) > LISTA_MAX}

    def novas(self, usuario: Usuario) -> int:
        """Quantas esperam uma decisão (o número do menu)."""
        i = self.banco.t("intimacoes")
        with self.banco.leitura() as c:
            return len(self._linhas(c, usuario, i.c.situacao == "nova", limite=1000))

    def ver(self, usuario: Usuario, iid: str) -> dict:
        """Abre o texto. Fica registrado, como abrir um caso."""
        with self.banco.transacao() as c:
            r = self._uma(c, usuario, iid)
            c.execute(insert(self.banco.t("acessos")).values(
                id=str(uuid.uuid4()), usuario_tipo="usuario", usuario_id=usuario.id, caso_id=r.caso_id, recurso="intimacao",
                acao="ver", em=relogio.iso(relogio.agora())))
            tela = self._para_tela(r, usuario, completa=True)
        if r.caso_id is None:
            tela["casos"] = [{"id": x["id"], "numero": x["numero"], "area": x["area"]} for x in self.casos.listar(usuario)
                             if x["status"] not in ("encerrado", "recusado")]
        return tela

    # ------------------------------------------------------------------ tratar
    def ligar_caso(self, usuario: Usuario, iid: str, caso_id: str) -> dict:
        i, t = self.banco.t("intimacoes"), self.banco.t("casos")
        with self.banco.transacao() as c:
            r = self._uma(c, usuario, iid)
            caso = c.execute(select(t).where(t.c.id == caso_id)).first()
            if not self._caso_visivel(usuario, caso):
                raise IntimacaoNaoEncontrada("caso não encontrado")
            if r.situacao == "com_prazo":
                raise ErroConta("esta publicação já virou prazo no caso dela: não dá para trocar de caso")
            x = self.banco.t("dados_exemplo")          # apagar os exemplos levaria junto uma publicação de verdade
            if getattr(self.djen, "modo", "") != "gravado" and c.execute(select(x.c.id).where(
                    and_(x.c.tabela == "casos", x.c.id == caso_id))).first():
                raise ErroConta("este é um caso de exemplo: ligue a publicação a um caso de verdade")
            c.execute(update(i).where(i.c.id == iid).values(caso_id=caso_id))
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="intimacao.ligada", caso_id=caso_id,
                                     detalhe={"intimacao_id": iid})
            return self._para_tela(self._uma(c, usuario, iid), usuario)

    def virar_prazo(self, usuario: Usuario, iid: str, *, rito: str, dias: int, em_dobro: bool = False,
                    excecao_cpp: str | None = None, descricao: str | None = None) -> dict:
        """Calcula o prazo no caso (a mesma calculadora e a mesma memória) a partir do dia da disponibilização."""
        with self.banco.leitura() as c:
            r = self._uma(c, usuario, iid)
            t = self.banco.t("casos")
            caso = c.execute(select(t).where(t.c.id == r.caso_id)).first() if r.caso_id else None
        if r.caso_id is None:
            raise ErroConta("ligue a publicação a um caso antes de calcular o prazo")
        if not self._caso_visivel(usuario, caso):
            raise IntimacaoNaoEncontrada("caso não encontrado")
        if r.situacao == "com_prazo":
            raise ErroConta("esta publicação já virou prazo")
        dia = date.fromisoformat(r.disponibilizada_em)
        nome = (descricao or "").strip() or f"Publicação do {r.tribunal} de {dia:%d/%m/%Y}"
        prazo = self.calculos.prazo(usuario, r.caso_id, rito=rito, evento="diario", data_evento=dia, dias=dias,
                                    em_dobro=em_dobro, excecao_cpp=excecao_cpp, descricao=nome)
        try:
            self._tratar(usuario, iid, "com_prazo", prazo["id"])
        except ErroConta:                      # outra pessoa tratou no meio tempo: o prazo repetido não fica na agenda
            p = self.banco.t("prazos")
            with self.banco.transacao() as c:
                c.execute(delete(p).where(p.c.id == prazo["id"]))
            raise
        return prazo

    def sem_prazo(self, usuario: Usuario, iid: str) -> dict:
        self._tratar(usuario, iid, "sem_prazo", None)
        return {"situacao": "sem_prazo"}

    def reabrir(self, usuario: Usuario, iid: str) -> dict:
        """Volta para as novas (marcada "sem prazo" por engano). A que virou prazo segue o prazo na agenda."""
        i = self.banco.t("intimacoes")
        with self.banco.transacao() as c:
            r = self._uma(c, usuario, iid)
            if r.situacao == "com_prazo":
                raise ErroConta("esta publicação virou prazo: acompanhe na agenda")
            c.execute(update(i).where(i.c.id == iid).values(situacao="nova", tratada_por=None, tratada_em=None))
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="intimacao.reaberta", caso_id=r.caso_id,
                                     detalhe={"intimacao_id": iid})
        return {"situacao": "nova"}

    def _tratar(self, usuario: Usuario, iid: str, situacao: str, prazo_id: str | None) -> None:
        i = self.banco.t("intimacoes")
        with self.banco.transacao() as c:
            r = self._uma(c, usuario, iid)
            # troca CONDICIONAL: dois cliques (ou duas pessoas) não criam dois registros para a mesma publicação
            n = c.execute(update(i).where(and_(i.c.id == iid, i.c.situacao == "nova")).values(
                situacao=situacao, prazo_id=prazo_id, tratada_por=usuario.id, tratada_em=relogio.iso(relogio.agora()))).rowcount
            if n != 1:
                raise ErroConta("esta publicação já foi tratada: atualize a tela")
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="intimacao.tratada", caso_id=r.caso_id,
                                     detalhe={"intimacao_id": iid, "situacao": situacao})

    # ------------------------------------------------------------------ a leitura (o trabalhador da fila)
    def agendar_vencidas(self) -> int:
        if self.djen is None:
            return 0
        o, u = self.banco.t("oabs_vigiadas"), self.banco.t("usuarios")
        agora_dt = relogio.agora()
        agora, esquecido = relogio.iso(agora_dt), relogio.iso(agora_dt - PEDIDO_ESQUECIDO)
        vencida = and_(o.c.ativa == 1, o.c.proxima_em <= agora,
                       or_(o.c.consulta_pedida_em.is_(None), o.c.consulta_pedida_em < esquecido))
        with self.banco.leitura() as c:
            ids = [r.id for r in c.execute(select(o.c.id).join(u, u.c.id == o.c.usuario_id).where(and_(vencida, u.c.ativo == 1)))]
        postas = 0
        for oid in ids:
            with self.banco.transacao() as c:
                if c.execute(update(o).where(and_(o.c.id == oid, vencida)).values(
                        consulta_pedida_em=agora, proxima_em=relogio.iso(agora_dt + A_CADA))).rowcount == 1:
                    self.fila.por(c, TIPO_FILA, None, {"oab_id": oid})
                    postas += 1
        return postas

    def _casos_por_processo(self, c) -> dict[str, str]:
        """{número do processo: caso} dos processos já cadastrados (número em dois casos: não liga sozinho)."""
        m = self.banco.t("monitoramentos")
        out: dict[str, str | None] = {}
        for r in c.execute(select(m.c.caso_id, m.c.alvo_cifrado).where(m.c.tipo == "processo")):
            numero = cofre.abrir_texto(r.alvo_cifrado)
            out[numero] = r.caso_id if out.get(numero, r.caso_id) == r.caso_id else None
        return {k: v for k, v in out.items() if v}

    def _executar(self, tarefa: Tarefa) -> None:
        o = self.banco.t("oabs_vigiadas")
        with self.banco.leitura() as c:
            r = c.execute(select(o).where(o.c.id == tarefa.carga.get("oab_id"))).first()
        if r is None or not r.ativa:
            return
        if self.djen is None:
            raise RuntimeError("a consulta ao DJEN está desligada neste computador")
        fim = hoje_brasilia()
        inicio = date.fromisoformat(r.lida_ate) - timedelta(days=SOBRA_DIAS) if r.lida_ate \
            else fim - timedelta(days=PRIMEIRA_LEITURA_DIAS)
        try:
            lido = self.djen.buscar(r.numero, r.uf, min(inicio, fim), fim)
        except dj.DjenIndisponivel as e:
            raise TentarDeNovo(str(e)) from None
        boas = {x["djen_id"]: x for x in (di.normalizar(i) for i in lido.itens) if x is not None}
        estranhas = len({str(i.get("id")) if isinstance(i, dict) else repr(i)[:40] for i in lido.itens
                         if di.normalizar(i) is None})
        agora = relogio.iso(relogio.agora())
        with self.banco.transacao() as c:
            atual = c.execute(select(o).where(o.c.id == r.id)).first()
            if atual is None or not atual.ativa or (atual.numero, atual.uf) != (r.numero, r.uf):
                return                                   # desligada ou corrigida enquanto lia: nada é gravado
            novas = self._gravar(c, boas, atual.usuario_id, agora)
            completa = lido.completa and not estranhas
            c.execute(update(o).where(o.c.id == r.id).values(
                consulta_pedida_em=None, ultima_em=agora, incompleta=int(not completa),
                erro=None if not estranhas else f"{estranhas} publicação(ões) vieram fora do formato e não entraram",
                # o cursor só anda até onde foi lido sem buraco, e nunca para trás
                lida_ate=max(filter(None, (atual.lida_ate, lido.ate.isoformat() if lido.ate else None)), default=None)))
            self.auditoria.registrar(c, ator_tipo="sistema", ator_id=None, acao="intimacoes.lidas",
                                     detalhe={"oab_id": r.id, "novas": novas, "completa": completa, "tentativa": tarefa.tentativa})
            u = self.banco.t("usuarios")
            email = c.execute(select(u.c.email).where(u.c.id == atual.usuario_id)).scalar()
        if novas:
            self.contas.enviar(email, "Publicação nova no Diário — App de Advocacia",
                               f"{'Chegou 1 publicação nova' if novas == 1 else f'Chegaram {novas} publicações novas'} do DJEN "
                               "para a sua OAB.\n\nAbra o App de Advocacia, em Intimações, para ler e calcular o prazo.")

    def _gravar(self, c, boas: dict[str, dict], usuario_id: str, agora: str) -> int:
        i, d = self.banco.t("intimacoes"), self.banco.t("intimacoes_destinos")
        ids = list(boas)
        existentes = {}
        for n in range(0, len(ids), 400):                 # o SQLite limita as variáveis de uma consulta
            for r in c.execute(select(i.c.id, i.c.djen_id, i.c.cancelada).where(i.c.djen_id.in_(ids[n:n + 400]))):
                existentes[r.djen_id] = r
        meus = {r.intimacao_id for r in c.execute(select(d.c.intimacao_id).where(d.c.usuario_id == usuario_id))}
        por_processo = self._casos_por_processo(c) if len(existentes) < len(boas) else {}
        novas = 0
        for djen_id, x in boas.items():
            ja = existentes.get(djen_id)
            if ja is None:
                iid = str(uuid.uuid4())
                c.execute(insert(i).values(
                    id=iid, djen_id=djen_id, tribunal=x["tribunal"], disponibilizada_em=x["disponibilizada_em"],
                    conteudo_cifrado=cofre.proteger_texto(json.dumps(x["conteudo"], ensure_ascii=False)),
                    cancelada=int(x["cancelada"]), caso_id=por_processo.get(x["conteudo"]["numero"]), situacao="nova",
                    recebida_em=agora))
            else:
                iid = ja.id
                if bool(ja.cancelada) != x["cancelada"]:
                    c.execute(update(i).where(i.c.id == iid).values(cancelada=int(x["cancelada"])))
            if iid not in meus:
                c.execute(insert(d).values(intimacao_id=iid, usuario_id=usuario_id))
                novas += 1
        return novas

    def _desistir(self, tarefa: Tarefa, erro: str) -> None:
        o = self.banco.t("oabs_vigiadas")
        with self.banco.transacao() as c:
            n = c.execute(update(o).where(o.c.id == tarefa.carga.get("oab_id")).values(
                erro=erro[:300], consulta_pedida_em=None)).rowcount     # `ultima_em` fica: é a última leitura BOA
            if n:
                self.auditoria.registrar(c, ator_tipo="sistema", ator_id=None, acao="intimacoes.leitura_falhou",
                                         detalhe={"oab_id": tarefa.carga.get("oab_id"), "tentativas": tarefa.tentativa})
