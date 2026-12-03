# Módulo 4 — Revisão pelo advogado

Sessão 11 (03/12/2026). O passo que fecha o ciclo: a IA rascunha → **o advogado confere, edita e aprova** → o cliente
recebe a mensagem do advogado.

Decisões do usuário, perguntadas antes de construir (regra do projeto: regra de negócio se pergunta):
- **Ao cliente vai uma mensagem do advogado.**
  - O sistema monta um rascunho em linguagem simples a partir da análise: a recomendação, os documentos que faltam e as
    perguntas.
  - O advogado edita e envia.
  - Riscos, fundamentos e afirmações internas não vão.
- **Só o advogado da área confere uma fonte.** A conferência fica assinada: quem, quando e o link oficial.
- **O advogado edita o texto da análise, guardando o original da IA.** A auditoria registra quais campos mudaram, sem
  o conteúdo.

## Entregas
| Peça | Onde | O que garante |
|---|---|---|
| Conferir a fonte | `casos_de_uso/revisao.py` → `conferir_fonte`, `POST /api/casos/{id}/afirmacoes/{código}/conferencia` | ✓ Conferi: precisa de fonte e artigo e de um link oficial `https` (vazio = o link do catálogo). ✗ Diverge: fica divergente, com o motivo. Grava quem conferiu (migração 0010) e recalcula as pendentes. |
| Aprovar | `aprovar`, `POST …/revisao/aprovar` | Só em revisão e só com TODAS as afirmações conferidas e o formato válido (a regra do domínio, conferida pelo fluxo). A edição (resumo e "o que fazer") passa pelo validador do formato. O JSON editado vai CIFRADO para a revisão, e o original da IA fica intacto. |
| Pedir correção | `pedir_correcao`, `POST …/revisao/corrigir` | Volta para a IA com as notas do advogado. As notas vão cifradas para o banco e, para a IA, pseudonimizadas: os nomes do caso viram os mesmos marcadores, e CPF, e-mail e telefone viram `[DADO_REMOVIDO]`. O histórico guarda só um motivo genérico. |
| Recusar | `recusar`, `POST …/revisao/recusar` | Motivo obrigatório, cifrado na revisão. |
| Mensagem ao cliente | `rascunho_mensagem` e `enviar`, `GET …/mensagem-rascunho`, `POST …/enviar` | O rascunho troca os marcadores pelos nomes reais (o cliente lê os próprios dados) e traz a assinatura do advogado com a OAB. Enviar exige revisão aprovada (regra 2). A mensagem vai cifrada, com o SHA-256. O e-mail só AVISA que há resposta no portal; o conteúdo jurídico não vai por e-mail. |
| O cliente lê | `Triagem.meu_caso` (`resposta`), tela "Meu caso" | "Resposta do escritório", com quem enviou e quando. |
| Rota genérica | `Casos.PELA_REVISAO` | A rota de status não faz aprovar, pedir correção, recusar nem enviar: esses passos registram a revisão. Antes, aprovar por ela deixava o caso sem revisão, e ele nunca podia ser enviado. |
| Tela da equipe | `web_simples/app.js` → `blocoRevisao`, `conferirFonte` | Botões ✓ Conferi / ✗ Diverge em cada afirmação; edição do resumo e do "o que fazer"; aprovar (só com tudo conferido), pedir correção, recusar; depois, o rascunho da mensagem e "Enviar ao cliente". |

## Como testar
- `tests/test_revisao.py` (6 testes, IA falsa):
  - a conferência só pelo advogado da área, assinada;
  - aprovar só com tudo conferido, com a edição guardando o original;
  - a correção que volta para a IA pseudonimizada;
  - recusar com motivo;
  - o rascunho com os nomes e sem o interno;
  - enviar só aprovado, com o cliente lendo no portal e o e-mail sem o conteúdo.
- `tests/test_contas_e_api.py`: o fluxo pela API, incluindo a rota genérica recusando os passos da revisão.
- Na demonstração: entre como `consumidor@demo.invalid`, peça a análise do caso de Consumidor, assuma a revisão
  ("→ Em revisão"), confira as fontes, aprove e envie.

## Fora deste módulo
- A conferência automática das fontes por ferramenta (MCP "leis", DataJud), que hoje é toda do advogado.
- Editar as afirmações e o passo a passo na tela (hoje: o resumo e o "o que fazer"; o resto, por correção da IA).
