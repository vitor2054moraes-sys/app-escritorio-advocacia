# Módulo 7 (parte 1) — Processos do caso no DataJud

Sessão 15 (09/12/2026). As 5 perguntas saíram no bilhete da sessão 14, e o usuário respondeu no mesmo dia:
"1 todos; 2 sim; 3 só a equipe; 4 automático; 5 guardar". O resto do módulo 7 fica para depois: a renovação de
certidões e a mudança de lei pela vigência do MCP "leis".

## As respostas do usuário
| Pergunta | Resposta | Como ficou |
|---|---|---|
| Quem consulta? | "todos" | A equipe que vê o caso: administrador, advogado da área e assistente. Outra área recebe 404, e o caso nem aparece. |
| O advogado digita o número CNJ, conferido aqui pelos dígitos? | "sim" | O número é conferido pelo cálculo dos dígitos do CNJ (módulo 97, Resolução CNJ 65/2008) ANTES de qualquer consulta. Número errado não sai do computador. |
| Quem vê os andamentos? | "só a equipe" | O cliente não vê nada desta parte: nem a rota, nem a seção da tela, nem o alerta. |
| Consulta na hora ou automática? | "automático" | Uma consulta logo ao cadastrar e depois uma por dia, pela fila em segundo plano. "Consultar agora" fica disponível, com intervalo mínimo de 10 minutos. |
| Guardar o resultado? | "guardar" | O resultado fica no caso, CIFRADO (cofre), junto com o número. Em claro ficam só o tribunal, a situação e as datas da consulta. |

## O que eu escolhi (sem pergunta jurídica; dá para mudar)
- **Frequência:** uma consulta por dia por processo. A API do CNJ limita pedidos (deu 429 na sessão 14), e andamento não
  é tempo real.
- **Alerta:** andamento novo depois da primeira consulta vira um alerta NO APP: um selo na lista de casos e um aviso na
  página do caso. Sem e-mail. O texto do alerta não leva o número do processo nem o andamento. "Marcar como visto"
  registra quem viu.
- **Guardados:** os últimos 100 andamentos de cada processo.
- **Parar de acompanhar:** a consulta diária para e os dados ficam. "Remover" apaga o número e o resultado, para o caso
  de processo cadastrado por engano.
- **Caso encerrado:** a consulta automática para. Os dados ficam.
- **Tribunais:** a consulta automática cobre a Justiça Estadual (os 27 TJs), a Federal (TRF1 a TRF6), a do Trabalho
  (TRT1 a TRT24 e TST) e o STJ. Nesses o endereço da API foi conferido. Para os outros (STF, Eleitoral, Militar), o
  número é recusado com o aviso de acompanhar no site do tribunal.
- **Segredo de justiça:** se o DataJud marca o processo com sigilo, nada do conteúdo é guardado. A tela mostra só
  "sigiloso: consulte no sistema do tribunal".

## Privacidade e limites da API
- Para a API vão SÓ o número do processo e o tribunal: nada do cliente, nada do caso.
- A chave pública do CNJ fica no `.env` local (`DATAJUD_API_KEY`), nunca no código nem no git, porque ela muda de tempos
  em tempos. Sem a chave a parte fica desligada, e a tela explica.
- Os modos são escolhidos por `JURIDICO_DATAJUD`:
  - vazio: usa a API se houver chave;
  - `gravado`: dados fictícios, usado na demonstração;
  - `desligado`: usado nos testes.
- Pausa mínima de 2 s entre dois pedidos, prazo de 30 s, resposta de até 8 MB.
- 429, erro 5xx e falha de rede tentam de novo pela fila: 2 min e 10 min depois, no máximo 3 vezes. Chave recusada
  (401/403) não tenta de novo.
- A auditoria registra quem cadastrou, consultou, parou, removeu e viu, sem o número do processo.

## Entregas
| Peça | Onde |
|---|---|
| Número CNJ, tribunal e resumo | `dominio/processos.py` (puro) |
| API do DataJud | `infra/datajud.py` (real, gravado, desligado) |
| Consulta diária | `Fila.agenda` + `rodar_agenda` (`infra/fila.py`) |
| Caso de uso | `casos_de_uso/processos.py` |
| Rotas | `GET/POST /casos/{id}/processos`, `POST …/processos/{mid}/consultar`, `…/acompanhar`, `…/visto`, `DELETE …/processos/{mid}` |
| Tela | seção "Processos (DataJud)" na página do caso (só a equipe) e o selo de alertas na lista |
| Banco | migração 0012: `monitoramentos` e `alertas` da 0001 eram rascunho (sem uso) e foram refeitas |
