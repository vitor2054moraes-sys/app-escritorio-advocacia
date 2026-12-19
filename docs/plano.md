# Plano: software para escritórios de advocacia (aguarda aprovação)

27/11/2026. Etapa "ANTES DE CODIFICAR" do prompt do usuário. **Nada foi codificado.** Ficam para a aprovação: este plano
e as decisões da seção 7.

**Sessão 02 (27/11/2026):**
- Pedido do usuário: "crie rascunhos melhorados" e "de instalações de sistema use o que já temos".
- Os arquivos do prompt existem agora como RASCUNHOS: as regras do agente em `docs/regras_do_agente.md`, `docs/areas.json`,
  `docs/fontes.json`, `docs/modelo_resposta.json` (com `docs/exemplo_resposta.json`), `db/schema.sql` e `.mcp.json`.
- `py -3.12 tools/validar_rascunhos.py` confere que eles combinam entre si.
- A arquitetura abaixo já está ajustada ao que há neste computador.

## 1. O que foi feito antes do plano

### Repositórios

Baixados só para leitura em `repos/` (clone raso; nada instalado nem executado; fora do git deste projeto):

| Pasta | Repositório | Licença | Para quê |
|---|---|---|---|
| `juridico/advocacia-aberta` | emidio-trancoso/advocacia-aberta | MIT | Base curada (273 conjuntos de legislação, 22.180 dispositivos, súmulas, teses e temas STJ/STF). Protocolos de pesquisa e revisão. Motor de busca local (vade-mecum). |
| `juridico/leis-mcp` | mazulo/leis-mcp | MIT | MCP **"leis"**: busca e cita a legislação com link oficial, vigência e redação. |
| `juridico/juridico-br-mcp` | pitersonfelizardo/juridico-br-mcp | MIT | MCP com lei em vigor (Planalto e Goiás), prazos, feriados e DataJud. Só um arquivo; **1 estrela**. |
| `juridico/mcp-juridico-brasil` | DeHor-Labs/mcp-juridico-brasil | MIT | MCP com DataJud (92 tribunais), prazos do CPC e monitoramento. **143 estrelas**. Candidato a MCP **"juridico"**. |
| `juridico/oab-bench` | maritaca-ai/oab-bench | Apache-2.0 | Questões da OAB: base dos testes de avaliação da IA. |
| `juridico/lener-br` | peluz/lener-br | MIT | Reconhecimento de entidades em textos jurídicos: serve para **pseudonimizar** antes da IA. |
| `juridico/legalize-br` | danalec/legalize-br | BSD-3 | Leis federais 1988–2026 (**8 GB**). Baixado só o README. |
| `contabil/BrasilAPI` | BrasilAPI/BrasilAPI | MIT | Feriados, CNPJ e CEP (usamos a API pública, não o código). |
| `contabil/python-bcb` | wilsonfreitas/python-bcb | MIT | IPCA, INPC e Selic do Banco Central. |
| `contabil/validate-docbr` | alvarofpp/validate-docbr | MIT | Validação de CPF e CNPJ **local** (nada sai da máquina). |
| `contabil/PyNFe` | TadaSoftware/PyNFe | **LGPL-3.0** | NF-e e NFS-e, **só padrão ABRASF Ginfes e Betha**. |

O "leis" do prompt é o `ctresb/leis`: o acervo de 1,2 milhão de normas que o `leis-mcp` baixa como índice (~100 MB).
Não foi clonado.

### Graphify

`graph/` tem um grafo por repositório e `merged-graph.json` com os 10 juntos: 10.062 nós e 20.051 ligações. O do
`advocacia-aberta` sozinho tem 2.427 nós e 210 comunidades. Rodou offline, só com o código, sem modelo de IA.

### Comandos de entrada dos MCP (conferidos nos READMEs)

- **leis**: `uvx leis-mcp index` (uma vez, ~100 MB) e depois `uvx leis-mcp serve` (stdio).
  - Configuração: `{"command": "uvx", "args": ["leis-mcp", "serve"]}`.
  - Python 3.12 ou mais novo.
  - Consulta online só com a URN da norma. Desliga com `LEIS_MCP_OFFLINE=1`.
