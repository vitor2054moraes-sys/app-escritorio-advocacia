"""Módulo 3 (versão mínima, sessão 10): o rascunho de análise da IA para o advogado.

Fluxo (as regras são as de `docs/regras_do_agente.md` e o fluxo é o do `db/schema.sql`):
1. Só advogado da área ou administrador pede, e só se:
   - a equipe já conferiu o relato pseudonimizado ("Conferi o relato");
   - o cliente consentiu com a análise por IA (LGPD: finalidade separada e opcional);
   - o caso está com documentos completos (ou pendente / correção pedida / análise anterior que falhou).
2. O caso vai para "Em análise" e a análise é REGISTRADA antes da chamada: uma falha fica gravada e dá para tentar de novo.
   Sessão 13: a chamada sai do pedido HTTP e vai para a FILA em segundo plano (`infra/fila.py`), gravada na mesma
   transação. Falha transitória (rede, API sobrecarregada) tenta de novo sozinha, até 3 vezes; as outras falham na hora.
3. A IA recebe só o que pode:
   - o relato PSEUDONIMIZADO;
   - a área e a urgência;
   - a lista de documentos (tipo e situação).

   O texto lido pelo OCR NÃO vai, porque não passa pela pseudonimização (regra 12).
4. A resposta passa pelo validador do formato (`docs/modelo_resposta.json`) e pelo VERIFICADOR de fontes, que é código
   (`dominio/verificacao.py`): o que a IA escreveu em "verificacao" não vale.
   Sessão 14: antes, cada afirmação de lei com trecho citado é conferida no MCP "leis" (`infra/leis.py`, fora da
   transação): o artigo existe, não está revogado e o trecho está no texto → "verificada" por `mcp_leis`, com o link
   oficial. Senão fica pendente com o motivo. MCP desligado ou fora do ar: pendente, e o advogado confere na revisão.
5. Status:
   - formato válido e toda afirmação verificada (ou pedido recusado pela IA, regra 15) → "Análise concluída" → "Em
     revisão";
   - senão → "Pendente", e o advogado assume a conferência das fontes na revisão.

   Nada vai ao cliente sem revisão aprovada (regra 2, já garantida pelo fluxo).
6. Auditoria: quem pediu, a versão, o modelo, o formato, quantas pendentes e os tokens. Nunca o conteúdo.
"""
from __future__ import annotations

import json
import sys
import uuid
from collections import Counter
from pathlib import Path

from sqlalchemy import func, insert, select, update

from .. import config
from ..infra import ia as ia_infra
from ..infra import leis as leis_infra
from ..infra import relogio
from ..infra.fila import Fila, Tarefa, TentarDeNovo
from ..infra.fila import situacao as fila_situacao
from ..infra.auditoria import Auditoria
from ..infra.banco import Banco
from ..dominio import verificacao
from .casos import Ator, CasoNaoEncontrado, Casos, abrir_relato
from .contas import ErroConta, Proibido, Usuario
from .revisao import notas_para_ia

PODEM_PEDIR = ("advogado", "admin")
STATUS_PEDE = ("documentos_completos", "pendente", "correcao_solicitada", "em_analise")
DOCS = config.RAIZ / "docs"
AGENTES = config.RAIZ / ".claude" / "agents"


class IaDesligada(ErroConta):
    status_http = 409


def _ler(p: Path) -> str:
    return p.read_text(encoding="utf-8") if p.exists() else ""


def _sem_cabecalho(texto: str) -> str:
    """Tira o cabeçalho YAML (---) dos arquivos de agente."""
    if texto.startswith("---"):
        fim = texto.find("\n---", 3)
        if fim != -1:
            return texto[fim + 4:].lstrip()
    return texto


