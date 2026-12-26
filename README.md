# App de Advocacia

**Software para escritórios de advocacia no Brasil: portal do cliente, triagem por área do direito, coleta de
documentos por foto com OCR, rascunho de análise por IA com verificação de fontes e trilha de auditoria. Feito para o
sigilo profissional e a LGPD.**

[![CI](https://github.com/vitor2054moraes-sys/app-escritorio-advocacia/actions/workflows/ci.yml/badge.svg)](https://github.com/vitor2054moraes-sys/app-escritorio-advocacia/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.162-009688?logo=fastapi&logoColor=white)
![PostgreSQL e SQLite](https://img.shields.io/badge/banco-PostgreSQL%20%7C%20SQLite-336791?logo=postgresql&logoColor=white)
![Cobertura](https://img.shields.io/badge/cobertura-acima%20de%2090%25-2E7D32)

🇺🇸 [Read in English](README.en.md)

![Demonstração: o cliente conta o caso e manda a foto do RG, lida e identificada; o advogado pede a análise da IA, confere cada fonte, aprova e envia uma mensagem; o cliente lê a resposta no portal](docs/imagens/demonstracao.gif)

*Demonstração com dados fictícios (45 s), do começo ao fim:
1. o cliente conta o caso e a foto do RG é lida pelo OCR;
2. a IA rascunha a análise, com cada afirmação pendente até ser conferida;
3. o advogado confere as fontes, aprova e envia uma mensagem dele;
4. o cliente lê a resposta no portal.*

---

## Em uma frase
O cliente conta o caso pelo portal e fotografa os documentos. O sistema classifica a área do direito, detecta a
urgência, lê e identifica cada documento e entrega ao advogado um rascunho de análise. Nesse rascunho, **nenhuma
afirmação jurídica vale sem fonte conferida**. O advogado confere, edita e aprova, e o cliente recebe
**uma mensagem do advogado**, nunca a análise da IA.

## Estado

| Módulo | Estado | O que entrega |
|---|---|---|
| 0. Base | pronto | Fluxo do caso que não pula etapa, papéis e sigilo, contas, auditoria encadeada, API protegida |
| 1. Triagem | pronto | Relato do cliente, área do direito, urgência, pseudonimização |
| 2. Coleta | pronto | Serviços por área, foto do documento, OCR, identificação, conferência da equipe |
| 3. Análise da IA | **versão mínima** | Rascunho pelo Claude com saída estruturada, verificador de fontes em código, trecho citado conferido no MCP "leis", demonstração sem custo |
| 4. Revisão | pronto | O advogado confere cada fonte, edita guardando o original, aprova, pede correção à IA ou recusa, e envia ao cliente uma mensagem dele |
| 5. Prazos e cálculos | pronto | Prazo em dias úteis ou corridos (CPC, Juizados, CLT, CPP) com a suspensão de 20/12 a 20/01 e a memória dia a dia; correção e juros por série do Banco Central, com o regime de cada área |
| 6. Execução | planejado | Tarefas e NFS-e dos honorários |
| 7. Monitoramento | **pronto** | Processos do caso pelo DataJud (consulta diária, resultado cifrado, alerta de andamento novo). Certidões com a validade digitada e alerta 15 dias antes. Leis citadas nas análises lidas toda semana: artigo revogado ou redação nova vira alerta. Alertas só para a equipe, no app e por e-mail |
| 8. Intimações e agenda | **pronto** | O advogado liga a própria OAB e recebe as publicações do DJEN (CNJ). O texto sugere o prazo, ele confirma, e a calculadora põe na agenda de todos os casos. O vencido não some, cada prazo tem quem responde por ele e pode ter uma data interna, e quem ligar recebe o resumo da manhã por e-mail. A agenda vai para o Google Agenda ou o Outlook sem dado do cliente |
| 9. Painel, contato e cópia | **pronto** | O administrador vê o que atrasou, o que parou e quem está com cada prazo. A equipe fala com o cliente por uma mensagem pronta no WhatsApp, que a própria pessoa envia. Uma vez por mês, a cópia de segurança é restaurada à parte para provar que abre |

O plano completo está em [docs/plano.md](docs/plano.md), cada módulo em [docs/modulos/](docs/modulos/), e **cada
decisão técnica explicada** em [docs/decisoes_tecnicas.md](docs/decisoes_tecnicas.md).

## Destaques técnicos

### IA com rédea curta (módulo 3)
- **O que entra na IA:**
  - o advogado da área pede, e só com o relato conferido pela equipe e o consentimento do cliente para a análise por
    IA (LGPD: finalidade separada e opcional);
  - a IA recebe só o texto **pseudonimizado** (`[PESSOA_1]`, `[CPF_1]`…), a área, a urgência e a lista de documentos;
  - o texto lido das fotos não vai.
- **Como ela responde:**
  - **saída estruturada** (JSON Schema da resposta) pelo SDK oficial do Claude;
  - cache de prompt na parte fixa (as 18 regras, o agente da área, o catálogo de fontes).
- **Verificador de fontes em código:**
  - o que a IA escreve como "verificada" não vale;
  - sem fonte do catálogo, sem artigo ou sem conferência por ferramenta, a afirmação fica pendente, com o motivo;
  - o caso vai para "Pendente", e o advogado confere.
- **Conferência no MCP "leis"** (1,2 milhão de normas, versão fixa):
  - o trecho que a IA citou precisa estar, palavra por palavra, no texto do artigo, e a fonte não pode dá-lo como
    revogado; só assim a afirmação vira "verificada", com o link do normas.leg.br;
  - as leis do catálogo foram conferidas pela URN, 20 de 21 (`tools/conferir_fontes.py`);
  - nada do caso sai: a norma vem do catálogo, e o artigo passa por um formato fechado.
- **Conferido de verdade:** nas respostas gravadas dos 12 casos fictícios, a conferência achou:
  - um erro de digitação num trecho ("As despachar", em vez de "Ao despachar");
  - um texto antigo do CTN ("prescreve em cinco anos", hoje "em 5 (cinco) anos").
- **Falha, testes e demonstração:**
  - a análise é registrada antes da chamada, então uma falha fica gravada e dá para tentar de novo;
  - a chamada roda numa **fila em segundo plano** (uma tabela do banco, sem Redis): erro passageiro da API volta
    para a fila com espera, até 3 tentativas, e a tarefa interrompida por uma queda do servidor recomeça sozinha;
  - recusa, corte por tamanho e JSON quebrado são tratados;
  - os testes usam uma IA falsa;
  - a demonstração usa respostas gravadas, sem custo, e a chamada real liga com a chave da API.
- As 18 regras do agente estão em [docs/regras_do_agente.md](docs/regras_do_agente.md), e há um agente por área em
  [.claude/agents/](.claude/agents/).

### Prazos e cálculos com memória (módulo 5)
- **Prazo:** dias úteis no CPC, nos Juizados e na CLT, corridos no CPP (com a Súmula 310 do STF e a prorrogação do
  art. 798, § 3º), a partir da data que o advogado tem na mão (disponibilização no Diário, intimação pelo sistema com
  ciência ou o 10º dia, ou o ato). A suspensão de 20/12 a 20/01 entra sempre e não tem botão para desligar; só as
  exceções do CPP, art. 798-A, a afastam.
- **Correção e juros:** séries do Banco Central, com o regime de cada área (cível com a transição da Lei 14.905/2024,
  trabalhista da ADC 58, Fazenda pela EC 113, tributário pela Selic). Meses cheios e juros simples, como as tabelas
  dos tribunais.
- **Memória:** o prazo mostra cada dia, com o motivo de contar ou não, e a correção mostra cada mês, com o índice e a
  regra. O que a conta não cobre vira alerta (feriado estadual ou municipal, índice do contrato).
- **Conferido:** o IPCA e o INPC de 2024 batem com os acumulados oficiais (4,83% e 4,77%). As fontes guardam o que
  buscaram, e o pedido leva só o ano ou o código da série.

### Intimações do DJEN e agenda (módulo 8)
- **O que sai do computador:** só o número da OAB, o estado e o período, e só depois que o próprio advogado liga o acompanhamento.
- **Nenhum prazo nasce sozinho:** o texto sugere os dias, com o trecho; o advogado confirma o rito e a conta.
- **"Nada novo" não esconde falha:** leitura incompleta, com erro ou atrasada vira aviso na tela.
- **Prazo sem dono aparece:** sem escolha, responde o advogado do caso. Quem saiu do escritório ou mudou de área deixa de responder: o prazo
  volta para o advogado do caso ou aparece como "sem responsável".
- **Resumo da manhã:** de segunda a sexta, para quem ligar, com o número interno do caso, a área, as datas e quem responde. Nem cliente, nem processo.
- **Não cobre** o Domicílio Judicial Eletrônico nem o tribunal que publica fora do DJEN. O detalhe está em
  [docs/modulos/08-intimacoes-e-agenda.md](docs/modulos/08-intimacoes-e-agenda.md).

### Processos do caso no DataJud (módulo 7, parte 1)
- **Número conferido aqui:** os dígitos verificadores do CNJ (módulo 97) são calculados antes de qualquer consulta, e
  número errado não sai do computador. A consulta cobre a Justiça Estadual, a Federal, a do Trabalho, o STJ e o TST.
- **Automático e gentil com a API:** uma consulta ao cadastrar e depois uma por dia, pela fila em segundo plano. Uma
  de cada vez, com pausa entre duas. 429 e queda de rede tentam de novo com espera; chave recusada para na hora.
- **Guardado e cifrado:** o número e os últimos 100 andamentos ficam no caso pelo cofre. Processo com sigilo não
  guarda nada. Para a API vai só o número.
- **Alerta só para a equipe:** andamento novo vira um selo na lista de casos e um aviso no caso, sem o número nem o
  texto do andamento. "Marcar como visto" registra quem viu. O cliente não vê esta parte.

### Certidões e leis citadas (módulo 7, parte 2)
- **Certidão com a validade da própria certidão:** a equipe digita a data que vem impressa, e o sistema não calcula
  nada. 15 dias antes, o caso ganha um alerta e a equipe recebe um e-mail. Renovar registra a nova no lugar da velha.
  "De quem é" fica cifrado e não vai no alerta nem no e-mail.
- **Lei citada vigiada:** cada artigo citado na análise de um caso aberto é lido de novo toda semana no MCP "leis",
  com o índice atualizado uma vez por dia. Artigo que passa a aparecer revogado, vetado ou sumido vira alerta alto;
  redação nova vira alerta médio. A comparação ignora espaço, negrito e aspas. A primeira leitura é a referência.
- **Uma leitura por artigo, não por caso:** o mesmo artigo citado em dez casos é lido uma vez, e o alerta vai para os
  dez. Para o leis-mcp vai só a referência da norma e o artigo.

### Roda no Windows, no Linux e na nuvem
| Peça | No Windows (padrão) | Fora do Windows |
|---|---|---|
| Cofre | DPAPI do sistema | AES-256-GCM com chave mestra do gerenciador de segredos/KMS |
| OCR | `Windows.Media.Ocr` (sem instalar nada) | Tesseract + pdftoppm |
| Banco | SQLite local | PostgreSQL (`JURIDICO_BANCO_URL`) |

- **Interfaces trocáveis:** as três peças são escolhidas por variável de ambiente.
- **A mesma suíte em três ambientes:** a integração contínua roda Windows, Linux (AES-GCM e Tesseract de verdade) e
  PostgreSQL 17 (um schema por teste).
- **O que o PostgreSQL achou:** duas corridas reais que o SQLite escondia, já corrigidas:
  - 12 tentativas de login simultâneas passavam do limite de 5;
  - 4 primeiros acessos simultâneos criavam 4 administradores.

### Segurança e privacidade
- **Acesso:**
  - política declarada em cada rota, negada por padrão, e o app não sobe se faltar alguma;
  - advogado só vê a própria área.
- **Contas:**
  - segundo fator obrigatório (TOTP com QR code e códigos de recuperação);
  - senhas com scrypt nos parâmetros da OWASP, recusando as 5000 mais vazadas;
  - sessão com dois segredos: cookie `HttpOnly` mais uma chave de pedido no cabeçalho, porque o cookie de
    `127.0.0.1` vale para qualquer porta.
- **Proteções da API:** CSP estrita, `TrustedHost`, anti-CSRF e câmera liberada só para o próprio site.
- **Dados pessoais cifrados:** nome, documento, e-mail, telefone, relato e arquivos, com nome opaco e fora de pastas
  sincronizadas.
- **Auditoria:** append-only e encadeada por HMAC, com uma âncora fora do banco que pega até o apagamento do fim da
  cadeia. Ela não aceita CPF, CNPJ nem e-mail.
- **LGPD:** ver e exportar os próprios dados, consentimento por finalidade, pedidos com prazo e anonimização.
- **Verificação:**
  - gitleaks, Semgrep e Trivy;
  - os ataques comuns conferidos estão em [docs/verificacao_ataques_comuns.md](docs/verificacao_ataques_comuns.md).

### Engenharia
- **Camadas:**

  | Camada | Papel |
  |---|---|
  | `api/` | HTTP fino |
  | `casos_de_uso/` | casos de uso |
  | `dominio/` | regras puras |
  | `infra/` | banco, cofre, OCR, IA, auditoria |

- **Banco:** SQLAlchemy 2 Core com o esquema refletido e migrações Alembic com SQL congelado. Um teste confere que as
  migrações dão o mesmo banco que o [db/schema.sql](db/schema.sql).
- **Fluxo do caso:** é uma tabela de transições que o próprio banco impõe; nenhuma mudança pula etapa.
- **Tela:** JavaScript sem framework e sem dependências, só `textContent` (sem `innerHTML`). O site abre numa
  apresentação com motion, feita só com CSS e a Web Animations API, que respeita o movimento reduzido. Todo exemplo
  dela vem do próprio sistema ([decisão](docs/decisoes_tecnicas.md#por-que-a-apresentação-antes-da-entrada-é-html-estático-e-o-motion-vem-sem-biblioteca-20122026)).
- **Testes:** mais de 500, com cobertura mínima de 80% exigida na integração (hoje, acima de 90%). Entre eles, ataques comuns,
  isolamento entre clientes, OCR real e escritas concorrentes.

## Telas

| Portal do cliente: escolhe o assunto | A foto do RG é lida e identificada |
|---|---|
| ![Portal do cliente](docs/imagens/portal-servicos.png) | ![Documento identificado](docs/imagens/cliente-documento-identificado.png) |
| **Equipe: casos por urgência** | **Equipe: texto lido pelo OCR e conferência** |
| ![Casos](docs/imagens/equipe-casos.png) | ![Conferência](docs/imagens/equipe-conferencia.png) |

## Como rodar

**Windows** (o ambiente do escritório):

```powershell
py -3.12 -m venv "$env:USERPROFILE\.venvs\app-advocacia"
$py = "$env:USERPROFILE\.venvs\app-advocacia\Scripts\python.exe"
& $py -m pip install -r requirements-dev.txt -c requirements-travado.txt

.\demo.ps1                    # demonstração com dados FICTÍCIOS em http://127.0.0.1:8791
.\demo.ps1 codigo             # o código do 2º fator da demonstração
& $py -m juridico app         # o site em http://127.0.0.1:8790 (o primeiro acesso cria o administrador)
& $py tools\ci.py             # rascunhos coerentes + testes com cobertura mínima de 80%
```

**Linux, contêiner ou nuvem:**

```bash
sudo apt install tesseract-ocr tesseract-ocr-por poppler-utils
python3.12 -m pip install -r requirements-dev.txt -r requirements-linux.txt -c requirements-travado.txt
export JURIDICO_CHAVE_MESTRA="$(python -m juridico chave-mestra | tail -n 1)"   # na nuvem: do gerenciador de segredos
export JURIDICO_BANCO_URL="postgresql+psycopg://usuario@servidor/juridico"     # opcional: sem ela, SQLite local
export JURIDICO_PASTA_DADOS=/srv/juridico                                     # opcional: o volume dos dados
python -m juridico demo
```

- **Análise pelo Claude de verdade:**
  - instale `requirements-ia.txt`;
  - ponha `ANTHROPIC_API_KEY` no `.env` da pasta local;
  - cada análise gasta créditos da API.
- **Consulta ao DataJud:** ponha `DATAJUD_API_KEY` (a chave pública do CNJ, publicada na wiki do DataJud) no `.env` da
  pasta local. Sem ela, os processos ficam guardados e a consulta fica desligada. A chave nunca vai para o código: o
  CNJ a troca de tempos em tempos.
- **Piloto com um escritório:** o roteiro, a ficha de cada caso e as 18 regras para o advogado marcar estão em
  [docs/piloto.md](docs/piloto.md). `python -m juridico piloto` mostra as medidas (tempo por etapa, afirmações
  conferidas, revisões, tokens), só com números agregados.
- **E-mail do escritório:** sem ele, os avisos viram arquivos numa pasta deste computador, e o resumo da manhã não liga. Para configurar, ponha no `.env`
  da pasta local `SMTP_HOST`, `SMTP_PORTA` (587), `SMTP_USUARIO`, `SMTP_SENHA` e `SMTP_REMETENTE`, e abra o site de novo. O provedor precisa aceitar
  TLS (STARTTLS); sem isso, nada é enviado. No Gmail, a senha é uma "senha de app".
- **Atualização do banco:** quando uma versão nova muda o banco, o site copia tudo antes de mudar. Se a cópia falhar, ele não abre e o banco fica como estava.
- **Prova da cópia:** uma vez por mês, ou no botão "Provar agora" da tela de casos. O que ela confere está em
  [docs/modulos/09-painel-contato-e-copia.md](docs/modulos/09-painel-contato-e-copia.md).
- **Outros comandos** (cópia de segurança, auditoria, exemplos no site real, zerar o segundo fator, piloto): ver
  [docs/guia.md](docs/guia.md).

## Estrutura

```
juridico/
├── api/            FastAPI: app (proteções), politica (quem pode o quê), rotas
├── casos_de_uso/   contas, segundo fator, triagem, coleta, análise da IA, revisão, casos, privacidade, exemplos
├── dominio/        fluxo do caso, papéis, triagem, identificação de documentos, verificador de fontes (regras puras)
├── infra/          banco, cofre (DPAPI/AES-GCM), OCR (Windows/Tesseract), IA (Claude/gravada), auditoria, TOTP…
└── recursos/       script de OCR do Windows e ícone
web_simples/        portal do cliente e painel da equipe (JavaScript puro)
migracoes/          Alembic com SQL congelado (0001 a 0017)
casos_ficticios/    12 casos de exemplo, um por área, com a resposta do agente
docs/               plano, módulos, decisões técnicas, regras do agente, áreas, serviços, fontes, LGPD
.github/workflows/  integração contínua (Windows, Linux, PostgreSQL)
tests/              pytest (alguns só no PostgreSQL)
```

## Sobre o projeto

Projeto pessoal, construído em sessões curtas com apoio de IA (Claude Code) como par de programação. Os requisitos e as
decisões de negócio são do autor. O código passou por agentes de revisão de código e de segurança, e cada achado virou um
teste. As decisões técnicas estão explicadas em [docs/decisoes_tecnicas.md](docs/decisoes_tecnicas.md).

Os arquivos de áreas, serviços, fontes e o termo de privacidade são **rascunhos**: precisam de revisão jurídica antes de
qualquer uso real. Todas as pessoas, casos e documentos de exemplo são fictícios.

## Licença
[MIT](LICENSE). A lista das senhas mais vazadas (`juridico/dados/senhas_comuns.txt`) vem do SecLists, também MIT (o aviso
está no próprio arquivo). As fontes da apresentação, Literata e Hanken Grotesk, são OFL 1.1 (as licenças estão em
`web_simples/fontes/`). A licença cobre o código; os rascunhos jurídicos continuam precisando de revisão antes de uso
real, como dito acima.
