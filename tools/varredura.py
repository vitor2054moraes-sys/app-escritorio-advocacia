r"""Varredura de segurança do código com três ferramentas abertas do GitHub, JÁ INSTALADAS neste computador
(decisão do usuário: "use o que já temos" — este script não baixa nem instala nada):

- gitleaks (github.com/gitleaks/gitleaks) — segredo no histórico do git e nos arquivos (mascarado: `--redact`);
- Semgrep   (github.com/semgrep/semgrep)   — análise estática do Python e do JavaScript (OWASP Top 10, segredos);
- Trivy     (github.com/aquasecurity/trivy) — vulnerabilidade conhecida nas dependências fixadas (requirements*.txt).

Caminhos FIXOS (uma variável de ambiente não escolhe o executável): `%USERPROFILE%\.ferramentas-seguranca` e o venv
`%USERPROFILE%\.venvs\semgrep`. Nenhum código do projeto sai do computador: o Semgrep roda com `--metrics=off` (só
baixa as regras públicas) e o Trivy só baixa a base de vulnerabilidades.

    py -3.12 tools/varredura.py   # relatório em .tmp/varredura/ (fora do git); saída 1 = achado ALTA/CRÍTICA, 2 = ferramenta não rodou
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CASA = Path.home()
EXECUTAVEIS = {
    "gitleaks": (CASA / ".ferramentas-seguranca" / "gitleaks-8.30.1" / "bin" / "gitleaks.exe", "8.30.1"),
    "semgrep": (CASA / ".venvs" / "semgrep" / "Scripts" / "semgrep.exe", "1.182.1"),
    "trivy": (CASA / ".ferramentas-seguranca" / "trivy-0.76.1" / "bin" / "trivy.exe", "0.76.1"),
}
REGRAS_SEMGREP = ("p/python", "p/javascript", "p/owasp-top-ten", "p/secrets")
FORA = ("repos", "graph", ".tmp", "htmlcov", ".pytest_cache", "__pycache__", ".git")
SAIDA = RAIZ / ".tmp" / "varredura"
SEVERIDADES = ("CRÍTICA", "ALTA", "MÉDIA", "BAIXA")


def _rodar(cmd: list[str], timeout: int = 900) -> subprocess.CompletedProcess:
    amb = dict(os.environ, PYTHONUTF8="1", SEMGREP_SEND_METRICS="off")
    return subprocess.run(cmd, cwd=RAIZ, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, env=amb)


def _fora(caminho: str) -> bool:
    p = caminho.replace("\\", "/").removeprefix("./")
    return any(p == f or p.startswith(f + "/") or f"/{f}/" in f"/{p}" for f in FORA)


def _copia_do_que_o_git_leva(destino: Path) -> Path:
    """Os arquivos versionados e os novos ainda não ignorados, copiados para `destino`. Sessão 15: o `gitleaks dir .`
    lia também `repos/` e `graph/` (~670 MB de terceiros, fora do git) e passou dos 15 minutos."""
    nomes = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=RAIZ,
                           capture_output=True, check=True).stdout.split(b"\0")
    for nome in filter(None, nomes):
        rel = nome.decode("utf-8")
        if (RAIZ / rel).is_file() and not _fora(rel):
            (destino / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(RAIZ / rel, destino / rel)
    return destino


def gitleaks(tmp: Path) -> tuple[list[dict], str]:
    exe = EXECUTAVEIS["gitleaks"][0]
    achados = []
    copia = _copia_do_que_o_git_leva(tmp / "arquivos")
    for modo, alvo in (("git", "."), ("dir", str(copia))):
        saida = tmp / f"gitleaks_{modo}.json"
        feito = _rodar([str(exe), modo, alvo, "--redact", "--no-banner", "--exit-code", "0", "--report-format", "json",
                        "--report-path", str(saida)])
        if feito.returncode != 0 or not saida.exists():
            raise RuntimeError(f"o gitleaks ({modo}) não terminou: {feito.stderr.strip()[-200:]}")
        for x in json.loads(saida.read_text(encoding="utf-8") or "[]") if saida.exists() else []:
            if modo == "dir":
                x["File"] = os.path.relpath(x.get("File", ""), copia)
            achados.append({"severidade": "ALTA", "regra": x.get("RuleID"), "arquivo": x.get("File"),
                            "linha": x.get("StartLine"), "onde": "histórico" if modo == "git" else "arquivos",
                            "descricao": x.get("Description", "")})
    return achados, "histórico do git e os arquivos que o git leva (versionados e novos não ignorados)"


def semgrep(tmp: Path) -> tuple[list[dict], str]:
    saida = tmp / "semgrep.json"
    cmd = [str(EXECUTAVEIS["semgrep"][0]), "scan", "--metrics=off", "--quiet", "--json", "--output", str(saida)]
    for r in REGRAS_SEMGREP:
        cmd += ["--config", r]
    for f in FORA:
        cmd += ["--exclude", f]
    _rodar(cmd + ["."])
    d = json.loads(saida.read_text(encoding="utf-8")) if saida.exists() else {"results": []}
    if not saida.exists() or any(e.get("level") == "error" for e in d.get("errors", [])):
        raise RuntimeError(f"o Semgrep não terminou: {[str(e.get('message'))[:120] for e in d.get('errors', [])][:3]}")
    mapa = {"ERROR": "ALTA", "WARNING": "MÉDIA", "INFO": "BAIXA"}
    lidos = len(d.get("paths", {}).get("scanned", []))
    return [{"severidade": mapa.get(x["extra"].get("severity"), "BAIXA"), "regra": x["check_id"].split(".")[-1],
             "arquivo": x["path"], "linha": x["start"]["line"], "descricao": x["extra"].get("message", "")[:300]}
            for x in d.get("results", []) if not _fora(x["path"])], f"{lidos} arquivos lidos"


def trivy(tmp: Path) -> tuple[list[dict], str]:
    saida = tmp / "trivy.json"
    cmd = [str(EXECUTAVEIS["trivy"][0]), "fs", "--quiet", "--scanners", "vuln,secret",
           "--file-patterns", r"pip:requirements.*\.txt", "--format", "json", "--output", str(saida)]
    for f in FORA:
        cmd += ["--skip-dirs", f]
    _rodar(cmd + ["."])
    d = json.loads(saida.read_text(encoding="utf-8")) if saida.exists() else {}
    mapa = {"CRITICAL": "CRÍTICA", "HIGH": "ALTA", "MEDIUM": "MÉDIA", "LOW": "BAIXA", "UNKNOWN": "BAIXA"}
    achados = []
    for r in d.get("Results", []):
        for v in r.get("Vulnerabilities") or []:
            achados.append({"severidade": mapa.get(v["Severity"], "BAIXA"), "regra": v["VulnerabilityID"],
                            "arquivo": r["Target"], "pacote": f"{v['PkgName']} {v['InstalledVersion']}",
                            "correcao": v.get("FixedVersion"), "descricao": (v.get("Title") or "")[:200]})
        for s in r.get("Secrets") or []:
            achados.append({"severidade": "ALTA", "regra": s["RuleID"], "arquivo": r["Target"],
                            "linha": s.get("StartLine"), "descricao": "segredo no arquivo"})
    alvos = [r["Target"] for r in d.get("Results", [])]
    if not alvos:
        raise RuntimeError("o Trivy não achou nenhum requirements*.txt para conferir")
    return achados, "conferiu " + ", ".join(alvos)


def rodar() -> dict:
    inicio = datetime.now()
    r: dict = {"quando": inicio.isoformat(timespec="seconds"), "ferramentas": {}}
    with tempfile.TemporaryDirectory(prefix="juridico-varredura-") as t:
        for nome, f in (("gitleaks", gitleaks), ("semgrep", semgrep), ("trivy", trivy)):
            exe, versao = EXECUTAVEIS[nome]
            if not exe.exists():
                r["ferramentas"][nome] = {"ok": False, "versao": versao, "erro": f"não instalado em {exe}", "achados": []}
                continue
            print(f"rodando {nome} {versao}…", flush=True)
            try:
                achados, alcance = f(Path(t))
                r["ferramentas"][nome] = {"ok": True, "versao": versao, "alcance": alcance, "achados": achados}
            except Exception as e:  # noqa: BLE001 — uma ferramenta fora não derruba as outras
                r["ferramentas"][nome] = {"ok": False, "versao": versao, "erro": f"{type(e).__name__}: {e}"[:300],
                                          "achados": []}
    todos = [a for f in r["ferramentas"].values() for a in f["achados"]]
    r["resumo"] = {s: sum(a["severidade"] == s for a in todos) for s in SEVERIDADES}
    r["duracao_s"] = round((datetime.now() - inicio).total_seconds())
    return r


def relatorio(r: dict) -> Path:
    linhas = [f"# Varredura de segurança — {r['quando']}", "",
              "Ferramentas: " + ", ".join(f"{n} {f['versao']}" for n, f in r["ferramentas"].items()), "",
              "| Severidade | Quantidade |", "|---|---|"] + [f"| {s} | {n} |" for s, n in r["resumo"].items()]
    for nome, f in r["ferramentas"].items():
        linhas += ["", f"## {nome}", ""]
        if not f.get("ok"):
            linhas.append(f"Não rodou: {f.get('erro')}")
            continue
        linhas.append(f"Alcance: {f['alcance']}.")
        linhas += [] if f["achados"] else ["Nenhum achado."]
        for a in f["achados"]:
            onde = f"{a.get('arquivo', '')}{':' + str(a['linha']) if a.get('linha') else ''}"
            extra = f" — {a['pacote']} → {a.get('correcao') or 'sem correção'}" if a.get("pacote") else ""
            linhas.append(f"- **{a['severidade']}** `{a['regra']}` {onde}{extra}: {a.get('descricao', '')}")
    SAIDA.mkdir(parents=True, exist_ok=True)
    (SAIDA / "ultima.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    destino = SAIDA / f"varredura_{r['quando'][:10]}.md"
    destino.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return destino


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    r = rodar()
    destino = relatorio(r)
    print(json.dumps(r["resumo"], ensure_ascii=False), f"({r['duracao_s']} s) — relatório: {destino}")
    for nome, f in r["ferramentas"].items():
        if not f["ok"]:
            print(f"  {nome}: {f['erro']}")
    if not all(f["ok"] for f in r["ferramentas"].values()):
        return 2                                   # alguma ferramenta não rodou: a varredura não vale
    return 1 if r["resumo"]["CRÍTICA"] or r["resumo"]["ALTA"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
