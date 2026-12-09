# Módulo 3 — Análise da IA (versão mínima)

Sessão 10 (02/12/2026). Motivo: a avaliação do projeto para recrutadores ("a parte mais vendável, a IA, ainda não
existe; eu entregaria uma versão mínima do módulo 3 antes de divulgar"). Decisão do usuário: **fazer o fluxo completo,
sem custo agora**:
- a demonstração usa as respostas já geradas para os casos fictícios;
- a chamada real ao Claude só liga com a chave da API no `.env`.

## Objetivo
O advogado da área pede, na tela do caso, o **rascunho de análise** da IA. O código em volta garante as regras de
`docs/regras_do_agente.md`; a IA só escreve o rascunho.

## Entregas
| Peça | Onde | O que garante |
|---|---|---|
| Quem pode pedir | `casos_de_uso/analise.py` → `analisar` | Advogado da área ou administrador. Outra área: "caso não encontrado" (não revela que existe). |
| Pré-requisitos | idem | 1) A equipe conferiu o relato pseudonimizado ("Conferi o relato", migração 0006). 2) O cliente consentiu com a **análise por IA** (LGPD: finalidade separada e opcional). 3) O caso está com documentos completos (ou pendente, ou correção pedida, ou a análise anterior falhou). |
| O que vai para a IA | `Analise._entrada` | Só o relato **pseudonimizado**, a área, a urgência e a lista de documentos (tipo e situação). O texto lido pelo OCR NÃO vai: ele não passa pela pseudonimização (regra 12). |
| O pedido | `Analise.sistema` | A parte fixa por área (regras, método comum, agente da área, catálogo de fontes da área) vai com **cache de prompt**; o caso vem depois. |
| Quem escreve | `infra/ia.py` | **Claude** (SDK oficial, `claude-opus-5-5`, esforço alto, **saída estruturada** com o JSON Schema da resposta, em fluxo); **gravada** (demonstração, sem custo); **desligada** (explica o que falta). Recusa, corte por tamanho e JSON quebrado viram falha registrada. |
| Verificador de fontes | `dominio/verificacao.py` | Código, não IA: o que a IA escreveu em `verificacao` não vale. Sem fonte ou artigo, fonte fora do catálogo ou fonte do catálogo ainda não conferida → **pendente**, com o motivo (migração 0009). |
| Status | `Analise._gravar` | Formato válido e tudo verificado (ou pedido recusado pela IA, regra 15) → "Análise concluída" → "Em revisão". Senão → **"Pendente"**: o advogado assume a conferência na revisão. Nada vai ao cliente sem revisão aprovada (regra 2, do fluxo). |
| Falha | `Analise._falhou` | A análise é registrada ANTES da chamada; a falha fica gravada (versão, erro) e o caso continua "Em análise" para tentar de novo. |
| Fila (sessão 13) | `infra/fila.py` + `Analise._executar` | O pedido grava a análise e uma tarefa na tabela `fila` na MESMA transação e responde na hora; uma linha de execução do servidor roda a chamada. A carga da tarefa só tem números (id da análise, versão), nunca o relato. Erro passageiro da API (limite, sobrecarga, rede, 5xx) volta para a fila depois de 2 e 10 minutos, no máximo 3 tentativas; erro definitivo (recusa, JSON quebrado, sem chave) falha na hora. Tarefa que estava rodando quando o servidor caiu volta para a fila ao reiniciar. A tela acompanha por `GET /casos/{id}/analise/andamento` a cada 4 s (não registra acesso ao caso). |
| Auditoria | `analise.pedida`, `analise.gerada`, `analise.falhou` | Quem pediu, versão, modo, formato, quantas pendentes, tokens. Nunca o conteúdo. |
| Tela | `web_simples/app.js` → `blocoPedirAnalise` | Botão "Gerar análise da IA" na página do caso, com o que vai e o que não vai para a IA; o motivo de cada afirmação pendente. |
| Demonstração | `demo.py` | O caso de Consumidor fica pronto para o advogado pedir a análise (resposta gravada). |

