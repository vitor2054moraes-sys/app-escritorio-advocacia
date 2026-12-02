"""Triagem (módulo 1): o cliente conta o caso; o sistema guarda, pseudonimiza, classifica e põe na fila certa.

`enviar_relato` faz TUDO numa transação (ou nada entra): o caso, o relato cifrado + a cópia pseudonimizada (cifrada
também; é a única que a IA vai ler — regra 12), o mapa dos pseudônimos cifrado, o resultado do classificador (cifrado:
as palavras achadas podem revelar saúde, crime ou violência), o histórico de área e as mudanças de status
(rascunho → triagem; com a área clara, → aguardando documentos, com o checklist da área).

Ordem (revisão, sessão 05): primeiro pseudonimiza, DEPOIS classifica e mede a urgência sobre o texto com marcadores — um
nome como "Maria da Penha" ou um e-mail "joao.preso@…" não vira palavra-chave.

Sem área clara (nenhuma palavra, empate ou uma palavra só), o caso FICA em "triagem" e SEM área (o palpite fica na
triagem): a equipe define a área (`definir_area`, com motivo guardado cifrado) e aí o checklist nasce.

O cliente vê os casos dele por FASE (nunca "recusado", "pendente" ou outro status interno antes de o escritório falar com
ele — regra 2), o checklist e o que escreveu; nunca a análise. Tentativa de abrir caso alheio fica na auditoria.
O vínculo conta↔caso é do escritório: o CPF do portal é declaração (sessão 04); `conferir_identidade` é o selo da equipe.

Serviços por área (sessão 07, decisão do usuário): no painel, o cliente pode escolher um SERVIÇO (`docs/servicos.json`,
"Problema com uma compra", "Fui demitido"…). O caso já abre na área do serviço, com o checklist dela; o classificador roda
do mesmo jeito e a opinião dele fica guardada. Se ele concorda, a área fica com confiança 'alta'; se não, 'baixa' — e a
equipe CONFIRMA a área (`confirmar_area`) ou troca (`definir_area`, também com o caso aguardando documentos).
`conferir_pseudonimizacao`: o advogado confirma que leu o relato com marcadores (nome que o cliente não listou, dado de
saúde) — o módulo 3 só manda o relato à IA com essa conferência.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from sqlalchemy import and_, func, insert, select, update

from ..dominio import triagem as tr
from ..infra import cofre, relogio
from ..infra.auditoria import Auditoria
from ..infra.banco import Banco
from .areas import CATALOGO, carregar_catalogo
from .casos import Ator, CasoNaoEncontrado, Casos
from .contas import ErroConta, MuitasTentativas, Proibido, Usuario

SERVICOS = CATALOGO.parent / "servicos.json"
RELATO_MIN, RELATO_MAX = 30, 8000
MAX_ENVOLVIDOS = 20
CASOS_POR_DIA = 5                 # por cliente, em 24 h (o portal não vira fonte de lixo na fila do escritório)
CONFIANCA_SEGUE = ("alta", "media")   # com essas, o checklist nasce sozinho; com 'baixa' ou sem área, a equipe decide

# o que o CLIENTE vê de cada status: as etapas internas de análise e revisão viram uma só (regra 2)
FASE_CLIENTE = {
    "rascunho": "Recebido", "triagem": "Em triagem no escritório", "aguardando_documentos": "Aguardando documentos",
    "documentos_completos": "Documentos completos", "em_analise": "Em análise pelo escritório",
    "pendente": "Em análise pelo escritório", "analise_concluida": "Em análise pelo escritório",
    "em_revisao": "Em análise pelo escritório", "correcao_solicitada": "Em análise pelo escritório",
    "aprovado": "Em análise pelo escritório", "recusado": "Em análise pelo escritório",
    "enviado_cliente": "Resposta enviada", "em_execucao": "Em andamento", "monitoramento": "Em acompanhamento",
    "encerrado": "Encerrado",
}


@dataclass(frozen=True)
class Envolvido:
    nome: str
    tipo: str = "pessoa"


def _hoje_brasilia():
    return (relogio.agora() - timedelta(hours=3)).date()


def _cifrar_json(valor) -> str:
    return cofre.proteger_texto(json.dumps(valor, ensure_ascii=False))


def _abrir_json(guardado: str | None):
    """Aceita o cifrado (o normal) e o JSON em claro (bancos de antes da revisão da sessão 05)."""
    if not guardado:
        return None
    return json.loads(cofre.abrir_texto(guardado) if cofre.protegido(guardado) else guardado)


class Triagem:
    def __init__(self, banco: Banco, auditoria: Auditoria, casos: Casos, privacidade, catalogo: Path = CATALOGO,
                 servicos: Path = SERVICOS):
        self.banco = banco
        self.auditoria = auditoria
        self.casos = casos
        self.privacidade = privacidade
        self.catalogo = carregar_catalogo(catalogo)
        self._areas = {a["codigo"]: a for a in self.catalogo["areas"]}
        lista = json.loads(Path(servicos).read_text(encoding="utf-8"))["servicos"]
        fora = [s["codigo"] for s in lista if s["area"] not in self._areas]
        if fora:
            raise ValueError(f"serviço com área que não existe no catálogo: {fora}")
        self.servicos = {s["codigo"]: s for s in lista}

    # ---------------------------------------------------------------- formulário
    def formulario(self) -> dict:
        """O que a tela do cliente precisa: as áreas (para a dica opcional) e as perguntas que ajudam a contar o caso."""
        return {"areas": [{"codigo": a["codigo"], "nome": a["nome"], "descricao": a.get("descricao", ""),
                           "perguntas": a.get("perguntas_triagem", [])} for a in self.catalogo["areas"]],
                "servicos": [{"codigo": s["codigo"], "titulo": s["titulo"], "descricao": s["descricao"], "area": s["area"],
                              "area_nome": self._areas[s["area"]]["nome"],
                              "perguntas": self._areas[s["area"]].get("perguntas_triagem", [])}
                             for s in self.servicos.values()],
                "limites": {"relato_min": RELATO_MIN, "relato_max": RELATO_MAX, "envolvidos_max": MAX_ENVOLVIDOS},
                "versao_catalogo": self.catalogo["versao"]}

    # ---------------------------------------------------------------- validação
    def _validar(self, relato: str, envolvidos, area_sugerida: str | None) -> tuple[str, list[tr.Envolvido]]:
        texto = (relato or "").strip()
        if len(texto) < RELATO_MIN:
            raise ErroConta(f"conte um pouco mais (pelo menos {RELATO_MIN} letras)")
        if len(texto) > RELATO_MAX:
            raise ErroConta(f"o relato passou de {RELATO_MAX} letras — resuma; os documentos vêm depois")
        envs = list(envolvidos or [])
        if len(envs) > MAX_ENVOLVIDOS:
            raise ErroConta(f"no máximo {MAX_ENVOLVIDOS} pessoas ou empresas envolvidas")
        out = []
        for e in envs:
            nome = " ".join((e.nome or "").split())
            if not 2 <= len(nome) <= 120:
                raise ErroConta("nome de pessoa ou empresa envolvida: de 2 a 120 letras")
            if e.tipo not in ("pessoa", "empresa"):
                raise ErroConta("envolvido: 'pessoa' ou 'empresa'")
            out.append(tr.Envolvido(nome, e.tipo))
        if area_sugerida is not None and area_sugerida not in self._areas:
            raise ErroConta("área sugerida desconhecida")
        return texto, out

    # ---------------------------------------------------------------- peças
    def _gerar_checklist(self, c, caso_id: str, area: str) -> int:
        """Obrigatórios (bloqueiam a análise) e recomendados da ÁREA. Os condicionais dependem do relato: ficam para a
        coleta (módulo 2) e para a IA (módulo 3)."""
        d = self.banco.t("documentos_exigidos")
        cat = self._areas[area]
        agora = relogio.iso(relogio.agora())
        ja = {r.codigo for r in c.execute(select(d.c.codigo).where(d.c.caso_id == caso_id))}
        n = 0
        for codigos, obrigatorio in ((cat.get("documentos_obrigatorios", []), 1), (cat.get("documentos_recomendados", []), 0)):
            for cod in codigos:
                if cod in ja:
                    continue
                c.execute(insert(d).values(id=str(uuid.uuid4()), caso_id=caso_id, codigo=cod, obrigatorio=obrigatorio,
                                           origem="area", status="pendente", atualizado_em=agora))
                ja.add(cod)
                n += 1
        return n

    def _historico_area(self, c, caso_id: str, de: str | None, para: str, motivo: str, nota: str | None = None,
                        por: str | None = None, evidencia: str | None = None) -> None:
        c.execute(insert(self.banco.t("historico_area")).values(
            id=str(uuid.uuid4()), caso_id=caso_id, de_area=de, para_area=para, motivo=motivo, evidencia=evidencia,
            em=relogio.iso(relogio.agora()), nota_cifrada=cofre.proteger_texto(nota) if nota else None,
            por_usuario_id=por))

    def _caso(self, c, caso_id: str):
        t = self.banco.t("casos")
        return c.execute(select(t).where(t.c.id == caso_id)).first()

    def _registrar_negacao(self, ator_tipo: str, ator_id: str, acao: str, caso_id: str | None, detalhe: dict) -> None:
        """Numa transação PRÓPRIA (não volta atrás com o erro que vem depois) — regra 14."""
        with self.banco.transacao() as c:
            self.auditoria.registrar(c, ator_tipo=ator_tipo, ator_id=ator_id, acao=acao, caso_id=caso_id, detalhe=detalhe)

    def _recentes(self, c, cliente_id: str, agora) -> int:
        t = self.banco.t("casos")
        return c.execute(select(func.count()).select_from(t).where(and_(
            t.c.cliente_id == cliente_id, t.c.criado_em >= relogio.iso(agora - timedelta(hours=24))))).scalar()

    # ---------------------------------------------------------------- o cliente envia
    def enviar_relato(self, ator: Usuario, relato: str, envolvidos=(), area_sugerida: str | None = None,
                      servico: str | None = None) -> dict:
        if ator.papel != "cliente":
            raise Proibido("só o cliente conta o caso pelo portal")
        if servico is not None and servico not in self.servicos:
            raise ErroConta("serviço desconhecido")
        if servico is not None:
            area_sugerida = self.servicos[servico]["area"]
        texto, envs = self._validar(relato, envolvidos, area_sugerida)
        agora = relogio.agora()
        cl_t = self.banco.t("clientes")
        with self.banco.leitura() as c:   # conferências baratas ANTES do trabalho pesado (revisão de segurança, sessão 05)
            if self._recentes(c, ator.id, agora) >= CASOS_POR_DIA:
                raise MuitasTentativas(f"no máximo {CASOS_POR_DIA} casos novos por dia — fale com o escritório")
            tipo_cliente = c.execute(select(cl_t.c.tipo).where(cl_t.c.id == ator.id)).scalar()
        if not self.privacidade.consentimento_ativo(ator.id, "atendimento_juridico"):
            raise ErroConta("falta o consentimento para o atendimento jurídico (Minha conta → Privacidade)")
        ps = tr.pseudonimizar(texto, envs, ator.nome, cliente_empresa=tipo_cliente == "pj")
        cl = tr.classificar_area(ps.texto, self.catalogo)
        urg = tr.detectar_urgencia(ps.texto, self.catalogo, _hoje_brasilia())
        concorda = cl.area is not None and cl.confianca in CONFIANCA_SEGUE
        if servico is not None:     # o serviço escolhido define a área; a opinião do classificador diz se a equipe confere
            area, segue, confianca = self.servicos[servico]["area"], True, None
            confianca = "alta" if concorda and cl.area == area else "baixa"
        else:
            segue = concorda
            area = cl.area if segue else None         # o palpite com confiança baixa fica só na triagem
            confianca = cl.confianca if area else None
        cliente = Ator("cliente", ator.id, "cliente")
        with self.banco.transacao() as c:
            if self._recentes(c, ator.id, agora) >= CASOS_POR_DIA:      # de novo, dentro da transação (BEGIN IMMEDIATE)
                raise MuitasTentativas(f"no máximo {CASOS_POR_DIA} casos novos por dia — fale com o escritório")
            caso_id, numero = self.casos.inserir_caso(c, cliente, ator.id, area, urg.nivel, list(urg.motivos),
                                                      area_confianca=confianca)
            if servico is not None:
                t_casos = self.banco.t("casos")
                c.execute(update(t_casos).where(t_casos.c.id == caso_id).values(servico_codigo=servico))
            c.execute(insert(self.banco.t("relatos")).values(
                id=str(uuid.uuid4()), caso_id=caso_id, texto_cifrado=cofre.proteger_texto(texto),
                texto_pseudonimizado=cofre.proteger_texto(ps.texto), criado_em=relogio.iso(agora)))
            for marcador, (tipo, valor) in ps.mapa.items():
                c.execute(insert(self.banco.t("pseudonimos")).values(
                    caso_id=caso_id, marcador=marcador, tipo=tipo, valor_cifrado=cofre.proteger_texto(valor)))
            c.execute(insert(self.banco.t("triagens")).values(
                caso_id=caso_id, versao_catalogo=self.catalogo["versao"], area_sugerida_cliente=area_sugerida,
                confianca_motivo=cl.motivo,
                ranking_json=_cifrar_json([{"area": p.area, "palavras": list(p.palavras)} for p in cl.ranking]),
                urgencia_json=_cifrar_json({"nivel": urg.nivel, "motivos": list(urg.motivos),
                                            "conferir_data": urg.conferir_data, "explicacao": list(urg.explicacao)}),
                envolvidos_json=json.dumps({"pessoa": sum(e.tipo == "pessoa" for e in envs),
                                            "empresa": sum(e.tipo == "empresa" for e in envs)}),
                nao_achados_cifrado=_cifrar_json(list(ps.nao_achados)) if ps.nao_achados else None,
                area_classificada=cl.area, area_classificada_confianca=cl.confianca if cl.area else None,
                criado_em=relogio.iso(agora)))
            if area:
                self._historico_area(c, caso_id, None, area, "triagem",
                                     evidencia=f"servico:{servico}" if servico else None)
            self.casos.transicionar(c, cliente, self._caso(c, caso_id), "triagem")
            if segue:
                self._gerar_checklist(c, caso_id, area)
                self.casos.transicionar(c, Ator.sistema(), self._caso(c, caso_id), "aguardando_documentos")
            # só o NÍVEL da urgência na auditoria (encadeada, não se apaga): "violência doméstica" seria dado sensível
            self.auditoria.registrar(c, ator_tipo="cliente", ator_id=ator.id, acao="triagem.relato_enviado", caso_id=caso_id,
                                     detalhe={"area": area, "confianca": confianca, "urgencia": urg.nivel,
                                              "servico": servico, "pseudonimos": ps.contagem()})
        return {"id": caso_id, "numero": numero, "status": "aguardando_documentos" if segue else "triagem",
                "area": area, "confianca": confianca, "urgencia": urg.nivel, "servico": servico}

    # ---------------------------------------------------------------- o cliente acompanha
    def _checklist(self, c, caso_id: str) -> list[dict]:
        d = self.banco.t("documentos_exigidos")
        docs = self.catalogo.get("documentos", {})
        return [{"codigo": r.codigo, "nome": docs.get(r.codigo, {}).get("nome", r.codigo),
                 "por_que": docs.get(r.codigo, {}).get("por_que", ""), "obrigatorio": bool(r.obrigatorio),
                 "status": r.status}
                for r in c.execute(select(d).where(d.c.caso_id == caso_id).order_by(d.c.obrigatorio.desc(), d.c.codigo))]

    @staticmethod
    def _historico_cliente(linhas) -> list[dict]:
        """O andamento como o cliente vê: as fases, sem repetir a mesma fase seguida."""
        out = []
        for para, em in linhas:
            fase = FASE_CLIENTE.get(para, "Em andamento")
            if not out or out[-1]["nome"] != fase:
                out.append({"nome": fase, "em": em})
        return out

    def meus_casos(self, ator: Usuario) -> list[dict]:
        if ator.papel != "cliente":
            raise Proibido("só para o cliente")
        t, d = self.banco.t("casos"), self.banco.t("documentos_exigidos")
        with self.banco.leitura() as c:
            pend = dict(c.execute(select(d.c.caso_id, func.count()).where(and_(d.c.obrigatorio == 1, d.c.status != "validado",
                                                                               d.c.status != "dispensado"))
                                  .group_by(d.c.caso_id)).all())
            return [{"id": r.id, "numero": r.numero_interno, "situacao": FASE_CLIENTE.get(r.status, "Em andamento"),
                     "area": r.area_codigo, "area_nome": self._areas.get(r.area_codigo, {}).get("nome"),
                     "servico": self.servicos.get(r.servico_codigo or "", {}).get("titulo"),
                     "criado_em": r.criado_em, "documentos_pendentes": pend.get(r.id, 0)}
                    for r in c.execute(select(t).where(t.c.cliente_id == ator.id).order_by(t.c.criado_em.desc()))]

    def meu_caso(self, ator: Usuario, caso_id: str) -> dict:
        """O caso do PRÓPRIO cliente: a fase, o andamento, a área, o checklist e o relato que ele escreveu. Nunca a
        análise nem os status internos (regra 2). Caso de outro = 404, e a tentativa fica na auditoria."""
        if ator.papel != "cliente":
            raise Proibido("só para o cliente")
        h, rel = self.banco.t("historico_status"), self.banco.t("relatos")
        with self.banco.transacao() as c:
            caso = self._caso(c, caso_id)
            dono = caso is not None and caso.cliente_id == ator.id
            if dono:
                c.execute(insert(self.banco.t("acessos")).values(
                    id=str(uuid.uuid4()), usuario_tipo="cliente", usuario_id=ator.id, caso_id=caso_id, recurso="caso",
                    acao="ver", em=relogio.iso(relogio.agora())))
                historico = self._historico_cliente((r.para, r.em) for r in c.execute(
                    select(h.c.para, h.c.em).where(h.c.caso_id == caso_id).order_by(h.c.ordem)))
                relato = c.execute(select(rel.c.texto_cifrado).where(rel.c.caso_id == caso_id)
                                   .order_by(rel.c.criado_em.desc()).limit(1)).scalar()
                checklist = self._checklist(c, caso_id)
        if not dono:
            self._registrar_negacao("cliente", ator.id, "caso.acesso_negado", caso_id if caso is not None else None,
                                    {"existe": caso is not None, "pelo": "portal"})
            raise CasoNaoEncontrado("caso não encontrado")
        return {"id": caso.id, "numero": caso.numero_interno, "situacao": FASE_CLIENTE.get(caso.status, "Em andamento"),
                "area": caso.area_codigo, "area_nome": self._areas.get(caso.area_codigo, {}).get("nome"),
                "servico": self.servicos.get(caso.servico_codigo or "", {}).get("titulo"),
                "recebe_documentos": caso.status in ("triagem", "aguardando_documentos", "documentos_completos"),
                "criado_em": caso.criado_em, "historico": historico, "checklist": checklist,
                "relato": cofre.abrir_texto(relato) if relato else None}

    # ---------------------------------------------------------------- a equipe
    def ver_triagem(self, caso_id: str) -> dict:
        """Para a tela da equipe — chame DEPOIS de `Casos.ver`, que confere o acesso e registra a leitura."""
        tg, cl, t = self.banco.t("triagens"), self.banco.t("clientes"), self.banco.t("casos")
        with self.banco.leitura() as c:
            r = c.execute(select(tg).where(tg.c.caso_id == caso_id)).first()
            linha = c.execute(select(cl.c.id, cl.c.tipo, cl.c.identidade_conferida_em, t.c.pseudonimizacao_conferida_em,
                                     t.c.servico_codigo, t.c.area_codigo, t.c.area_confianca, t.c.status)
                              .select_from(cl.join(t, t.c.cliente_id == cl.c.id)).where(t.c.id == caso_id)).first()
        out = {"cliente": {"id": linha.id if linha else None, "tipo": linha.tipo if linha else None,
                           "identidade_conferida_em": linha.identidade_conferida_em if linha else None},
               "pseudonimizacao_conferida_em": linha.pseudonimizacao_conferida_em if linha else None}
        servico = self.servicos.get((linha.servico_codigo if linha else None) or "")
        if servico:
            out["servico"] = {"codigo": servico["codigo"], "titulo": servico["titulo"], "area": servico["area"]}
        # área escolhida pelo cliente (serviço) que o classificador não confirmou: a equipe confirma ou troca
        out["area_a_confirmar"] = bool(linha and linha.area_codigo and linha.area_confianca == "baixa"
                                       and linha.status in ("aguardando_documentos", "documentos_completos"))
        if r is not None:
            out.update(versao_catalogo=r.versao_catalogo, area_sugerida_cliente=r.area_sugerida_cliente,
                       confianca_motivo=r.confianca_motivo, ranking=_abrir_json(r.ranking_json),
                       urgencia=_abrir_json(r.urgencia_json), envolvidos=json.loads(r.envolvidos_json),
                       nomes_nao_achados=_abrir_json(r.nao_achados_cifrado) or [],
                       area_classificada=r.area_classificada, area_classificada_confianca=r.area_classificada_confianca)
        return out

    def _do_alcance(self, usuario: Usuario, caso_id: str, acao: str):
        """Lê o caso e confere o acesso FORA da transação de escrita; sem acesso: auditoria + 404 (regra 14)."""
        with self.banco.leitura() as c:
            caso = self._caso(c, caso_id)
        if not Casos._permitido(usuario, caso):
            raise self.casos._negar(usuario, caso_id, caso is not None)
        return caso

    def definir_area(self, usuario: Usuario, caso_id: str, area: str, motivo: str) -> dict:
        """A equipe define a área de um caso que ficou em triagem (com motivo, guardado cifrado): checklist da área e
        "aguardando documentos". Só advogado ou administrador; o advogado, só nos casos que ele pode ver.
        Sessão 07: também TROCA a área de um caso aguardando documentos (o serviço escolhido pelo cliente não era o
        caso): o checklist da área nova entra e os itens AINDA PENDENTES da área antiga saem como dispensados."""
        if usuario.papel not in ("advogado", "admin"):
            raise Proibido("só advogado ou administrador define a área")
        if area not in self._areas:
            raise ErroConta("área desconhecida")
        if not (motivo or "").strip():
            raise ErroConta("diga o motivo")
        self._do_alcance(usuario, caso_id, "definir_area")
        with self.banco.transacao() as c:
            caso = self._caso(c, caso_id)
            if not Casos._permitido(usuario, caso):        # mudou entre a leitura e a transação
                raise CasoNaoEncontrado("caso não encontrado")
            if caso.status not in ("triagem", "aguardando_documentos"):
                raise ErroConta("a área só se define (ou troca) com o caso em triagem ou aguardando documentos")
            if caso.status == "aguardando_documentos" and caso.area_codigo == area:
                raise ErroConta("o caso já está nessa área — para manter, use 'Confirmar a área'")
            c.execute(insert(self.banco.t("acessos")).values(
                id=str(uuid.uuid4()), usuario_tipo="usuario", usuario_id=usuario.id, caso_id=caso_id, recurso="caso",
                acao="editar", em=relogio.iso(relogio.agora())))
            t = self.banco.t("casos")
            c.execute(update(t).where(t.c.id == caso_id).values(area_codigo=area, area_confianca="alta",
                                                                 atualizado_em=relogio.iso(relogio.agora())))
            self._historico_area(c, caso_id, caso.area_codigo, area, "correcao_do_advogado", nota=motivo.strip(),
                                 por=usuario.id)
            if caso.status == "aguardando_documentos":
                self._dispensar_da_area_antiga(c, caso_id, area)
            self._gerar_checklist(c, caso_id, area)
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="triagem.area_definida",
                                     caso_id=caso_id, detalhe={"de": caso.area_codigo, "para": area, "com_motivo": True})
            if caso.status == "triagem":
                r = self.casos.transicionar(c, Ator.sistema(), self._caso(c, caso_id), "aguardando_documentos")
            else:
                r = {"id": caso_id, "de": caso.status, "status": caso.status}
        return {**r, "area": area}

    def _dispensar_da_area_antiga(self, c, caso_id: str, nova: str) -> None:
        cat = self._areas[nova]
        fica = set(cat.get("documentos_obrigatorios", [])) | set(cat.get("documentos_recomendados", []))
        d = self.banco.t("documentos_exigidos")
        c.execute(update(d).where(and_(d.c.caso_id == caso_id, d.c.origem == "area", d.c.status == "pendente",
                                       d.c.codigo.notin_(fica)))
                  .values(status="dispensado", motivo="a área do caso mudou", atualizado_em=relogio.iso(relogio.agora())))

    def confirmar_area(self, usuario: Usuario, caso_id: str) -> dict:
        """A equipe confirma a área que veio do SERVIÇO escolhido pelo cliente (o classificador não concordou)."""
        if usuario.papel not in ("advogado", "admin"):
            raise Proibido("só advogado ou administrador confirma a área")
        self._do_alcance(usuario, caso_id, "confirmar_area")
        t = self.banco.t("casos")
        with self.banco.transacao() as c:
            caso = self._caso(c, caso_id)
            if not Casos._permitido(usuario, caso):
                raise CasoNaoEncontrado("caso não encontrado")
            if not caso.area_codigo:
                raise ErroConta("o caso ainda não tem área: defina a área")
            if caso.area_confianca == "alta":
                return {"id": caso_id, "area": caso.area_codigo, "area_confianca": "alta"}
            c.execute(update(t).where(t.c.id == caso_id).values(area_confianca="alta",
                                                                 atualizado_em=relogio.iso(relogio.agora())))
            self._historico_area(c, caso_id, caso.area_codigo, caso.area_codigo, "correcao_do_advogado",
                                 nota="área confirmada", por=usuario.id)
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="triagem.area_confirmada",
                                     caso_id=caso_id, detalhe={"area": caso.area_codigo})
        return {"id": caso_id, "area": caso.area_codigo, "area_confianca": "alta"}

    def conferir_pseudonimizacao(self, usuario: Usuario, caso_id: str) -> dict:
        """O advogado leu o relato com marcadores e confirma que nada pessoal sobrou (nome não listado, saúde…). O
        módulo 3 só manda o relato à IA com isto feito."""
        if usuario.papel not in ("advogado", "admin"):
            raise Proibido("só advogado ou administrador confere o relato")
        self._do_alcance(usuario, caso_id, "conferir_pseudonimizacao")
        agora = relogio.iso(relogio.agora())
        t = self.banco.t("casos")
        with self.banco.transacao() as c:
            caso = self._caso(c, caso_id)
            if not Casos._permitido(usuario, caso):
                raise CasoNaoEncontrado("caso não encontrado")
            if caso.pseudonimizacao_conferida_em:
                return {"id": caso_id, "pseudonimizacao_conferida_em": caso.pseudonimizacao_conferida_em}
            c.execute(update(t).where(t.c.id == caso_id).values(pseudonimizacao_conferida_em=agora,
                                                                 pseudonimizacao_conferida_por=usuario.id))
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="caso.pseudonimizacao_conferida",
                                     caso_id=caso_id)
        return {"id": caso_id, "pseudonimizacao_conferida_em": agora}

    def conferir_identidade(self, usuario: Usuario, cliente_id: str) -> dict:
        """Selo da equipe: a identidade do cliente foi conferida (documento com foto contra o cadastro). Advogado só de
        cliente com caso que ele pode ver; administrador de qualquer um."""
        if usuario.papel not in ("advogado", "admin"):
            raise Proibido("só advogado ou administrador confere a identidade")
        cl, t = self.banco.t("clientes"), self.banco.t("casos")
        agora = relogio.iso(relogio.agora())
        with self.banco.transacao() as c:
            r = c.execute(select(cl.c.id, cl.c.identidade_conferida_em, cl.c.anonimizado_em).where(cl.c.id == cliente_id)).first()
            pode = r is not None and (usuario.papel == "admin" or any(
                Casos._permitido(usuario, x) for x in c.execute(select(t).where(t.c.cliente_id == cliente_id))))
            if pode and r.anonimizado_em:
                raise ErroConta("conta anonimizada (pedido de exclusão atendido)")
            if pode and r.identidade_conferida_em:
                return {"cliente_id": cliente_id, "identidade_conferida_em": r.identidade_conferida_em}
            if pode:
                c.execute(update(cl).where(cl.c.id == cliente_id).values(identidade_conferida_em=agora,
                                                                        identidade_conferida_por=usuario.id))
                self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="cliente.identidade_conferida",
                                         detalhe={"cliente": cliente_id})
        if not pode:
            self._registrar_negacao("usuario", usuario.id, "cliente.acesso_negado", None,
                                    {"existe": r is not None, "pelo": "identidade"})
            raise CasoNaoEncontrado("cliente não encontrado")
        return {"cliente_id": cliente_id, "identidade_conferida_em": agora}
