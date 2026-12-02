"""Coleta (módulo 2): o cliente FOTOGRAFA (ou envia) os documentos; o sistema guarda cifrado, lê e identifica; a equipe
confere (pedido do usuário, 02/12/2026: "a opção de tirar fotos de documentos para o sistema ler e identificar").

Envio (`enviar`, só o cliente, só no próprio caso, só com o caso recebendo documentos):
1. o arquivo é conferido pelos PRIMEIROS BYTES (JPEG, PNG ou PDF — o nome e o tipo que o navegador diz não valem) e
   pelo tamanho (até TAMANHO_MAX);
2. guardado CIFRADO (DPAPI) na pasta local `arquivos`, fora do OneDrive, com nome opaco; o nome original vai cifrado no
   banco e o SHA-256 do original fica para conferir a integridade;
3. lido pelo OCR do Windows (`infra/ocr_windows`: sem cópia em claro no disco); o texto vai cifrado para o banco;
4. identificado (`dominio/identificacao`): o tipo do catálogo, com a confiança; e os CPF/CNPJ achados são comparados
   com o do cadastro pelo HMAC (`documento_confere`);
5. entra no item do checklist que o cliente escolheu — ou, se ele mandou "o sistema identifica", no item que a
   identificação apontou (com confiança média ou alta); se nada combinar, fica "sem item" para a equipe pôr no lugar.
O item vira "recebido". Falha no OCR não perde o arquivo: ele fica, sem texto, e a equipe confere pela imagem.

Conferência (`conferir`, decisão do usuário: "a equipe confirma"): validar ou recusar (advogado, assistente ou
administrador, nos casos que podem ver) e dispensar (só advogado: é juízo jurídico). Recusar exige o motivo, que vai ao
cliente (tela e mensagem). Com todos os obrigatórios validados ou dispensados, o caso passa SOZINHO para "documentos
completos" (regra 10 — a condição é do domínio e o fluxo confere de novo). Recusar um obrigatório de um caso já completo
reabre a coleta — só o advogado (transição do fluxo).

Regras de sempre: acesso negado por padrão (caso alheio = 404 e auditoria), toda leitura do arquivo em `acessos` e na
auditoria, nada de dado pessoal na auditoria (nem o nome do arquivo, nem o texto, nem o número do documento).
"""
from __future__ import annotations

import hashlib
import os
import uuid
from datetime import timedelta
from pathlib import Path

from sqlalchemy import and_, func, insert, select, update

from ..dominio import fluxo as fx
from ..dominio import identificacao as idf
from ..infra import cofre, ocr_windows, relogio
from ..infra.auditoria import Auditoria
from ..infra.banco import Banco
from .casos import Ator, CasoNaoEncontrado, Casos
from .contas import Contas, ErroConta, MuitasTentativas, Proibido, Usuario