## Conferência no MCP "leis" (sessão 14, 09/12/2026)
Com o OK do usuário, o MCP "leis" (`leis-mcp@0.3.0`, a mesma versão do `.mcp.json`) passou a rodar. Ele é usado em duas
partes:
- **Catálogo** (`tools/conferir_fontes.py`): 20 das 21 leis de `docs/fontes.json` foram conferidas. A conferência
  checa a norma pela URN e se cada dispositivo listado existe e não está revogado. A Lei 14.133/2021 ficou pendente,
  porque o acervo não traz os artigos dela num formato legível. Se o assunto escrito no catálogo é o que o artigo diz
  continua com o advogado (relatório em `.tmp/conferencia_fontes/`).
- **Análise** (`infra/leis.py` → `Analise._conferir`): cada afirmação de lei com `trecho_citado` é conferida no
  trabalhador da fila, fora da transação. O trecho precisa estar, palavra por palavra, no texto do artigo (regra 4).
  Diferença de espaço, maiúscula, aspas, negrito e "§ 3 o"/"1°" não conta, e as reticências separam pedaços, que
  precisam vir na ordem. O que passa vira "verificada" por `mcp_leis`, com o link do normas.leg.br e a data. O resto
  fica pendente com o motivo, por exemplo:
  - "o trecho citado não está no texto do artigo";
  - "o dispositivo está revogado segundo o próprio texto";
  - "o MCP 'leis' não respondeu: conferir na revisão".
- **Referência de artigo:**
  - várias partes de um artigo ("art. 219, caput e parágrafo único", "art. 13, I e II") viram a leitura do artigo
    inteiro;
  - o trecho que traz o cabeçalho do parágrafo sobe um nível (o inciso de um parágrafo sobe para o parágrafo; a alínea,
    para o inciso), nunca até o artigo inteiro;
  - mais de um artigo numa referência só ("arts. 1.711, caput, e 1.715, caput") não é lido e fica pendente.
- **O que sai do computador:** o texto da norma vem do acervo público (GitHub `ctresb/leis`), e a URN vai ao
  normas.leg.br e ao Senado. Nada do caso: a norma vem do catálogo, e o artigo passa por um formato fechado antes de virar
  argumento.
- **Ligar e desligar:**
  - liga sozinho se o `uvx` existir;
  - `JURIDICO_LEIS=desligado` desliga, e os testes rodam assim, com um executor falso;
  - sem o `uvx`, tudo de lei fica para o advogado, como antes.
- **Regra 6:** "verificada" quer dizer "o trecho está no texto da lei e a fonte não o dá como revogado", não "vigente".
  O advogado continua aprovando na revisão.

## Fora desta versão (próximos passos)
- A conferência automática de súmula e tema (base local) e de processo (DataJud), que hoje é do advogado na revisão.
- A IA consultar o MCP "leis" DURANTE a análise (Tool Runner com MCP): hoje ela cita, e o código confere depois.
- A avaliação com casos sintéticos (plano, seção 4): roda só com o OK do usuário, porque gasta créditos.

## Como testar
- `tests/test_analise.py` (15 testes, IA falsa, sem rede): o caminho normal, a recusa, o formato inválido, os
  pré-requisitos, as permissões, a falha com nova tentativa, a rota da tela, o verificador e o adaptador do Claude com um
  cliente falso (saída estruturada, cache, recusa, corte, JSON quebrado).
- `tests/test_leis.py` (sessão 14): o formato fechado do artigo, a leitura flexível, o julgamento da resposta (URN,
  revogação, texto), o trecho palavra por palavra, o adaptador com executor falso (comando, memória, erros), a
  ferramenta do catálogo e a análise com a conferência (verificada por `mcp_leis`, pendente com o motivo, MCP fora do ar,
  id repetido ou ausente).
- `tests/test_fila.py` (8 testes): o pedido responde na hora e não duplica; a carga sem dado pessoal; erro passageiro
  volta com espera; 3 falhas desistem; IA desligada depois do pedido; recuperação ao reiniciar; a linha de execução de
  verdade; a rota de andamento (sem registro de acesso, outra área → 404).
- Na demonstração: `.\demo.ps1`, entre como `consumidor@demo.invalid` e, no caso de Consumidor, clique em "Gerar análise
  da IA".