- **juridico**, opção A: `uvx mcp-juridico-brasil` (stdio), com `DATAJUD_API_KEY` opcional (sem ela, usa a chave pública do
  CNJ).
- **juridico**, opção B: `uv run --script <caminho>/juridico-br-mcp/server.py`.
- O `uv` 0.13.1 já está instalado neste computador.

## 2. Arquitetura

Só com o que já está instalado (sessão 02):

| No prompt | Aqui | Por quê |
|---|---|---|
| Next.js | **Vite 5.4 + React 18 + TypeScript** | O Next.js atual pede Node 18.18 ou mais novo, e aqui é 18.13. As versões são as já conferidas no outro projeto. |
| PostgreSQL | **SQLite** (vem com o Python), pelo SQLAlchemy 2 + Alembic | `db/schema.sql` é portável: no servidor, o mesmo esquema vai para o PostgreSQL. |
| S3 | **Pasta local cifrada**, fora do OneDrive (`%LOCALAPPDATA%\AppAdvocacia\arquivos`), atrás de uma interface `Armazenamento` | O adaptador S3 entra depois sem mexer no resto. |
| Fila | **Tabela `fila`** no banco + uma linha de execução no servidor | Sem Redis nem outro servidor. |
| Tesseract | **OCR do Windows** (`Windows.Media.Ocr`, com pt-BR instalado) e `Windows.Data.Pdf` para virar páginas em imagem | Os dois vêm com o Windows 11. Testado em 27/11/2026: OCR disponível em en-US e pt-BR. |
| Docker | Não precisa | |

```
Portal do cliente  (Vite/React) ─┐                     ┌─ Fila (tabela no banco: análise, OCR, monitoramento, NFS-e)
Painel do advogado (Vite/React) ─┼─ API FastAPI ─ SQLite → PostgreSQL depois (SQLAlchemy + Alembic; db/schema.sql)
                                 │       │             └─ Arquivos cifrados na pasta local (interface pronta para S3)
                              │       └─ Orquestrador de IA (Claude API + tool use)
                              │              ├─ MCP "leis" (stdio)     ├─ MCP "juridico" (stdio, DataJud)
                              │              ├─ grafo / base advocacia-aberta (busca local)
                              │              └─ ferramentas próprias: prazos (CPC/CPP + feriados), correção (python-bcb)
                              └─ Auditoria (toda ação da IA e do advogado, assinada)
```

- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2 + Alembic e SQLite (portável para PostgreSQL). Camadas: `rotas` (HTTP fino) → `casos de uso`
  → `domínio` (máquina de estados, regras) → `adaptadores` (banco, S3, MCP, Claude, BrasilAPI).
- **Máquina de estados:** as transições do `db/schema.sql` ficam numa tabela única no código. Nenhuma pula etapa, e um
  teste percorre todas.
- **IA (Claude API, Python):**
  - **Modelo:** `claude-opus-5-5`, com pensamento adaptativo e esforço explícito (`low` na triagem, `high` na análise).
    Usar um modelo mais barato em alguma etapa é decisão sua.
  - **Tool Runner** do SDK (`client.beta.messages.tool_runner`). Os MCP locais entram por `anthropic[mcp]` +
    `mcp.client.stdio` (`async_mcp_tool`).
  - **Ferramentas próprias:** prazos, correção monetária e busca no grafo, com `@beta_tool`.
  - **Resposta final em JSON** validado pelo schema de `docs/modelo_resposta.json` (`output_config.format`), mais um
    **verificador em código**: afirmação sem `fonte_id` + artigo, ou com fonte que o MCP "leis" não confirmou, deixa o
    caso "Pendente".
  - **Cache de prompt** no que não muda (instruções, ferramentas, catálogo de áreas). O caso vem depois do ponto de cache.
  - **Recusa:** o código trata `stop_reason: "refusal"`. A troca automática de modelo do servidor entra ligada, e você
    pode desligar.
  - **Por que não "Managed Agents"** (o laço rodando na Anthropic): ele guarda o histórico das sessões até ser apagado.
    Com sigilo profissional, o laço fica no nosso servidor e o fluxo é decidido pelo código (as etapas são fixas pelas
    regras de negócio).
