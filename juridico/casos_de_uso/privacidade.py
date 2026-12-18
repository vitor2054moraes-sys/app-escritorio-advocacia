"""LGPD: os direitos do titular (cliente) e o atendimento dos pedidos pelo escritório.

Textos conferidos na base local da Lei 13.709/2018 (`repos/juridico/.../lei_lgpd.json`):
- art. 9º — acesso facilitado às informações do tratamento → `meus_dados` (formato simplificado, na hora: art. 19, I);
- art. 18 — confirmação, acesso, correção, anonimização/eliminação, portabilidade, revogação → `pedir`;
- art. 18, IV (bloqueio) e VII (com quem os dados foram compartilhados) → `pedir` (sessão 18). O bloqueio não tem
  efeito automático: o escritório decide o que suspender e responde, como na correção;
- art. 19, II — declaração completa em até 15 dias → `responder_ate` = recebido + PRAZO_DIAS;
- art. 19, § 3º — cópia eletrônica integral quando a base é consentimento ou contrato → `exportar`;
- art. 8º, § 5º — revogar o consentimento a qualquer momento, por procedimento gratuito e facilitado → `consentir`;
- art. 16 — a eliminação tem exceções (obrigação legal, exercício regular de direitos): por isso o pedido de exclusão é
  DECIDIDO pelo escritório (atendido ou negado com motivo), não apagado na hora.
Nada de dado pessoal na auditoria (só ids, tipos e datas).
"""
from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import and_, delete, insert, select, update

from ..infra import cofre, relogio
from ..infra.auditoria import Auditoria
from ..infra.banco import Banco
from .contas import VERSAO_TERMO, ErroConta, Proibido, Usuario

PRAZO_DIAS = 15
FINALIDADES_OPCIONAIS = ("analise_por_ia", "comunicacao")      # o atendimento jurídico não é consentimento revogável
TIPOS_PEDIDO = ("acesso", "correcao", "exclusao", "portabilidade", "revogacao", "bloqueio", "compartilhamento")
ANONIMO = "[anonimizado]"


