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

## Por que tudo sai "pendente" hoje
As 36 fontes de `docs/fontes.json` ainda estão como "pendente": nenhuma foi conferida pelo MCP "leis" nem por um
advogado. É o comportamento certo (regras 3 a 5): sem conferência por ferramenta, nenhuma afirmação vira "verificada". O
próximo passo é ligar o MCP "leis" e o DataJud para conferir as fontes.

## Fora desta versão (próximos passos)
- A conferência automática das fontes (MCP "leis", base local, DataJud), que hoje é do advogado na revisão.
- A avaliação com casos sintéticos (plano, seção 4): roda só com o OK do usuário, porque gasta créditos.

## Como testar
- `tests/test_analise.py` (15 testes, IA falsa, sem rede): o caminho normal, a recusa, o formato inválido, os
  pré-requisitos, as permissões, a falha com nova tentativa, a rota da tela, o verificador e o adaptador do Claude com um
  cliente falso (saída estruturada, cache, recusa, corte, JSON quebrado).
- `tests/test_fila.py` (8 testes): o pedido responde na hora e não duplica; a carga sem dado pessoal; erro passageiro
  volta com espera; 3 falhas desistem; IA desligada depois do pedido; recuperação ao reiniciar; a linha de execução de
  verdade; a rota de andamento (sem registro de acesso, outra área → 404).
- Na demonstração: `.\demo.ps1`, entre como `consumidor@demo.invalid` e, no caso de Consumidor, clique em "Gerar análise
  da IA".