- **Dados pessoais e sigilo:**
  - CPF e CNPJ são validados localmente (`validate-docbr`).
  - Antes de qualquer texto ir para a IA, nomes, CPF, endereços e números de processo são **pseudonimizados** (troca
    por marcadores; o mapa fica só no banco). O `lener-br` ajuda a achar as entidades.
  - Nada vai para busca na web.
  - A consulta ao DataJud vai só com o número do processo, e só quando o advogado autorizar no caso.
- **Frontend:** Vite + React + TypeScript, numa aplicação só com duas áreas (portal do cliente e painel do advogado),
  acesso por papel, sessão com cookie `HttpOnly` e proteção contra CSRF.

## 3. Módulos, na ordem do prompt

Cada módulo segue o mesmo ciclo: plano curto → testes (pytest e Playwright) → código → revisão (agentes de código e
segurança do ECC) → demonstração. Ao fim de cada um: README atualizado e bilhete.

1. **Triagem:**
   - formulário, com consentimento LGPD e finalidade;
   - CPF e CNPJ validados localmente;
   - área do direito classificada por palavras-chave do `areas.json` e depois pela IA, com a confiança;
   - urgência detectada: prisão, liminar, audiência, prazo menor que 5 dias.
2. **Coleta** (feita na sessão 07, com a foto do documento pela câmera; ver `docs/modulos/02-coleta.md`):
   - checklist dinâmico por área;
   - upload cifrado;
   - OCR de PDF escaneado pelo OCR do Windows;
   - status de cada documento.
   - Sem os documentos obrigatórios, o caso não avança (regra no domínio, com teste).
3. **Análise da IA** (versão mínima na sessão 10; ver `docs/modulos/03-analise.md`): grafo e base local, artigo conferido no MCP "leis", DataJud e o JSON no formato do
   `modelo_resposta.json`. Fonte não verificada deixa o caso "Pendente".
4. **Revisão** (feita na sessão 11; ver `docs/modulos/04-revisao.md`):
   - fila por advogado da área;
   - edição do JSON;
   - aprovar, corrigir ou recusar;
   - cada fonte marcada como verificada ou pendente.
   - Nada é enviado ao cliente sem aprovação (regra no domínio, com teste).
5. **Prazos e cálculos** (feito na sessão 13; ver `docs/modulos/05-prazos-calculos.md`):
   - dias úteis no CPC, nos Juizados e na CLT, e dias corridos no CPP;
   - feriados da BrasilAPI, com cache;
   - correção por IPCA, INPC e Selic (`python-bcb`).
   - Cada cálculo mostra a memória de cálculo.
6. **Execução:**
   - tarefas para advogado, contador e cartório;
   - NFS-e dos honorários (depende do município; ver a seção 7).
7. **Monitoramento:**
   - renovação de certidões (feito na sessão 19; ver `docs/modulos/07-certidoes-e-leis.md`);
   - mudança de lei, pela vigência do MCP "leis" (feito na sessão 19, no mesmo documento);
   - processos do caso pelo DataJud (feito na sessão 15; ver `docs/modulos/07-processos.md`).

**Regras de negócio no domínio, todas com teste:**
- dívida ou processo achado no módulo patrimonial leva o caso para defesa processual;
- pedido de fraude, ocultação de bens ou de provas é recusado e fica registrado na auditoria.

## 4. Qualidade

- TDD com pytest e Playwright, cobertura mínima de 80%, medida no CI local.
- Avaliação da IA:
  - 10 casos por área: JSON válido, toda afirmação com fonte e fonte conferida;
  - base nas questões do `oab-bench` e em casos sintéticos sem dado real;
  - roda sob pedido, porque gasta créditos da API e só roda com o seu OK.
