"""Confere as leis de `docs/fontes.json` no MCP "leis" (leis-mcp, versão fixa do `.mcp.json`). Sessão 14.

    py -3.12 tools/conferir_fontes.py              # só mostra; não muda o catálogo
    py -3.12 tools/conferir_fontes.py --gravar     # grava a verificação no catálogo
    py -3.12 tools/conferir_fontes.py --so cc cpc  # só estas fontes

Para cada fonte do tipo lei com `verificacao.como == "mcp_leis"`:
1. lê cada dispositivo listado (intervalo de até 15 artigos: todos; "e seguintes": o primeiro). A fonte sem dispositivo
   listado tem o art. 1º lido, para achar a norma;
2. confere (`juridico/infra/leis.py` → `julgar`):
   - a URN da norma achada é a do catálogo (a Constituição, pelo título);
   - a fonte não dá a norma como revogada;
   - o artigo existe e não está revogado nem vetado (no texto e no normas.leg.br/Senado);
3. tudo certo → `verificada`, com a data, o commit do acervo e a data da captura do texto. Algo errado → continua
   `pendente`, com o problema escrito.

O que NÃO confere: se o assunto escrito no catálogo é o que o artigo diz. Isso é do advogado, com o relatório em
`.tmp/conferencia_fontes/AAAA-MM-DD.md`, que traz o começo do texto de cada artigo ao lado do assunto. Regra 6: "sem
revogação registrada" não quer dizer "vigente".

Rede: o leis-mcp baixa o texto da norma do GitHub (acervo ctresb/leis) e manda só a URN ao normas.leg.br e ao Senado.
Sai com código 1 se alguma fonte ficar com problema.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
from juridico.infra.leis import ArtigoInvalido, Leis, LeisIndisponivel, conferivel, norma_do_catalogo  # noqa: E402

CATALOGO = RAIZ / "docs" / "fontes.json"
RELATORIOS = RAIZ / ".tmp" / "conferencia_fontes"
TRECHO_RELATORIO = 280


def hoje() -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=3)).date().isoformat()      # Brasília, sem horário de verão


def conferir_fonte(leis: Leis, fonte: dict) -> tuple[dict, list[dict]]:
    """(verificação nova, linhas do relatório)."""
    linhas, problemas, acervo, captura = [], [], None, None
    dispositivos = fonte.get("dispositivos") or [{"artigo": "art. 1º", "assunto": "(sem dispositivo listado: só achar a norma)"}]
    for d in dispositivos:
        try:
            leituras = leis.conferir(fonte, d["artigo"])
        except ArtigoInvalido as e:
            problemas.append(f"{d['artigo']}: {e}")
            linhas.append({"artigo": d["artigo"], "assunto": d.get("assunto"), "ok": False, "motivo": str(e)})
            continue
        for x in leituras:
            acervo, captura = acervo or x.acervo, captura or x.capturada_em
            if not x.ok:
                problemas.append(f"{x.citacao}: {x.motivo}")
            linhas.append({"artigo": d["artigo"], "assunto": d.get("assunto"), "citacao": x.citacao, "ok": x.ok,
                           "motivo": x.motivo, "avisos": x.avisos, "texto": x.texto, "fonte": x.fonte})
    if problemas:
        nova = {"status": "pendente", "como": "mcp_leis", "verificado_em": None, "problema": "; ".join(problemas)[:500]}
    else:
        nova = {"status": "verificada", "como": "mcp_leis", "verificado_em": hoje(), "acervo": acervo,
                "texto_capturado_em": captura}
    return nova, linhas


def gravar(conferidas: dict[str, dict]) -> None:
    """Troca só o objeto `verificacao` de cada fonte, na linha dela: o resto do arquivo fica como está."""
    texto = CATALOGO.read_text(encoding="utf-8")
    saida = []
    for linha in texto.splitlines(keepends=True):
        m = re.match(r'\s*\{"id": "([^"]+)"', linha)
        if m and m.group(1) in conferidas:
            nova = json.dumps(conferidas[m.group(1)], ensure_ascii=False)
            linha, n = re.subn(r'"verificacao": \{[^{}]*\}', lambda _: f'"verificacao": {nova}', linha)
            if n != 1:
                raise SystemExit(f"fonte {m.group(1)}: não achei UM objeto 'verificacao' na linha")
        saida.append(linha)
    novo = "".join(saida)
    json.loads(novo)                                    # o catálogo continua JSON válido, ou nada é gravado
    CATALOGO.write_text(novo, encoding="utf-8")


def relatorio(resultados: list[tuple[dict, dict, list[dict]]]) -> Path:
    RELATORIOS.mkdir(parents=True, exist_ok=True)
    caminho = RELATORIOS / f"{hoje()}.md"
    partes = [f"# Conferência das leis do catálogo no MCP \"leis\" — {hoje()}", "",
              "Compare o ASSUNTO (do catálogo) com o TEXTO (do acervo). A ferramenta só confere que a norma e o artigo "
              "existem e que a fonte não os dá como revogados; \"sem revogação registrada\" não quer dizer \"vigente\".", ""]
    for fonte, nova, linhas in resultados:
        partes.append(f"## {fonte['id']} — {fonte['nome']} ({fonte['referencia']}): **{nova['status']}**")
        if nova.get("problema"):
            partes.append(f"- PROBLEMA: {nova['problema']}")
        if nova.get("acervo"):
            partes.append(f"- acervo `{nova['acervo']}`, texto capturado em {nova.get('texto_capturado_em')}")
        for x in linhas:
            texto = re.sub(r"\s+", " ", (x.get("texto") or "").replace("*", ""))[:TRECHO_RELATORIO]
            partes.append(f"- **{x.get('citacao') or x['artigo']}** ({x['artigo']}: {x.get('assunto')}) — "
                          f"{'ok' if x['ok'] else 'PROBLEMA: ' + str(x.get('motivo'))}")
            for a in x.get("avisos") or []:
                partes.append(f"  - aviso: {a}")
            if texto:
                partes.append(f"  > {texto}{'…' if len(x.get('texto') or '') > TRECHO_RELATORIO else ''}")
        partes.append("")
    caminho.write_text("\n".join(partes), encoding="utf-8")
    return caminho


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--gravar", action="store_true", help="grava a verificação em docs/fontes.json")
    ap.add_argument("--so", nargs="*", help="só estas fontes (ids)")
    args = ap.parse_args(argv)
    leis = Leis.do_ambiente()
    if leis is None:
        print("o MCP 'leis' está desligado (JURIDICO_LEIS=desligado) ou o uvx não foi achado")
        return 1
    catalogo = json.loads(CATALOGO.read_text(encoding="utf-8"))
    fontes = [f for f in catalogo["fontes"] if conferivel(f) and (not args.so or f["id"] in args.so)]
    resultados, conferidas = [], {}
    for fonte in fontes:
        try:
            norma_do_catalogo(fonte)
            nova, linhas = conferir_fonte(leis, fonte)
        except (ArtigoInvalido, LeisIndisponivel) as e:
            nova, linhas = {"status": "pendente", "como": "mcp_leis", "verificado_em": None, "problema": str(e)[:500]}, []
        print(f"{fonte['id']:<10} {nova['status']:<11} {nova.get('problema') or ''}")
        resultados.append((fonte, nova, linhas))
        conferidas[fonte["id"]] = nova
    caminho = relatorio(resultados)
    print(f"relatório: {caminho}")
    if args.gravar:
        gravar(conferidas)
        print(f"catálogo gravado: {sum(v['status'] == 'verificada' for v in conferidas.values())} verificada(s) de {len(conferidas)}")
    return 1 if any(v["status"] != "verificada" for v in conferidas.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
