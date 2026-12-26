# App de Advocacia

**Software for Brazilian law firms. It covers a client portal, triage by area of law and document collection by photo
with OCR. It drafts an AI analysis with source verification and keeps an audit trail. It is built around attorney-client
confidentiality and the LGPD (Brazil's GDPR).**

[![CI](https://github.com/vitor2054moraes-sys/app-escritorio-advocacia/actions/workflows/ci.yml/badge.svg)](https://github.com/vitor2054moraes-sys/app-escritorio-advocacia/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.162-009688?logo=fastapi&logoColor=white)
![PostgreSQL and SQLite](https://img.shields.io/badge/database-PostgreSQL%20%7C%20SQLite-336791?logo=postgresql&logoColor=white)
![Coverage](https://img.shields.io/badge/coverage-above%2090%25-2E7D32)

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
| 3. AI analysis | **minimal version** | Draft by Claude with structured output, source verifier in code, quotes checked against the "leis" MCP server, zero-cost demo |
| 4. Review | done | The lawyer checks each source, edits while keeping the original, approves, asks the AI for a correction or declines, and sends the client their own message |
| 5. Deadlines and calculations | done | Deadlines in business or calendar days (civil, small claims, labor and criminal procedure) with the 20 Dec–20 Jan suspension and a day-by-day log; monetary correction and interest from Central Bank series, with each area's regime |
| 6. Execution | planned | Tasks and service invoices |
| 7. Monitoring | **part 1** | The case's lawsuits via DataJud: CNJ number checked by its check digits, automatic daily lookup, encrypted result stored in the case, team-only alert on new court activity. Certificates and law changes: planned |
| 8. Court notices and calendar | **done** | The lawyer turns on their own bar number and gets the notices published in DJEN (CNJ's national gazette). The text suggests the deadline, the lawyer confirms it, and it lands on one calendar for all cases, exportable to Google Calendar or Outlook with no client data |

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
- **Checked against the "leis" MCP server** (1.2 million Brazilian laws, pinned version):
  - the passage the model quoted must appear word for word in the article text, and the source must not mark it as
    repealed; only then the claim becomes "verified", with the official normas.leg.br link;
  - the laws in the catalog were checked by their URN, 20 of 21 (`tools/conferir_fontes.py`);
  - nothing from the case leaves the machine: the law comes from the catalog, and the article goes through a closed
    format.
- **Tested for real:** on the recorded answers of the 12 fictional cases, the check found:
  - a typo in a quote;
  - an outdated wording of the Tax Code ("cinco anos", now "5 (cinco) anos").
- **Failures, tests and demo:**
  - the analysis is recorded before the call, so failures are kept and can be retried;
  - the call runs in a **background queue** (a database table, no Redis): transient API errors go back to the
    queue with a delay, up to 3 attempts, and a task cut off by a server crash restarts on its own;
  - refusals, truncation and broken JSON are handled;
  - tests use a fake model;
  - the demo replays recorded answers at no cost, and real calls switch on with an API key.

### Deadlines and calculations with a full log (module 5)
- **Deadlines:** business days for civil procedure, small claims and labor courts, calendar days for criminal
  procedure (with STF precedent 310 and the art. 798 § 3 extension), counted from the date the lawyer actually has
  (official gazette availability, electronic notice with acknowledgement or the 10-day default, or a dated act). The
  20 Dec–20 Jan suspension always applies and cannot be switched off; only the criminal-procedure exceptions of
  art. 798-A lift it.
- **Correction and interest:** Central Bank series, with each area's regime (civil with the Law 14,905/2024
  transition, labor per ADC 58, government debts per EC 113, tax by Selic). Whole months and simple interest, like
  the courts' tables.
- **Log:** every day of a deadline shows whether it counts and why, and every month of a correction shows the index
  and the rule. What the calculation does not cover becomes a warning (state or city holidays, a contract index).
- **Checked:** 2024 IPCA and INPC match the official totals (4.83% and 4.77%). Public data is cached, and the request
  carries only the year or the series code.

### The case's lawsuits via DataJud (module 7, part 1)
- **Number checked locally:** the CNJ check digits (mod 97) are verified before any lookup, so a mistyped number never
  leaves the computer. Lookups cover state, federal and labor courts, plus the STJ and TST.
- **Automatic and gentle with the API:** one lookup when the number is added, then one a day, through the background
  queue. One request at a time, with a pause between them. A 429 or a network failure retries with a delay; a rejected
  key stops at once.
- **Stored encrypted:** the number and the last 100 court events are kept in the case through the vault. Sealed cases
  store nothing. Only the number is sent to the API.
- **Team-only alerts:** new court activity shows as a badge on the case list and a notice in the case, without the
  number or the event text. "Mark as seen" records who saw it. The client never sees this part.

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
- **Front end:** dependency-free JavaScript that renders only through `textContent`. The site opens on an animated
  presentation built with CSS and the Web Animations API only. It respects reduced motion, and every example in it
  comes from the system itself.
- **Tests:** more than 500, with a CI-enforced 80% minimum coverage (currently above 90%). They include common attacks, client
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
uses API credits. For DataJud lookups, set `DATAJUD_API_KEY` (CNJ's public key, published on the DataJud wiki) in the
same `.env`; without it the numbers are stored and lookups stay off. The key never goes in the code: CNJ rotates it.

## About

A personal project, built in short sessions with AI assistance (Claude Code) as a pair programmer. The requirements and
business decisions are the author's. Code and security review agents checked the code, and each finding became a test.

The area, service and source catalogs and the privacy notice are **drafts** that need legal review before any real
use. All people, cases and documents in the examples are fictitious.

## License
[MIT](LICENSE). The leaked-password list (`juridico/dados/senhas_comuns.txt`) comes from SecLists, also MIT (the notice
is in the file itself). The presentation fonts, Literata and Hanken Grotesk, are under the OFL 1.1 (the licenses are in
`web_simples/fontes/`). The license covers the code; the legal drafts still need review before real use, as noted above.