- Revisão de código e de segurança a cada módulo, e varredura de segredos e dependências.

## 5. Segurança e conformidade

- **LGPD:**
  - consentimento e finalidade registrados;
  - registro de acesso;
  - exclusão sob pedido (apaga ou anonimiza, e a auditoria guarda só o fato);
  - documentos cifrados.
- **Sigilo (EAOAB e Código de Ética):**
  - acesso por caso e por área, negado por padrão;
  - cada rota declara o papel exigido, e um teste confere todas.
- **Auditoria:** toda ação da IA e do advogado, assinada, sem dado pessoal em texto aberto.
- **Segredos:** só no `.env`, nunca no git (a guarda de privacidade roda em todo commit).

## 6. Ordem de entrega

0. Base:
   - estrutura de pastas;
   - FastAPI + SQLite (portável) + Alembic;
   - a máquina de estados do `schema.sql`;
   - contas e papéis;
   - auditoria;
   - CI de testes.
1. Os módulos 1 a 7, um por vez, cada um com demonstração antes do próximo.

## 7. Decisões

**Resolvidas na sessão 02 (27/11/2026):**
1. Os arquivos do prompt não existiam: viraram rascunhos melhorados, para o advogado revisar. Toda fonte nasce
   "pendente" até ser conferida.
2. Instalações de sistema: nenhuma (o que entrou no lugar está na seção 2).
3. MCP "juridico": `DeHor-Labs/mcp-juridico-brasil`, com testes, CI e 143 estrelas, versão fixa 0.1.0. O MCP "leis" fica
   em `leis-mcp@0.3.0`, publicada em 13/11/2026.

**Ainda com você:**
1. Revisar os rascunhos, principalmente:
   - as áreas e os documentos de cada uma;
   - a lista de fontes (nada conferido ainda);
   - os status e as transições;
   - as 18 regras do agente.
2. O ok para começar o módulo 0 (base) e o módulo 1 (Triagem).
3. A chave da Claude API no `.env`, só a partir do módulo 3. O uso gasta créditos.
4. O município do escritório, para a NFS-e (módulo 6).
5. Os agentes de revisão do ECC em `.claude/`, sem os hooks.
6. ~~A primeira execução dos MCP~~: OK dado em 08/12/2026 e feita na sessão 14 (ver abaixo).

**Resolvidas na sessão 14 (09/12/2026):**
1. **MCP "leis"** (`leis-mcp@0.3.0`; a 0.3.1 saiu em 06/12 e fica para depois das 2 semanas):
   - o índice (1.218.990 normas, ~100 MB) fica em `%USERPROFILE%\.cache\leis-mcp`, fora do OneDrive;
   - o catálogo foi conferido por `tools/conferir_fontes.py`;
   - a análise confere o trecho citado (`docs/modulos/03-analise.md`).
2. **MCP "juridico"** (`mcp-juridico-brasil@0.1.0`, publicada em 22/06/2026):
   - o servidor sobe pelo stdio e lista 9 ferramentas;
   - a API pública do DataJud aceita a chave pública do CNJ;
   - a API LIMITA pedidos: deu 429 depois de duas consultas pesadas (`match_all` num tribunal, que estourou o tempo).
     Só consulta por número de processo, nunca varredura de índice.
   - Nenhum número de processo foi enviado.
   - O uso no produto (processos do caso e monitoramento, módulo 7) espera as perguntas do bilhete da sessão 14.

**Resolvidas na sessão 15 (09/12/2026):**
1. **DataJud no produto** (respostas às 5 perguntas do bilhete da sessão 14: "1 todos; 2 sim; 3 só a equipe;
   4 automático; 5 guardar"):
   - a equipe que vê o caso cadastra o número, conferido aqui pelos dígitos do CNJ;
   - uma consulta ao cadastrar e uma por dia, pela fila;
   - o resultado fica cifrado no caso;
   - andamento novo vira alerta só para a equipe.
   Detalhes e os padrões escolhidos: `docs/modulos/07-processos.md`.