TAMANHO_MAX = 10 * 1024 * 1024          # foto de celular: 2–6 MB; PDF escaneado de poucas páginas
ENVIOS_POR_DIA = 60                     # por cliente, em 24 h
DOCS_POR_CASO = 120
STATUS_RECEBE = ("triagem", "aguardando_documentos", "documentos_completos")
VERSAO_CHAVE = "dpapi-usuario-v1"
ASSINATURAS = ((b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG\r\n\x1a\n", "image/png"), (b"%PDF-", "application/pdf"))
EXTENSAO = {"image/jpeg": "jpg", "image/png": "png", "application/pdf": "pdf"}
CONFEREM = ("advogado", "assistente", "admin")


class ArquivoGrande(ErroConta):
    status_http = 413


def tipo_do_arquivo(dados: bytes) -> str:
    for assinatura, mime in ASSINATURAS:
        if dados.startswith(assinatura):
            return mime
    raise ErroConta("envie uma foto (JPEG ou PNG) ou um PDF")


class Coleta:
    def __init__(self, banco: Banco, auditoria: Auditoria, casos: Casos, contas: Contas, privacidade, pasta: Path,
                 catalogo: dict, ocr=ocr_windows.ler):
        self.banco = banco
        self.auditoria = auditoria
        self.casos = casos
        self.contas = contas
        self.privacidade = privacidade
        self.pasta = Path(pasta)
        self.docs = catalogo.get("documentos", {})
        self.ocr = ocr

    # ---------------------------------------------------------------- arquivos (cifrados, nome opaco)
    def _caminho(self, chave: str) -> Path:
        if not chave.isalnum():                       # a chave é nossa (uuid hex); nunca um caminho vindo de fora
            raise ValueError("chave de arquivo inválida")
        return self.pasta / f"{chave}.dpapi"

    def _gravar(self, chave: str, dados: bytes) -> None:
        self.pasta.mkdir(parents=True, exist_ok=True)
        destino = self._caminho(chave)
        tmp = destino.with_suffix(".tmp")
        tmp.write_bytes(cofre.proteger(dados))
        os.replace(tmp, destino)

    def _apagar_arquivo(self, chave: str) -> None:
        try:
            self._caminho(chave).unlink(missing_ok=True)
        except OSError:
            pass

    def _nome(self, codigo: str | None) -> str | None:
        return self.docs.get(codigo, {}).get("nome", codigo) if codigo else None

    # ---------------------------------------------------------------- o cliente envia
    def enviar(self, ator: Usuario, caso_id: str, dados: bytes, nome_arquivo: str | None = None,
               item: str | None = None) -> dict:
        if ator.papel != "cliente":
            raise Proibido("só o cliente envia documentos pelo portal")
        if len(dados) > TAMANHO_MAX:
            raise ArquivoGrande(f"arquivo grande demais (até {TAMANHO_MAX // (1024 * 1024)} MB)")
        if not dados:
            raise ErroConta("arquivo vazio")
        mime = tipo_do_arquivo(dados)
        agora = relogio.agora()
        t, d, docs = self.banco.t("casos"), self.banco.t("documentos_exigidos"), self.banco.t("documentos")
        with self.banco.leitura() as c:
            caso = c.execute(select(t).where(t.c.id == caso_id)).first()
            dono = caso is not None and caso.cliente_id == ator.id
            if dono:
                checklist = {r.codigo: r for r in c.execute(select(d).where(d.c.caso_id == caso_id))}
                recentes = c.execute(select(func.count()).select_from(docs.join(t, docs.c.caso_id == t.c.id)).where(and_(
                    t.c.cliente_id == ator.id, docs.c.enviado_por_tipo == "cliente",
                    docs.c.enviado_em >= relogio.iso(agora - timedelta(hours=24))))).scalar()
                no_caso = c.execute(select(func.count()).select_from(docs).where(and_(
                    docs.c.caso_id == caso_id, docs.c.apagado_em.is_(None)))).scalar()
        if not dono:
            self._negar_cliente(ator, caso_id, caso is not None)
        if caso.status not in STATUS_RECEBE:
            raise ErroConta("este caso não está recebendo documentos agora — fale com o escritório")
        if recentes >= ENVIOS_POR_DIA:
            raise MuitasTentativas(f"no máximo {ENVIOS_POR_DIA} documentos por dia — fale com o escritório")
        if no_caso >= DOCS_POR_CASO:
            raise ErroConta(f"o caso já tem {DOCS_POR_CASO} documentos — fale com o escritório")
        if item is not None:
            if item not in checklist:
                raise ErroConta("esse documento não está no checklist do caso")
            if checklist[item].status in ("validado", "dispensado"):
                raise ErroConta("esse documento já foi conferido pelo escritório")
        if not self.privacidade.consentimento_ativo(ator.id, "atendimento_juridico"):
            raise ErroConta("falta o consentimento para o atendimento jurídico (Minha conta → Privacidade)")

        # o trabalho pesado FORA da transação: OCR (segundos) e a identificação
        texto, paginas, ocr_status = "", 0, "feito"
        try:
            leitura = self.ocr(dados, mime)
            texto, paginas = leitura.texto, len(leitura.paginas)
        except ocr_windows.OcrFalhou:
            ocr_status = "falhou"
        ident = idf.identificar(texto)
        cpfs, cnpjs = idf.numeros(texto)
        confere = self._confere(ator.id, ident.codigo, cpfs, cnpjs)
        destino = item
        if destino is None and ident.codigo in checklist and checklist[ident.codigo].status in ("pendente", "recusado", "recebido"):
            destino = ident.codigo                    # "o sistema identifica": o documento vai para o item que combina

        chave = uuid.uuid4().hex
        doc_id = str(uuid.uuid4())
        self._gravar(chave, dados)
        try:
            with self.banco.transacao() as c:
                atual = c.execute(select(t.c.status, t.c.cliente_id).where(t.c.id == caso_id)).first()
                if atual is None or atual.cliente_id != ator.id or atual.status not in STATUS_RECEBE:
                    raise ErroConta("o caso mudou enquanto o documento era enviado — tente de novo")
                exigido = c.execute(select(d).where(and_(d.c.caso_id == caso_id, d.c.codigo == destino))).first() \
                    if destino else None
                if exigido is not None and exigido.status in ("validado", "dispensado"):
                    exigido, destino = None, None    # conferido no meio do caminho: o documento fica sem item
                c.execute(insert(docs).values(
                    id=doc_id, caso_id=caso_id, exigido_id=exigido.id if exigido is not None else None,
                    nome_arquivo_cifrado=cofre.proteger_texto((nome_arquivo or f"documento.{EXTENSAO[mime]}")[:200]),
                    tipo_mime=mime, tamanho_bytes=len(dados), sha256=hashlib.sha256(dados).hexdigest(),
                    chave_armazenamento=chave, versao_chave=VERSAO_CHAVE, ocr_status=ocr_status,
                    texto_extraido_cifrado=cofre.proteger_texto(texto) if texto else None, enviado_por_tipo="cliente",
                    enviado_em=relogio.iso(agora), identificado_codigo=ident.codigo, identificado_confianca=ident.confianca,
                    documento_confere=confere, ocr_paginas=paginas))
                if exigido is not None and exigido.status in ("pendente", "recusado"):
                    c.execute(update(d).where(d.c.id == exigido.id).values(status="recebido", motivo=None,
                                                                           atualizado_em=relogio.iso(agora)))
                c.execute(insert(self.banco.t("acessos")).values(
                    id=str(uuid.uuid4()), usuario_tipo="cliente", usuario_id=ator.id, caso_id=caso_id,
                    recurso="documento", acao="editar", em=relogio.iso(agora)))
                self.auditoria.registrar(c, ator_tipo="cliente", ator_id=ator.id, acao="documento.enviado",
                                         caso_id=caso_id, detalhe={"item": destino, "identificado": ident.codigo,
                                                                   "confianca": ident.confianca, "confere": confere,
                                                                   "tipo": mime, "ocr": ocr_status})
        except BaseException:
            self._apagar_arquivo(chave)             # nada de arquivo órfão se o banco não gravou
            raise
        return {"id": doc_id, "item": destino, "item_nome": self._nome(destino), "ocr": ocr_status,
                "identificado": {"codigo": ident.codigo, "nome": self._nome(ident.codigo), "confianca": ident.confianca}
                if ident.codigo else None,
                "coerente": idf.coerente(ident, item) if item else None,
                "mensagem": self._mensagem(item, destino, ident, ocr_status)}

    def _confere(self, cliente_id: str, codigo: str | None, cpfs: list[str], cnpjs: list[str]) -> str:
        if (cpfs or cnpjs) and self.contas.documento_do_cliente_em(cliente_id, cpfs, cnpjs):
            return "confere"
        if codigo in idf.DO_TITULAR:
            return "nao_confere" if (cpfs or cnpjs) else "nao_achado"
        return "nao_se_aplica"

    def _mensagem(self, item: str | None, destino: str | None, ident: idf.Identificacao, ocr: str) -> str:
        if ocr == "falhou":
            return ("Recebido, mas não conseguimos ler o texto (foto escura, tremida ou cortada?). O escritório vai "
                    "conferir pela imagem — se puder, tire outra foto com boa luz, com o documento inteiro.")
        if item and ident.codigo and not idf.coerente(ident, item):
            return (f"Recebido em “{self._nome(item)}”, mas parece {self._nome(ident.codigo).lower()}. "
                    "Se foi engano, apague e envie no item certo.")
        if item:
            return f"Recebido em “{self._nome(item)}”. O escritório vai conferir."
        if destino:
            return f"Identificamos: {self._nome(destino)}. Ele já entrou no checklist; o escritório vai conferir."
        if ident.codigo:
            return (f"Identificamos: {self._nome(ident.codigo)} — não está no checklist deste caso; o escritório vai ver "
                    "onde ele entra.")
        return "Recebido. Não conseguimos identificar o tipo do documento; o escritório vai conferir."

    def _negar_cliente(self, ator: Usuario, caso_id: str, existe: bool):
        with self.banco.transacao() as c:
            self.auditoria.registrar(c, ator_tipo="cliente", ator_id=ator.id, acao="caso.acesso_negado",
                                     caso_id=caso_id if existe else None, detalhe={"existe": existe, "pelo": "documentos"})
        raise CasoNaoEncontrado("caso não encontrado")

    def remover(self, ator: Usuario, caso_id: str, doc_id: str) -> dict:
        """O cliente apaga um documento que mandou por engano — enquanto o escritório não conferiu o item."""
        if ator.papel != "cliente":
            raise Proibido("só o cliente apaga o que enviou")
        t, d, docs = self.banco.t("casos"), self.banco.t("documentos_exigidos"), self.banco.t("documentos")
        agora = relogio.iso(relogio.agora())
        with self.banco.transacao() as c:
            r = c.execute(select(docs, t.c.cliente_id).select_from(docs.join(t, docs.c.caso_id == t.c.id)).where(and_(
                docs.c.id == doc_id, docs.c.caso_id == caso_id, docs.c.apagado_em.is_(None),
                docs.c.enviado_por_tipo == "cliente"))).first()
            dono = r is not None and r.cliente_id == ator.id
            if dono:
                exigido = c.execute(select(d).where(d.c.id == r.exigido_id)).first() if r.exigido_id else None
                if exigido is not None and exigido.status == "validado":
                    raise ErroConta("o escritório já conferiu este documento — para trocar, fale com o escritório")
                c.execute(update(docs).where(docs.c.id == doc_id).values(apagado_em=agora, texto_extraido_cifrado=None))
                if exigido is not None and exigido.status == "recebido":
                    outros = c.execute(select(func.count()).select_from(docs).where(and_(
                        docs.c.exigido_id == exigido.id, docs.c.apagado_em.is_(None)))).scalar()
                    if not outros:
                        c.execute(update(d).where(d.c.id == exigido.id).values(status="pendente", atualizado_em=agora))
                self.auditoria.registrar(c, ator_tipo="cliente", ator_id=ator.id, acao="documento.apagado",
                                         caso_id=caso_id, detalhe={"item": exigido.codigo if exigido is not None else None})
        if not dono:
            self._negar_cliente(ator, caso_id, True)
        self._apagar_arquivo(r.chave_armazenamento)
        return {"id": doc_id, "apagado": True}

    def do_cliente(self, caso_id: str) -> list[dict]:
        """Para `meu_caso` (o dono já foi conferido): o que ele enviou e em que pé está — sem o texto lido."""
        d, docs = self.banco.t("documentos_exigidos"), self.banco.t("documentos")
        with self.banco.leitura() as c:
            linhas = c.execute(select(docs.c.id, docs.c.enviado_em, docs.c.identificado_codigo, docs.c.ocr_status,
                                      d.c.codigo, d.c.status, d.c.motivo)
                               .select_from(docs.outerjoin(d, docs.c.exigido_id == d.c.id))
                               .where(and_(docs.c.caso_id == caso_id, docs.c.apagado_em.is_(None)))
                               .order_by(docs.c.enviado_em.desc())).all()
        situacao = {"recebido": "Aguardando a conferência do escritório", "validado": "Conferido pelo escritório",
                    "pendente": "Aguardando a conferência do escritório"}
        return [{"id": x.id, "enviado_em": x.enviado_em, "item": x.codigo, "item_nome": self._nome(x.codigo),
                 "identificado": self._nome(x.identificado_codigo), "lido": x.ocr_status == "feito",
                 "situacao": (f"Recusado: {x.motivo}" if x.status == "recusado" and x.motivo else
                              situacao.get(x.status, "Aguardando o escritório pôr no checklist")),
                 "pode_apagar": x.status != "validado"} for x in linhas]

    # ---------------------------------------------------------------- a equipe
    def da_equipe(self, caso_id: str) -> dict:
        """Para a tela da equipe — chame DEPOIS de `Casos.ver` (confere o acesso e registra a leitura)."""
        d, docs = self.banco.t("documentos_exigidos"), self.banco.t("documentos")
        with self.banco.leitura() as c:
            itens = c.execute(select(d).where(d.c.caso_id == caso_id).order_by(d.c.obrigatorio.desc(), d.c.codigo)).all()
            arquivos = c.execute(select(docs).where(and_(docs.c.caso_id == caso_id, docs.c.apagado_em.is_(None)))
                                 .order_by(docs.c.enviado_em)).all()
        por_item = {i.id: i.codigo for i in itens}
        return {
            "checklist": [{"codigo": i.codigo, "nome": self._nome(i.codigo), "obrigatorio": bool(i.obrigatorio),
                           "status": i.status, "motivo": i.motivo, "origem": i.origem, "conferido_em": i.conferido_em,
                           "documentos": [a.id for a in arquivos if a.exigido_id == i.id]} for i in itens],
            "documentos": [{"id": a.id, "item": por_item.get(a.exigido_id), "tipo": a.tipo_mime,
                            "tamanho": a.tamanho_bytes, "enviado_em": a.enviado_em, "enviado_por": a.enviado_por_tipo,
                            "ocr": a.ocr_status, "paginas": a.ocr_paginas,
                            "identificado": {"codigo": a.identificado_codigo, "nome": self._nome(a.identificado_codigo),
                                             "confianca": a.identificado_confianca} if a.identificado_codigo else None,
                            "documento_confere": a.documento_confere,
                            "texto": cofre.abrir_texto(a.texto_extraido_cifrado) if a.texto_extraido_cifrado else None}
                           for a in arquivos],
            "limites": {"tamanho_max": TAMANHO_MAX},
        }

    def _alcance(self, usuario: Usuario, caso_id: str):
        with self.banco.leitura() as c:
            caso = c.execute(select(self.banco.t("casos")).where(self.banco.t("casos").c.id == caso_id)).first()
        if not Casos._permitido(usuario, caso):
            raise self.casos._negar(usuario, caso_id, caso is not None)
        return caso

    def arquivo(self, usuario: Usuario, caso_id: str, doc_id: str) -> tuple[bytes, str]:
        """O arquivo decifrado para a equipe ver (a leitura vai para `acessos` e para a auditoria)."""
        if usuario.papel not in CONFEREM:
            raise Proibido("só a equipe do caso vê os documentos")
        self._alcance(usuario, caso_id)
        docs = self.banco.t("documentos")
        with self.banco.transacao() as c:
            r = c.execute(select(docs).where(and_(docs.c.id == doc_id, docs.c.caso_id == caso_id,
                                                  docs.c.apagado_em.is_(None)))).first()
            if r is None:
                raise CasoNaoEncontrado("documento não encontrado")
            c.execute(insert(self.banco.t("acessos")).values(
                id=str(uuid.uuid4()), usuario_tipo="usuario", usuario_id=usuario.id, caso_id=caso_id,
                recurso="documento", acao="baixar", em=relogio.iso(relogio.agora())))
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="documento.baixado",
                                     caso_id=caso_id, detalhe={"documento": doc_id})
        dados = cofre.abrir(self._caminho(r.chave_armazenamento).read_bytes())
        if hashlib.sha256(dados).hexdigest() != r.sha256:
            raise ErroConta("o arquivo guardado não confere com o original (integridade) — avise o administrador")
        return dados, r.tipo_mime

    def conferir(self, usuario: Usuario, caso_id: str, item: str, decisao: str, motivo: str | None = None,
                 documento_id: str | None = None) -> dict:
        if decisao not in ("validar", "recusar", "dispensar"):
            raise ErroConta("decisão: 'validar', 'recusar' ou 'dispensar'")
        if usuario.papel not in CONFEREM:
            raise Proibido("só a equipe do caso confere documentos")
        if decisao == "dispensar" and usuario.papel != "advogado":
            raise Proibido("dispensar um documento é decisão do advogado")
        motivo = (motivo or "").strip() or None
        if decisao in ("recusar", "dispensar") and not motivo:
            raise ErroConta("diga o motivo" + (" (ele vai para o cliente)" if decisao == "recusar" else ""))
        self._alcance(usuario, caso_id)
        t, d, docs = self.banco.t("casos"), self.banco.t("documentos_exigidos"), self.banco.t("documentos")
        agora = relogio.iso(relogio.agora())
        avisar = None
        with self.banco.transacao() as c:
            caso = c.execute(select(t).where(t.c.id == caso_id)).first()
            if not Casos._permitido(usuario, caso):
                raise CasoNaoEncontrado("caso não encontrado")
            ex = c.execute(select(d).where(and_(d.c.caso_id == caso_id, d.c.codigo == item))).first()
            if ex is None:
                raise ErroConta("esse documento não está no checklist do caso")
            if documento_id is not None:              # pôr no item um documento que chegou "sem item" (ou em outro)
                feito = c.execute(update(docs).where(and_(docs.c.id == documento_id, docs.c.caso_id == caso_id,
                                                          docs.c.apagado_em.is_(None))).values(exigido_id=ex.id)).rowcount
                if feito != 1:
                    raise ErroConta("documento não encontrado neste caso")
            tem_arquivo = c.execute(select(func.count()).select_from(docs).where(and_(
                docs.c.exigido_id == ex.id, docs.c.apagado_em.is_(None)))).scalar()
            if decisao == "validar" and not tem_arquivo:
                raise ErroConta("não há documento enviado neste item para validar")
            novo = {"validar": "validado", "recusar": "recusado", "dispensar": "dispensado"}[decisao]
            c.execute(update(d).where(d.c.id == ex.id).values(status=novo, motivo=motivo, conferido_por=usuario.id,
                                                              conferido_em=agora, atualizado_em=agora))
            c.execute(insert(self.banco.t("acessos")).values(
                id=str(uuid.uuid4()), usuario_tipo="usuario", usuario_id=usuario.id, caso_id=caso_id,
                recurso="documento", acao="editar", em=agora))
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="documento.conferido",
                                     caso_id=caso_id, detalhe={"item": item, "decisao": decisao, "com_motivo": bool(motivo)})
            status = caso.status
            if novo in ("validado", "dispensado") and status == "aguardando_documentos" and not fx.condicoes_documentos(
                    [(bool(r.obrigatorio), r.status) for r in c.execute(select(d.c.obrigatorio, d.c.status)
                                                                       .where(d.c.caso_id == caso_id))]):
                status = self.casos.transicionar(c, Ator.sistema(), caso, "documentos_completos")["status"]
            elif novo == "recusado" and status == "documentos_completos" and ex.obrigatorio:
                if usuario.papel != "advogado":
                    raise Proibido("o caso já está com os documentos completos: só o advogado reabre a coleta")
                status = self.casos.transicionar(c, Ator.de_usuario(usuario), caso, "aguardando_documentos",
                                                 f"documento recusado: {self._nome(item)}")["status"]
            if novo == "recusado":
                avisar = caso.cliente_id
        if avisar:
            self.contas.enviar(self.contas.email_do_titular("cliente", avisar), "O escritório precisa de outro documento",
                               f"No seu caso, o documento “{self._nome(item)}” precisa ser enviado de novo. "
                               f"Motivo: {motivo}. Entre no portal, abra o caso e envie outra foto ou arquivo.")
        return {"item": item, "status": novo, "caso_status": status}
