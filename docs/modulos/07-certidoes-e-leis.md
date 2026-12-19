# Módulo 7 (parte 2) — Certidões do caso e mudança das leis citadas

Sessão 19 (18/12/2026). A parte 1 (processos no DataJud) está em [07-processos.md](07-processos.md).

## As respostas do usuário (18/12/2026)
| Pergunta | Resposta | Como ficou |
|---|---|---|
| Quais leis vigiar? | "Só as citadas nos casos" | Os artigos citados na análise MAIS RECENTE de cada caso aberto, com fonte de lei conferível no MCP "leis". O alerta vai para o caso que cita o artigo, com o código da afirmação. |
| Quem fica sabendo? | "A equipe, no app e por e-mail" | Selo na lista de casos, aviso na seção do caso e e-mail para a equipe do caso. O cliente não vê nada desta parte (nem rota, nem tela). |
| Como saber quando a certidão vence? | "A equipe digita a validade" | A data que vem impressa na certidão. O sistema não calcula validade. O alerta sai 15 dias antes. |

## O que eu escolhi (sem pergunta jurídica; dá para mudar)
- **Leitura semanal** de cada artigo citado. O leis-mcp guarda a vigência online por 7 dias, então ler mais vezes
  devolveria o mesmo resultado.
- **Índice atualizado uma vez por dia**, antes da leitura (`leis-mcp update`). O texto de um artigo vem do índice
  instalado, e é por ele que uma redação nova chega. Se a atualização falhar, a leitura segue com o índice que já está
  no computador.
- **A primeira leitura é a referência** e não gera alerta, porque a análise já conferiu o artigo naquele dia.
- **O que vira alerta:**
  - o artigo conferia e passou a ter problema (revogado, vetado, não existe): gravidade alta;
  - a redação mudou: gravidade média. A comparação ignora diferença de espaço, negrito e aspas (`infra/leis.impressao`).
  - Uma falha de rede no meio não apaga a memória da última leitura que deu certo.
  - "Sem revogação registrada" não quer dizer "vigente" (regra 6), e o alerta diz isso.
- **E-mail para a equipe do caso:** o advogado do caso e os advogados e assistentes da área. O administrador vê todos os
  casos no app e só recebe o e-mail se ninguém mais vir o caso. O e-mail leva o número interno do caso e o texto do
  alerta, nunca o nome do cliente nem "de quem é" a certidão. Sem conta de e-mail configurada, ele fica na caixa de
  saída local.
- **Certidão:**
  - campos: tipo (as 6 certidões do catálogo `docs/fontes.json`), resultado (negativa, positiva, positiva com efeito
    de negativa), emitida em, válida até e "de quem é" (opcional, cifrado);
  - emitida em não pode ser depois de hoje, e válida até não pode ser antes da emissão;
  - um alerta só por certidão. A certidão já vencida no cadastro ganha o alerta na hora, com gravidade alta;
  - **Renovar:** registra a nova no lugar da velha. A velha sai da vigilância e fica no histórico como "trocada";
  - **Não acompanhar mais:** fica no histórico, sem alerta;
  - **Remover:** apaga a certidão e os alertas dela (cadastro por engano).
- **Caso encerrado** não gera alerta novo, nem de certidão nem de lei.

## Limites conhecidos
- A vigilância lê as afirmações gravadas da análise, como a IA escreveu e o verificador conferiu. Uma citação que o
  advogado acrescentou só no JSON editado da revisão não entra.
- Artigo num formato que a conferência automática não lê (ex.: mais de um artigo numa referência só) fica "conferir à
  mão", sem alerta.
- Súmula, certidão e base pública não são lidas pelo MCP "leis": só lei do catálogo com `como: mcp_leis`.

## Privacidade
- Para o leis-mcp vai só a referência da norma e o número do artigo, que vêm do catálogo e da análise. Nada do caso vai.
- Na certidão, em claro ficam só o tipo, o resultado e as datas, para a agenda escolher o que vence sem abrir o cofre.
  "De quem é" fica cifrado e não aparece no alerta, no e-mail nem na auditoria.
- A auditoria registra quem registrou, trocou, desativou, removeu e viu, e cada leitura semanal, sem conteúdo pessoal.
- Na exclusão LGPD, as certidões ficam com o caso, como os processos do DataJud. O que acontece com o conteúdo do caso
  numa exclusão atendida ainda é decisão do escritório (`docs/lgpd.md`).

## Entregas
| Peça | Onde |
|---|---|
| Certidões e leis vigiadas | `casos_de_uso/monitoramento.py` (`Certidoes`, `LeisVigiadas`) |
| Atualizar o índice e comparar a redação | `infra/leis.py` → `atualizar_indice`, `impressao` |
| Agenda | `Fila.agenda`: `Certidoes.alertar_vencendo` e `LeisVigiadas.agendar_vencidos` (fila `verificar_fontes`) |
| Rotas | `GET/POST /casos/{id}/certidoes`, `POST …/certidoes/{xid}/desativar`, `DELETE …/certidoes/{xid}`, `GET /casos/{id}/leis`, `POST /casos/{id}/alertas/{aid}/visto` |
| Tela | seções "Certidões" e "Leis citadas" na página do caso (só a equipe) e o selo de alertas na lista |
| Banco | migração 0015: `certidoes` (a da 0001 era rascunho, sem uso, e foi refeita), `leis_vigiadas`, e `alertas` com `certidao_id` e `lei_id` |
| Demonstração | duas certidões fictícias no caso de consumidor, uma perto de vencer, já com o alerta |
| Testes | `tests/test_monitoramento.py` (20 testes; o leitor de leis é falso, nada vai à rede) |