class Privacidade:
    def __init__(self, banco: Banco, auditoria: Auditoria, contas):
        self.banco = banco
        self.auditoria = auditoria
        self.contas = contas            # para a mensagem ao titular e para zerar o segundo fator

    @staticmethod
    def _so_cliente(ator: Usuario) -> None:
        if ator.papel != "cliente":
            raise Proibido("isto é da conta de cliente")

    @staticmethod
    def _so_admin(ator: Usuario) -> None:
        if ator.papel != "admin":
            raise Proibido("só o administrador atende os pedidos LGPD")

    def _consentimentos(self, c, cid: str) -> list[dict]:
        t = self.banco.t("consentimentos")
        return [{"finalidade": r.finalidade, "versao_termo": r.versao_termo, "aceito_em": r.aceito_em,
                 "revogado_em": r.revogado_em}
                for r in c.execute(select(t).where(t.c.cliente_id == cid).order_by(t.c.aceito_em, t.c.finalidade))]

    def _pedidos(self, c, cid: str) -> list[dict]:
        t = self.banco.t("pedidos_titular")
        return [{"id": r.id, "tipo": r.tipo, "recebido_em": r.recebido_em, "responder_ate": r.responder_ate,
                 "status": r.status, "motivo": r.motivo, "concluido_em": r.concluido_em}
                for r in c.execute(select(t).where(t.c.cliente_id == cid).order_by(t.c.recebido_em))]

    # ---------------------------------------------------------------- o titular
    def meus_dados(self, ator: Usuario, completo: bool = False) -> dict:
        """O que o escritório guarda sobre a pessoa. `completo` (exportar): com o documento inteiro."""
        self._so_cliente(ator)
        cl = self.banco.t("clientes")
        with self.banco.leitura() as c:
            r = c.execute(select(cl).where(cl.c.id == ator.id)).first()
            consent, pedidos = self._consentimentos(c, ator.id), self._pedidos(c, ator.id)
            casos = self._casos(c, ator.id, completo)
        doc = cofre.abrir_texto(r.documento_cifrado)
        dados = {
            "tipo": "pessoa física" if r.tipo == "pf" else "empresa",
            "nome": cofre.abrir_texto(r.nome_cifrado),
            "documento": doc if completo else f"{'•' * max(0, len(doc) - 2)}{r.documento_final}",
            "email": cofre.abrir_texto(r.email_cifrado) if r.email_cifrado else None,
            "telefone": cofre.abrir_texto(r.telefone_cifrado) if r.telefone_cifrado else None,
            "conta_criada_em": r.criado_em,
            "consentimentos": consent,
            "pedidos": pedidos,
            "casos": casos,
            "como_guardamos": "nome, documento, e-mail e telefone cifrados; documento e e-mail procurados por HMAC; "
                              "senha só como resumo scrypt; relatos (o que você escreveu e a cópia com marcadores, "
                              "a única que uma análise automática lê) e os nomes trocados por marcadores, cifrados; "
                              "acessos registrados na auditoria",
        }
        with self.banco.transacao() as c:
            self.auditoria.registrar(c, ator_tipo="cliente", ator_id=ator.id,
                                     acao="lgpd.exportou_dados" if completo else "lgpd.viu_dados")
        return dados

    def _casos(self, c, cid: str, completo: bool) -> list[dict]:
        """Os casos do titular (LGPD art. 18 e 19): na tela, a lista; na cópia completa, também o que ele escreveu, os
        nomes que viraram marcadores e o checklist. Nunca a análise interna antes da aprovação (regra 2)."""
        from .triagem import FASE_CLIENTE
        t, rel, ps, d = (self.banco.t(x) for x in ("casos", "relatos", "pseudonimos", "documentos_exigidos"))
        out = []
        for k in c.execute(select(t).where(t.c.cliente_id == cid).order_by(t.c.criado_em)):
            item = {"numero": k.numero_interno, "situacao": FASE_CLIENTE.get(k.status, "Em andamento"),
                    "area": k.area_codigo, "criado_em": k.criado_em}
            if completo:
                item["relatos"] = [cofre.abrir_texto(x.texto_cifrado) for x in c.execute(
                    select(rel.c.texto_cifrado).where(rel.c.caso_id == k.id).order_by(rel.c.criado_em))]
                item["marcadores"] = {x.marcador: cofre.abrir_texto(x.valor_cifrado) for x in c.execute(
                    select(ps.c.marcador, ps.c.valor_cifrado).where(ps.c.caso_id == k.id))}
                item["documentos"] = [{"codigo": x.codigo, "status": x.status} for x in c.execute(
                    select(d.c.codigo, d.c.status).where(d.c.caso_id == k.id))]
                # sessão 07: os arquivos que a pessoa enviou (o que é e quando; a cópia do arquivo, pedindo ao escritório)
                arq = self.banco.t("documentos")
                item["documentos_enviados"] = [
                    {"nome": cofre.abrir_texto(x.nome_arquivo_cifrado), "tipo": x.tipo_mime, "enviado_em": x.enviado_em,
                     "identificado_como": x.identificado_codigo}
                    for x in c.execute(select(arq).where(and_(arq.c.caso_id == k.id, arq.c.apagado_em.is_(None),
                                                              arq.c.enviado_por_tipo == "cliente")).order_by(arq.c.enviado_em))]
            out.append(item)
        return out

    def consentir(self, ator: Usuario, finalidade: str, aceito: bool) -> list[dict]:
        """Dá ou retira um consentimento OPCIONAL. Retirar vale dali em diante (art. 8º, § 5º)."""
        self._so_cliente(ator)
        if finalidade not in FINALIDADES_OPCIONAIS:
            raise ErroConta("este consentimento não se muda por aqui (o atendimento jurídico: peça a exclusão)")
        t = self.banco.t("consentimentos")
        agora = relogio.iso(relogio.agora())
        with self.banco.transacao() as c:
            ativo = c.execute(select(t.c.id).where(and_(t.c.cliente_id == ator.id, t.c.finalidade == finalidade,
                                                        t.c.revogado_em.is_(None)))).first()
            if aceito and ativo is None:
                c.execute(insert(t).values(id=str(uuid.uuid4()), cliente_id=ator.id, finalidade=finalidade,
                                           versao_termo=VERSAO_TERMO, aceito_em=agora))
            elif not aceito and ativo is not None:
                c.execute(update(t).where(and_(t.c.cliente_id == ator.id, t.c.finalidade == finalidade,
                                               t.c.revogado_em.is_(None))).values(revogado_em=agora))
            self.auditoria.registrar(c, ator_tipo="cliente", ator_id=ator.id,
                                     acao="lgpd.consentiu" if aceito else "lgpd.revogou",
                                     detalhe={"finalidade": finalidade})
            return self._consentimentos(c, ator.id)

    def consentimento_ativo(self, cid: str, finalidade: str) -> bool:
        """Para o módulo de análise: sem 'analise_por_ia' ativo, o caso NÃO vai para a IA."""
        t = self.banco.t("consentimentos")
        with self.banco.leitura() as c:
            return c.execute(select(t.c.id).where(and_(t.c.cliente_id == cid, t.c.finalidade == finalidade,
                                                       t.c.revogado_em.is_(None)))).first() is not None

    def pedir(self, ator: Usuario, tipo: str, detalhe: str | None) -> dict:
        self._so_cliente(ator)
        if tipo not in TIPOS_PEDIDO:
            raise ErroConta(f"tipo de pedido deve ser um de {', '.join(TIPOS_PEDIDO)}")
        texto = (detalhe or "").strip()
        if tipo == "correcao" and not texto:
            raise ErroConta("diga o que precisa ser corrigido")
        t = self.banco.t("pedidos_titular")
        agora = relogio.agora()
        pid = str(uuid.uuid4())
        with self.banco.transacao() as c:
            abertos = c.execute(select(t.c.id).where(and_(t.c.cliente_id == ator.id, t.c.status == "aberto"))).all()
            if len(abertos) >= 10:
                raise ErroConta("há 10 pedidos em aberto; aguarde a resposta do escritório")
            c.execute(insert(t).values(id=pid, cliente_id=ator.id, tipo=tipo, recebido_em=relogio.iso(agora),
                                       responder_ate=relogio.iso(agora + timedelta(days=PRAZO_DIAS)), status="aberto",
                                       detalhe_cifrado=cofre.proteger_texto(texto) if texto else None))
            self.auditoria.registrar(c, ator_tipo="cliente", ator_id=ator.id, acao="lgpd.pedido_recebido",
                                     detalhe={"pedido_id": pid, "tipo": tipo})
            return next(p for p in self._pedidos(c, ator.id) if p["id"] == pid)

    # ---------------------------------------------------------------- o escritório
    def pedidos_abertos(self, ator: Usuario) -> list[dict]:
        self._so_admin(ator)
        t = self.banco.t("pedidos_titular")
        agora = relogio.iso(relogio.agora())
        with self.banco.leitura() as c:
            linhas = c.execute(select(t).where(t.c.status == "aberto").order_by(t.c.responder_ate)).all()
        saida = [{"id": r.id, "cliente_id": r.cliente_id, "tipo": r.tipo, "recebido_em": r.recebido_em,
                  "responder_ate": r.responder_ate, "atrasado": r.responder_ate < agora,
                  "detalhe": cofre.abrir_texto(r.detalhe_cifrado) if r.detalhe_cifrado else None} for r in linhas]
        with self.banco.transacao() as c:
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=ator.id, acao="lgpd.listou_pedidos",
                                     detalhe={"quantos": len(saida)})
        return saida

    def concluir(self, ator: Usuario, pid: str, status: str, motivo: str | None) -> dict:
        """Atendido ou negado COM MOTIVO (ex.: guarda obrigatória por lei, defesa em processo — art. 16).
        Exclusão atendida = a conta do cliente é ANONIMIZADA (nome, documento, e-mail, telefone e senha trocados por
        marcas; sessões e segundo fator apagados). O que está nos CASOS segue a regra de guarda que o advogado definir."""
        self._so_admin(ator)
        if status not in ("atendido", "negado_com_motivo"):
            raise ErroConta("status deve ser 'atendido' ou 'negado_com_motivo'")
        motivo = (motivo or "").strip() or None
        if status == "negado_com_motivo" and not motivo:
            raise ErroConta("negar exige o motivo (ele vai para o titular)")
        t = self.banco.t("pedidos_titular")
        agora = relogio.iso(relogio.agora())
        with self.banco.leitura() as c:
            p = c.execute(select(t).where(t.c.id == pid)).first()
        if p is None or p.status != "aberto":
            raise ErroConta("pedido não encontrado ou já concluído")
        if p.tipo == "compartilhamento" and status == "atendido" and not motivo:
            raise ErroConta("atender exige a resposta: com quem os dados foram compartilhados (ela vai para o titular)")
        email = self.contas.email_do_titular("cliente", p.cliente_id)
        anonimizar = p.tipo == "exclusao" and status == "atendido"
        with self.banco.transacao() as c:
            feito = c.execute(update(t).where(and_(t.c.id == pid, t.c.status == "aberto")).values(
                status=status, motivo=motivo, concluido_em=agora)).rowcount
            if feito != 1:
                raise ErroConta("pedido não encontrado ou já concluído")
            if anonimizar:
                self._anonimizar(c, p.cliente_id, agora)
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=ator.id, acao="lgpd.pedido_concluido",
                                     detalhe={"pedido_id": pid, "tipo": p.tipo, "status": status,
                                              "anonimizado": anonimizar})
        texto = {"atendido": "foi atendido" + (f". Resposta do escritório: {motivo}" if motivo else ""),
                 "negado_com_motivo": f"não pôde ser atendido. Motivo: {motivo}"}[status]
        if anonimizar:
            texto += (". Nome, documento, e-mail, telefone e senha da sua conta foram trocados por marcas. O que está "
                      "nos casos do atendimento segue o prazo de guarda do escritório (LGPD, art. 16)")
            self.contas.esquecer_mensagens(email)     # cópias antigas na caixa de saída local também saem
        self.contas.enviar(email, "Seu pedido sobre dados pessoais (LGPD)", f"O seu pedido de {p.tipo} {texto}.")
        return {"id": pid, "status": status, "anonimizado": anonimizar}

    def _anonimizar(self, c, cid: str, agora: str) -> None:
        cl, s, cs = self.banco.t("clientes"), self.banco.t("sessoes"), self.banco.t("consentimentos")
        marca = cofre.proteger_texto(ANONIMO)
        c.execute(update(cl).where(cl.c.id == cid).values(
            nome_cifrado=marca, documento_cifrado=marca, documento_hmac=f"anonimizado:{uuid.uuid4()}",
            documento_final="--", email_cifrado=None, email_hmac=None, telefone_cifrado=None, senha_hash=None,
            anonimizado_em=agora))
        c.execute(update(s).where(and_(s.c.titular_tipo == "cliente", s.c.titular_id == cid, s.c.encerrada_em.is_(None)))
                  .values(encerrada_em=agora))
        c.execute(update(cs).where(and_(cs.c.cliente_id == cid, cs.c.revogado_em.is_(None))).values(revogado_em=agora))
        pt = self.banco.t("pedidos_titular")      # o texto livre dos pedidos também sai; os abertos ficam prejudicados
        c.execute(update(pt).where(pt.c.cliente_id == cid).values(detalhe_cifrado=None))
        c.execute(update(pt).where(and_(pt.c.cliente_id == cid, pt.c.status == "aberto")).values(
            status="atendido", motivo="prejudicado: a conta foi anonimizada a pedido do titular", concluido_em=agora))
        r = self.banco.t("redefinicoes_senha")
        c.execute(delete(r).where(and_(r.c.titular_tipo == "cliente", r.c.titular_id == cid)))
        self.contas.fator.zerar(c, "cliente", cid)
        d = self.banco.t("desafios_login")
        c.execute(delete(d).where(and_(d.c.titular_tipo == "cliente", d.c.titular_id == cid)))
