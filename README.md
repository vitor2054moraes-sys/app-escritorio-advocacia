# App de Advocacia

**Software para escritórios de advocacia no Brasil: portal do cliente, triagem por área do direito, coleta de
documentos por foto com OCR local e trilha de auditoria. Feito para o sigilo profissional e a LGPD.**

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.162-009688?logo=fastapi&logoColor=white)
![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-2.1%20%2B%20Alembic-D71F00)
![Cobertura](https://img.shields.io/badge/cobertura-%E2%89%A580%25%20no%20CI-2E7D32)

> **English summary.** Software for Brazilian law firms. Clients open a case through a portal, pick a service and
> describe the problem. The system classifies the area of law, detects urgency and pseudonymizes personal data. It then
> asks for the right documents, which the client can photograph with the phone camera. The documents are read by the
> OCR built into Windows, so no file leaves the machine. The system identifies each document type and matches the
> CPF/CNPJ against the client's record through an HMAC. The legal team reviews everything before the case moves on.
>
> Security and privacy come first. There is mandatory TOTP 2FA, and every route declares its policy and is denied by
> default. Personal fields and files are encrypted with Windows DPAPI. The audit log is HMAC-chained, and LGPD (Brazil's
> GDPR) data-subject rights are built in. Stack: Python 3.12, FastAPI, SQLAlchemy 2 Core and Alembic with frozen SQL
> migrations, SQLite (portable to PostgreSQL) and a dependency-free JavaScript front end that renders only through
> `textContent`.

---

| Portal do cliente: escolhe o assunto | A foto do RG é lida e identificada |
|---|---|
| ![Portal do cliente](docs/imagens/portal-servicos.png) | ![Documento identificado](docs/imagens/cliente-documento-identificado.png) |
| **Equipe: casos por urgência** | **Equipe: texto lido pelo OCR e conferência** |
| ![Casos](docs/imagens/equipe-casos.png) | ![Conferência](docs/imagens/equipe-conferencia.png) |

*Capturas da demonstração, com pessoas, casos e documentos fictícios.*

## Estado

| Módulo | Estado | O que entrega |
|---|---|---|
| 0. Base | pronto | Fluxo do caso, papéis e sigilo, contas, auditoria, API protegida |
| 1. Triagem | pronto | Relato do cliente, área do direito, urgência, pseudonimização |
| 2. Coleta | pronto | Serviços por área, foto do documento, OCR, identificação, conferência da equipe |
| 3 a 7 | planejado | Análise com IA e fontes verificadas, revisão do advogado, prazos e cálculos, execução, monitoramento |

O plano completo, com a arquitetura alvo e as decisões, está em [docs/plano.md](docs/plano.md). O que foi feito em cada
módulo está em [docs/modulos/](docs/modulos/).

**Desenho da IA (módulo 3, em rascunho):**
- A IA trabalha para o advogado, nunca fala com o cliente, e lê só texto pseudonimizado.
- Toda afirmação jurídica leva fonte e artigo, conferidos por ferramenta (MCP de legislação e DataJud), nunca de
  memória. Fonte não conferida deixa o caso "Pendente".
- A resposta segue um JSON validado em código, e nada chega ao cliente sem a aprovação do advogado.
- São 18 regras em [docs/regras_do_agente.md](docs/regras_do_agente.md) e um agente por área em
  [.claude/agents/](.claude/agents/).

## Destaques técnicos

### Domínio
- **Máquina de estados do caso:** nenhuma mudança pula etapa, e o banco também recusa (tabela `transicoes_status`).
  Cada etapa tem a sua condição: documentos para a análise, fontes verificadas para aprovar e revisão aprovada para
  enviar.
- **Triagem:** a área do direito sai de palavras-chave por área ([docs/areas.json](docs/areas.json)), com a confiança.
  A urgência é detectada (prisão, liminar, violência doméstica, prazo perto); na dúvida, o caso é marcado como urgente.
- **Pseudonimização:** CPF, CNPJ, e-mail, telefone, processo, placa, CEP e os nomes citados viram marcadores antes de
  qualquer análise. O mapa de volta fica cifrado.
- **Identificação de documentos:** 35 tipos (RG, CNH, comprovante de residência, holerite, contrato…), por sinais com
  peso. O CPF/CNPJ lido é conferido com o cadastro por comparação de HMAC, sem nunca guardar o número em claro.

### OCR sem nuvem e sem instalar nada
- A leitura usa `Windows.Media.Ocr` e `Windows.Data.Pdf`, chamados por um script PowerShell 5.1. A imagem passa em
  base64 pela entrada padrão, sem cópia em claro no disco.
- O caminho do PowerShell é resolvido pela API do sistema (`GetSystemDirectoryW`), e não pelo `PATH`. Os parâmetros
  passam por validação.

### Segurança e privacidade
- **Política declarada em cada rota** (`exige(...)`), negada por padrão. O app nem sobe se alguma rota ficar sem
  política.
- **Segundo fator obrigatório para todos:** TOTP com QR code e 10 códigos de recuperação, com aviso por e-mail em cada
  mudança.
- **Senhas:** scrypt, 12 a 128 caracteres; recusa as 5000 senhas mais vazadas e senhas com o nome ou o e-mail.
- **Sessões e pedidos:**
  - cookie `HttpOnly`, mais uma chave de pedido por sessão num cabeçalho (o cookie sozinho não basta);
  - recusa pedidos vindos de outro site;
  - CSP estrita, `TrustedHost` e `Permissions-Policy` liberando a câmera só para o próprio site.
- **Cofre:** nome, documento, e-mail, telefone, relato e arquivos são cifrados com o DPAPI do Windows. Os arquivos ficam
  com nome opaco, fora de pastas sincronizadas.
- **Auditoria:** append-only e encadeada por HMAC, então alteração ou apagamento aparece. Ela não aceita CPF, CNPJ nem
  e-mail.
- **LGPD:**
  - ver e exportar os próprios dados;
  - consentimento por finalidade, com o de IA separado e opcional;
  - pedidos com prazo de 15 dias;
  - na exclusão, a conta é anonimizada.

  Detalhes em [docs/lgpd.md](docs/lgpd.md).
- **Cópia de segurança:** automática ao subir o site e a cada 24 h, mantendo as 14 mais novas.
- **Verificação:** gitleaks, Semgrep e Trivy; a lista de ataques comuns conferidos está em
  [docs/verificacao_ataques_comuns.md](docs/verificacao_ataques_comuns.md).

### Engenharia
- **Camadas:**

  | Camada | Papel |
  |---|---|
  | `api/` | HTTP fino |
  | `casos_de_uso/` | casos de uso |
  | `dominio/` | regras puras |
  | `infra/` | banco, cofre, OCR, auditoria, e-mail, cópias |

- **Banco:** SQLAlchemy 2 Core com o esquema refletido; migrações Alembic com SQL congelado. O
  [db/schema.sql](db/schema.sql) é portável para PostgreSQL.
- **Testes:** pytest com cobertura mínima de 80% no CI local (`tools/ci.py`). Entre eles, testes de ataques comuns, de
  isolamento entre clientes e o OCR real em PNG e PDF.
- **Frontend:** JavaScript sem framework e sem dependências, que só escreve na tela por `textContent` (sem `innerHTML`).

## Como rodar

Requisitos: **Windows 10/11**, porque o DPAPI e o OCR vêm do sistema, e Python 3.12.

```powershell
py -3.12 -m venv "$env:USERPROFILE\.venvs\app-advocacia"
$py = "$env:USERPROFILE\.venvs\app-advocacia\Scripts\python.exe"
& $py -m pip install -r requirements-dev.txt -c requirements-travado.txt

.\demo.ps1                    # demonstração com dados FICTÍCIOS em http://127.0.0.1:8791
.\demo.ps1 codigo             # o código do 2º fator da demonstração
& $py -m juridico app         # o site em http://127.0.0.1:8790 (primeiro acesso cria o administrador)
& $py tools\ci.py             # rascunhos coerentes + testes com cobertura mínima de 80%
```

Os outros comandos (cópia de segurança, auditoria, exemplos de demonstração, zerar o segundo fator) e o detalhe de
cada módulo estão em [docs/guia.md](docs/guia.md).

## Estrutura

```
juridico/
├── api/            FastAPI: app (proteções), politica (quem pode o quê), rotas
├── casos_de_uso/   contas, segundo fator, triagem, coleta, casos, privacidade, exemplos
├── dominio/        fluxo do caso, papéis, triagem, identificação de documentos (regras puras)
├── infra/          banco, cofre (DPAPI), auditoria (HMAC), OCR do Windows, TOTP, senhas, cópias de segurança
└── recursos/       script de OCR (PowerShell) e ícone
web_simples/        portal do cliente e painel da equipe (JavaScript puro)
migracoes/          Alembic com SQL congelado (0001 a 0008)
casos_ficticios/    casos de exemplo por área, sem dado real
docs/               plano, módulos, áreas, serviços, fontes, LGPD
tests/              pytest (inclui ataques comuns e OCR real)
```

## Sobre o projeto

Projeto pessoal, construído em sessões curtas com apoio de IA (Claude Code) como par de programação. O plano, as
decisões e o que cada módulo entregou estão em [docs/](docs/). Os arquivos de áreas, serviços, fontes e o termo de
privacidade são **rascunhos**: precisam de revisão jurídica antes de qualquer uso real.

Todos os casos e pessoas de exemplo são fictícios.
