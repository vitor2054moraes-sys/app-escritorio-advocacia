r"""CI local: os rascunhos combinam entre si + toda a suíte com cobertura mínima de 80% (regra do prompt).

    & "$env:USERPROFILE\.venvs\app-advocacia\Scripts\python.exe" tools\ci.py
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
MINIMO = 80


def main() -> int:
    etapas = [
        ("rascunhos", [sys.executable, str(RAIZ / "tools" / "validar_rascunhos.py")]),
        ("respostas dos advogados-agentes", [sys.executable, str(RAIZ / "tools" / "conferir_respostas.py")]),
        ("testes + cobertura", [sys.executable, "-m", "pytest", "-q", "--cov=juridico", "--cov-report=term-missing:skip-covered",
                                f"--cov-fail-under={MINIMO}"]),
    ]
    for nome, cmd in etapas:
        print(f"== {nome}", flush=True)
        r = subprocess.run(cmd, cwd=RAIZ)
        if r.returncode != 0:
            print(f"FALHOU: {nome}")
            return r.returncode
    print("CI ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
