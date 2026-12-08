# App de Advocacia

**Software for Brazilian law firms. It covers a client portal, triage by area of law and document collection by photo
with OCR. It drafts an AI analysis with source verification and keeps an audit trail. It is built around attorney-client
confidentiality and the LGPD (Brazil's GDPR).**

[![CI](https://github.com/vitor2054moraes-sys/app-escritorio-advocacia/actions/workflows/ci.yml/badge.svg)](https://github.com/vitor2054moraes-sys/app-escritorio-advocacia/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.162-009688?logo=fastapi&logoColor=white)
![PostgreSQL and SQLite](https://img.shields.io/badge/database-PostgreSQL%20%7C%20SQLite-336791?logo=postgresql&logoColor=white)
![Coverage](https://img.shields.io/badge/coverage-92%25-2E7D32)

🇧🇷 [Leia em português](README.md) · The user interface and the domain (Brazilian law) are in Portuguese.

![Demo: the client describes the case and uploads an ID photo, which is read and identified; the lawyer requests the AI analysis, checks each source, approves and sends a message; the client reads the reply in the portal](docs/imagens/demonstracao.gif)

*Demo with fictitious data (45 s), end to end:
1. the client describes the case and an ID photo is read by OCR;
2. the AI drafts the analysis, with every claim pending until it is checked;
3. the lawyer checks the sources, approves, and sends their own message;
4. the client reads the reply in the portal.*

---

## In one sentence
The client describes the case and photographs documents. The system classifies the area of law, detects urgency, reads
and identifies each document, and hands the lawyer a draft analysis. In that draft, **no legal claim counts without a
verified source**. The lawyer checks, edits and approves it, and the client receives **a message from the lawyer**,
never the AI's analysis.

## Status

| Module | Status | What it delivers |
|---|---|---|
| 0. Foundation | done | Case workflow that cannot skip steps, roles and confidentiality, accounts, chained audit log, hardened API |
| 1. Triage | done | Client's account of the case, area of law, urgency, pseudonymization |
| 2. Collection | done | Services by area, document photos, OCR, document identification, team review |
| 3. AI analysis | **minimal version** | Draft by Claude with structured output, source verifier in code, zero-cost demo |
| 4. Review | done | The lawyer checks each source, edits while keeping the original, approves, asks the AI for a correction or declines, and sends the client their own message |
| 5 to 7 | planned | Deadlines and calculations, execution, monitoring |

The full plan is in [docs/plano.md](docs/plano.md) and each module is in [docs/modulos/](docs/modulos/). Every
technical decision is explained in [docs/decisoes_tecnicas.md](docs/decisoes_tecnicas.md) (Portuguese).

## Technical highlights

### AI on a short leash (module 3)
- **What the AI gets:**
  - only a lawyer of the case's area can request an analysis;
  - only after the team has reviewed the pseudonymized account, and only with the client's separate, optional consent
    to AI processing (LGPD);
  - the model receives only **pseudonymized** text (`[PESSOA_1]`, `[CPF_1]`…), the area, the urgency and the list of
    documents;
  - OCR text is never sent.
- **How it answers:**
  - **structured output** (the response's JSON Schema) through the official Claude SDK;
  - prompt caching on the fixed part: the 18 agent rules, the area agent and the source catalog.
- **A source verifier written in code:**
  - whatever the model labels "verified" is ignored;
  - a claim without a catalog source, without an article, or not yet checked by a tool stays *pending*, with the
    reason;
  - the case moves to "Pending" for the lawyer to check.
- **Failures, tests and demo:**
  - the analysis is recorded before the call, so failures are kept and can be retried;
  - the call runs in a **background queue** (a database table, no Redis): transient API errors go back to the
    queue with a delay, up to 3 attempts, and a task cut off by a server crash restarts on its own;
  - refusals, truncation and broken JSON are handled;
  - tests use a fake model;
  - the demo replays recorded answers at no cost, and real calls switch on with an API key.

### Runs on Windows, Linux and in the cloud
| Piece | Windows (default) | Elsewhere |
|---|---|---|
| Vault | Windows DPAPI | AES-256-GCM with a master key from a secrets manager/KMS |
| OCR | `Windows.Media.Ocr` (nothing to install) | Tesseract + pdftoppm |
| Database | local SQLite | PostgreSQL (`JURIDICO_BANCO_URL`) |

- **Swappable interfaces:** all three pieces are chosen by environment variable.
- **One test suite, three environments:** CI runs it on Windows, on Linux (real AES-GCM and Tesseract) and on
  PostgreSQL 17 (one schema per test).
- **What PostgreSQL caught:** two real race conditions that SQLite had hidden, now fixed:
  - 12 concurrent logins got past the 5-attempt limit;
  - 4 concurrent first-access requests created 4 admins.

### Security and privacy
- **Access:**
  - every route declares its policy, denied by default, and the app refuses to start if one is missing;
  - lawyers only see their own area.
- **Accounts:**
  - mandatory TOTP 2FA with QR code and recovery codes;
  - scrypt passwords with OWASP parameters, rejecting the 5,000 most leaked ones;
  - two-secret sessions: an `HttpOnly` cookie plus a per-session request key in a header, because a `127.0.0.1`
    cookie is valid on any port.
- **API protections:** strict CSP, `TrustedHost`, anti-CSRF header, and the camera allowed only for the site itself.
- **Encrypted personal data:** names, IDs, e-mails, phone numbers, case accounts and files, stored with opaque names
  outside synced folders.
- **Audit log:** append-only and HMAC-chained, with an anchor outside the database that even catches deletion of the
  chain's tail. It rejects anything that looks like a CPF, CNPJ or e-mail.
- **LGPD rights:** view and export one's data, consent per purpose, deadline-tracked requests and anonymization.
- **Checks:** gitleaks, Semgrep and Trivy, plus a written list of common attacks checked
  ([docs/verificacao_ataques_comuns.md](docs/verificacao_ataques_comuns.md)).

### Engineering
- **Layers:**

  | Layer | Role |
  |---|---|
  | `api/` | thin HTTP |
  | `casos_de_uso/` | use cases |
  | `dominio/` | pure rules |
  | `infra/` | database, vault, OCR, AI, audit |

- **Database:** SQLAlchemy 2 Core with a reflected schema and Alembic migrations of frozen SQL. A test checks that the
  migrations build the same database as [db/schema.sql](db/schema.sql).
- **Case workflow:** a transition table enforced by the database itself; no change can skip a step.
- **Front end:** dependency-free JavaScript that renders only through `textContent`.
- **Tests:** 215, with a CI-enforced 80% minimum coverage (currently 92%). They include common attacks, client
  isolation, real OCR and concurrent writes.

## How to run

**Windows** (the law office setup):

```powershell
py -3.12 -m venv "$env:USERPROFILE\.venvs\app-advocacia"
$py = "$env:USERPROFILE\.venvs\app-advocacia\Scripts\python.exe"
& $py -m pip install -r requirements-dev.txt -c requirements-travado.txt
.\demo.ps1                    # demo with FICTITIOUS data at http://127.0.0.1:8791
.\demo.ps1 codigo             # the demo's current 2FA code
& $py tools\ci.py             # draft files + tests with 80% minimum coverage
```

**Linux, container or cloud:**

```bash
sudo apt install tesseract-ocr tesseract-ocr-por poppler-utils
python3.12 -m pip install -r requirements-dev.txt -r requirements-linux.txt -c requirements-travado.txt
export JURIDICO_CHAVE_MESTRA="$(python -m juridico chave-mestra | tail -n 1)"   # in the cloud: from a secrets manager
export JURIDICO_BANCO_URL="postgresql+psycopg://user@host/juridico"            # optional: SQLite if unset
python -m juridico demo
```

For real Claude calls, install `requirements-ia.txt` and set `ANTHROPIC_API_KEY` in the local `.env`. Each analysis
uses API credits.

## About

A personal project, built in short sessions with AI assistance (Claude Code) as a pair programmer. The requirements and
business decisions are the author's. Code and security review agents checked the code, and each finding became a test.

The area, service and source catalogs and the privacy notice are **drafts** that need legal review before any real
use. All people, cases and documents in the examples are fictitious.

## License
[MIT](LICENSE). The leaked-password list (`juridico/dados/senhas_comuns.txt`) comes from SecLists, also MIT (the notice
is in the file itself). The license covers the code; the legal drafts still need review before real use, as noted above.