class Analise:
    def __init__(self, banco: Banco, auditoria: Auditoria, casos: Casos, privacidade, modelo: ia_infra.ModeloIA | None,
                 fila: Fila, leis: leis_infra.Leis | None = None):
        self.banco, self.auditoria, self.casos, self.privacidade = banco, auditoria, casos, privacidade
        self.modelo = modelo
        self.leis = leis              # sessão 14: MCP "leis" (None = desligado: tudo de lei fica para o advogado)
        self.fila = fila
        fila.registrar("analise", self._executar, self._desistir)
        self.schema = json.loads(_ler(DOCS / "modelo_resposta.json"))
        self.fontes = {f["id"]: f for f in json.loads(_ler(DOCS / "fontes.json"))["fontes"]}

    def situacao(self) -> dict:
        return ia_infra.situacao(self.modelo)

    # ---------------------------------------------------------------- o pedido para a IA
    def sistema(self, area: str) -> str:
        """A parte FIXA por área (vai com cache): as 18 regras, o método comum, o agente da área e as fontes dela."""
        fontes_area = [{"id": f["id"], "nome": f["nome"], "dispositivos": f.get("dispositivos", [])}
                       for f in self.fontes.values() if "*" in f.get("areas", []) or area in f.get("areas", [])]
        return "\n\n".join([
            "Você escreve o RASCUNHO de análise jurídica para o advogado de um escritório brasileiro. Siga as regras "
            "abaixo, o método comum e o arquivo da área. Responda só no formato pedido (JSON). Se a entrada trouxer "
            "notas_da_revisao, refaça a análise atendendo às notas do advogado.",
            "# Regras do agente jurídico\n" + _ler(DOCS / "regras_do_agente.md"),
            "# Método comum\n" + _ler(DOCS / "agentes" / "comum.md"),
            f"# Área: {area}\n" + _sem_cabecalho(_ler(AGENTES / f"advogado-{area}.md")),
            "# Catálogo de fontes desta área (use só estes fonte_id; o resto vai para o_que_pesquisar)\n"
            + json.dumps(fontes_area, ensure_ascii=False, sort_keys=True),
        ])

    def _entrada(self, c, caso, com_notas: bool) -> str:
        rel, d = self.banco.t("relatos"), self.banco.t("documentos_exigidos")
        relato = c.execute(select(rel.c.texto_pseudonimizado).where(rel.c.caso_id == caso.id)
                           .order_by(rel.c.criado_em.desc()).limit(1)).scalar()
        docs = [{"codigo": r.codigo, "obrigatorio": bool(r.obrigatorio), "situacao": r.status}
                for r in c.execute(select(d.c.codigo, d.c.obrigatorio, d.c.status).where(d.c.caso_id == caso.id)
                                   .order_by(d.c.codigo))]
        return json.dumps({
            "caso_id": caso.id, "area": caso.area_codigo,
            "urgencia": {"nivel": caso.urgencia, "motivos": json.loads(caso.motivos_urgencia or "[]")},
            "relato_pseudonimizado": abrir_relato(relato) or "",
            "documentos": docs,
            "versao_modelo_resposta": self.schema.get("$id") or self.schema.get("title"),
            # sessão 11: o advogado pediu correção — as notas dele, pseudonimizadas (regra 12)
            "notas_da_revisao": notas_para_ia(self.banco, c, caso.id) if com_notas else None,
        }, ensure_ascii=False)

    # ---------------------------------------------------------------- pedir a análise (vai para a fila)
    def analisar(self, usuario: Usuario, caso_id: str) -> dict:
        """Confere tudo, registra a análise e põe a chamada na fila. Devolve o caso "Em análise", com a tarefa."""
        if usuario.papel not in PODEM_PEDIR:
            raise Proibido("só advogado da área ou administrador pede a análise da IA")
        if self.modelo is None:
            raise IaDesligada(self.situacao()["explicacao"])
        t, an = self.banco.t("casos"), self.banco.t("analises")
        with self.banco.transacao() as c:
            caso = c.execute(select(t).where(t.c.id == caso_id)).first()
            if not Casos._permitido(usuario, caso):
                raise CasoNaoEncontrado("caso não encontrado")
            if caso.status not in STATUS_PEDE:
                raise ErroConta("a análise da IA vem depois dos documentos completos")
            if caso.status == "em_analise":
                ultima = c.execute(select(an).where(an.c.caso_id == caso_id).order_by(an.c.versao.desc()).limit(1)).first()
                if ultima is not None and ultima.concluida_em is None:
                    raise ErroConta("já há uma análise em andamento neste caso")
            if not caso.pseudonimizacao_conferida_em:
                raise ErroConta("antes da IA, um advogado confere o relato pseudonimizado (botão 'Conferi o relato')")
            if not self.privacidade.consentimento_ativo(caso.cliente_id, "analise_por_ia"):
                raise ErroConta("o cliente não autorizou a análise por IA: a análise fica com o advogado")
            if caso.status != "em_analise":
                self.casos.transicionar(c, Ator.sistema(), caso, "em_analise")
            versao = (c.execute(select(func.max(an.c.versao)).where(an.c.caso_id == caso_id)).scalar() or 0) + 1
            aid, agora = str(uuid.uuid4()), relogio.iso(relogio.agora())
            c.execute(insert(an).values(id=aid, caso_id=caso_id, versao=versao, modelo=self.modelo.nome,
                                        modelo_resposta=str(self.schema.get("$id") or "?"), iniciada_em=agora))
            # a carga só leva ids e números (sem dado pessoal); o relato é lido do banco na hora de rodar. As notas da
            # revisão entram se o pedido veio de "correção pedida" (o status já mudou quando a tarefa rodar)
            self.fila.por(c, "analise", caso_id, {"analise_id": aid, "versao": versao,
                                                   "com_notas": caso.status == "correcao_solicitada"})
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="analise.pedida", caso_id=caso_id,
                                     detalhe={"versao": versao, "modo": self.modelo.nome})
        return self.casos.ver(usuario, caso_id)

    def andamento(self, usuario: Usuario, caso_id: str) -> dict:
        """Só a situação do pedido (status do caso, versão, fila) — a tela consulta a cada poucos segundos enquanto a
        tarefa roda. Não mostra conteúdo do caso, então não grava "acesso ao caso" a cada consulta (a auditoria não
        vira ruído); quem não pode ver o caso recebe o mesmo "não encontrado" (e a tentativa é registrada)."""
        t, an = self.banco.t("casos"), self.banco.t("analises")
        with self.banco.leitura() as c:
            caso = c.execute(select(t).where(t.c.id == caso_id)).first()
            permitido = Casos._permitido(usuario, caso) and usuario.papel != "cliente"
            if permitido:
                ultima = c.execute(select(an.c.versao, an.c.concluida_em, an.c.erro).where(an.c.caso_id == caso_id)
                                   .order_by(an.c.versao.desc()).limit(1)).first()
                tarefa = fila_situacao(self.banco, c, caso_id, "analise")
        if not permitido:
            raise self.casos._negar(usuario, caso_id, caso is not None)
        return {"status": caso.status, "versao": ultima.versao if ultima else None,
                "concluida_em": ultima.concluida_em if ultima else None, "erro": ultima.erro if ultima else None,
                "fila": tarefa}

    # ---------------------------------------------------------------- rodar (o trabalhador da fila chama)
    def _executar(self, t: Tarefa) -> None:
        aid, versao, caso_id = t.carga["analise_id"], t.carga["versao"], t.caso_id
        if self.modelo is None:
            raise IaDesligada(self.situacao()["explicacao"])
        an, tc = self.banco.t("analises"), self.banco.t("casos")
        with self.banco.leitura() as c:
            ana = c.execute(select(an).where(an.c.id == aid)).first()
            if ana is None or ana.concluida_em is not None:
                return                                    # já resolvida (ou apagada com os exemplos): nada a fazer
            caso = c.execute(select(tc).where(tc.c.id == caso_id)).first()
            entrada = self._entrada(c, caso, bool(t.carga.get("com_notas")))
            area = caso.area_codigo
        try:
            resposta = self.modelo.analisar(self.sistema(area), entrada, self.schema, area)
        except ia_infra.IaFalhou as e:
            if e.transitoria:
                raise TentarDeNovo(str(e)) from e
            raise
        self._gravar(caso_id, aid, versao, resposta, self._conferir(resposta.dados))

    def _conferir(self, dados: dict) -> dict[str, dict]:
        """Código da afirmação -> {"ok", "motivo", "link"}. Só afirmação de lei do catálogo conferível no MCP "leis",
        com artigo. Id repetido na resposta não é confirmado (não dá para saber qual das duas foi conferida)."""
        if self.leis is None:
            return {}
        afirmacoes = dados.get("afirmacoes") or []
        vezes = Counter(str(x.get("id") or "").strip() for x in afirmacoes)
        saida: dict[str, dict] = {}
        for x in afirmacoes:
            codigo = str(x.get("id") or "").strip()
            fonte = self.fontes.get(x.get("fonte_id") or "")
            if not codigo or not x.get("artigo") or not leis_infra.conferivel(fonte):
                continue
            if vezes[codigo] > 1:
                saida[codigo] = {"ok": False, "motivo": "id repetido na resposta da IA", "link": None}
                continue
            try:
                ok, motivo, leitura = self.leis.conferir_afirmacao(fonte, x.get("artigo"), x.get("trecho_citado"))
            except leis_infra.LeisIndisponivel:
                ok, motivo, leitura = False, "o MCP 'leis' não respondeu: conferir na revisão", None
            link = leitura.fonte if leitura and (leitura.fonte or "").startswith("https://normas.leg.br/") else None
            saida[codigo] = {"ok": ok, "motivo": motivo, "link": link}
        return saida

    def _desistir(self, t: Tarefa, erro: str) -> None:
        self._falhou(t.caso_id, t.carga["analise_id"], t.carga["versao"], erro)

    def _falhou(self, caso_id: str, aid: str, versao: int, erro: str) -> None:
        an = self.banco.t("analises")
        with self.banco.transacao() as c:
            c.execute(update(an).where(an.c.id == aid).values(erro=erro[:300], concluida_em=relogio.iso(relogio.agora())))
            self.auditoria.registrar(c, ator_tipo="ia", ator_id=None, acao="analise.falhou", caso_id=caso_id,
                                     detalhe={"versao": versao})

    def _gravar(self, caso_id: str, aid: str, versao: int, r: ia_infra.RespostaIA,
                conferencia: dict[str, dict] | None = None) -> None:
        sys.path.insert(0, str(config.RAIZ / "tools"))
        from validar_rascunhos import validar                   # o mesmo validador dos rascunhos (biblioteca padrão)
        valido = not validar(r.dados, self.schema, self.schema)
        conferencia = conferencia or {}
        conferidas = {k: "mcp_leis" for k, v in conferencia.items() if v["ok"]}
        motivos = {k: v["motivo"] for k, v in conferencia.items() if not v["ok"] and v["motivo"]}
        afirm = verificacao.verificar(r.dados, self.fontes, conferidas, motivos)
        agora = relogio.iso(relogio.agora())
        pend = verificacao.pendentes(afirm)
        recusa = bool(r.dados.get("recusa"))
        an, af, t = self.banco.t("analises"), self.banco.t("afirmacoes"), self.banco.t("casos")
        with self.banco.transacao() as c:
            c.execute(update(an).where(an.c.id == aid).values(
                modelo=r.modelo[:80], resposta_json=json.dumps(r.dados, ensure_ascii=False), schema_valido=int(valido),
                afirmacoes_pendentes=pend, tokens_entrada=r.tokens_entrada, tokens_saida=r.tokens_saida,
                concluida_em=agora))
            vistos: set[str] = set()
            for a in afirm:
                codigo = a.codigo if a.codigo not in vistos else f"{a.codigo}-{len(vistos) + 1}"
                vistos.add(codigo)
                ok = a.verificacao == "verificada"
                c.execute(insert(af).values(id=str(uuid.uuid4()), analise_id=aid, codigo=codigo[:40], texto=a.texto,
                                            fonte_id=a.fonte_id, artigo=a.artigo, trecho_citado=a.trecho_citado,
                                            verificacao=a.verificacao, motivo_pendencia=a.motivo,
                                            verificada_por=conferidas.get(a.codigo) if ok else None,
                                            verificada_em=agora if ok else None,
                                            url_oficial=((conferencia.get(a.codigo) or {}).get("link") or None) if ok else None))
            self.auditoria.registrar(c, ator_tipo="ia", ator_id=None, acao="analise.gerada", caso_id=caso_id, detalhe={
                "versao": versao, "modo": self.modelo.nome, "formato_valido": valido, "afirmacoes": len(afirm),
                "pendentes": pend, "recusa": recusa, "conferidas_mcp_leis": len(conferidas),
                "tokens_entrada": r.tokens_entrada, "tokens_saida": r.tokens_saida})
            caso = c.execute(select(t).where(t.c.id == caso_id)).first()
            if valido and (pend == 0 or recusa):
                self.casos.transicionar(c, Ator.sistema(), caso, "analise_concluida")
                caso = c.execute(select(t).where(t.c.id == caso_id)).first()
                self.casos.transicionar(c, Ator.sistema(), caso, "em_revisao")
            else:
                self.casos.transicionar(c, Ator.sistema(), caso, "pendente")
