# Piloto com um escritório: roteiro, ficha e medidas

Para o advogado que vai testar o sistema e para o administrador que o instala. Rascunho de 21/12/2026 (sessão 25),
para combinar com o advogado antes de começar.

O piloto responde a três perguntas, nesta ordem:

1. **O sistema economiza tempo do advogado?** Compara o tempo da revisão no sistema com o tempo que o advogado leva
   hoje no mesmo tipo de caso.
2. **Evita erro?** Conta as afirmações da IA que a conferência pegou como divergentes, as correções pedidas e o que o
   advogado precisou mudar.
3. **Quanto custa a IA por caso?** O valor exato vem do painel de uso da Anthropic.

## 1. As três fases

| Fase | O que é | Custo | Pode começar? |
|---|---|---|---|
| 0. Ensaio | A demonstração, com as respostas gravadas dos casos fictícios | Nenhum, e nada sai do computador | Sim |
| 1. IA de verdade, casos fictícios | A análise pelo Claude, com casos inventados | Créditos da API | Só com o ok do administrador |
| 2. Um caso real | Um caso de um cliente do escritório, com o consentimento dele | Créditos da API | Só depois das decisões da seção 5 |

**Fase 0, o ensaio.** O administrador abre a demonstração (`python -m juridico demo`, porta 8791). O advogado usa a
tela com as contas de demonstração e passa pelas etapas do caso: triagem, documentos, análise gravada, conferência das
fontes, revisão e envio. Serve para aprender a tela e para marcar as 18 regras (seção 4). Medidas:
`python -m juridico piloto --demo`.

**Fase 1, a IA de verdade em casos fictícios.** Precisa de três coisas, todas com o ok do administrador:

- instalar o SDK da Anthropic, em versão fixa (`requirements-ia.txt`). É uma dependência nova;
- uma chave da API **só para o piloto**, no `.env` da pasta local (`ANTHROPIC_API_KEY`), nunca no git;
- um limite de gasto definido no painel da Anthropic antes da primeira análise.

O caminho exato ainda precisa ser montado e testado antes da rodada. Hoje a demonstração usa sempre as respostas
gravadas, e os casos fictícios do site real ("exemplos apagáveis") já chegam analisados. Falta um caso fictício pronto
para pedir a análise ao Claude.

**Fase 2, um caso real.** Só depois das decisões da seção 5 e da revisão das regras. O cliente precisa dar o
consentimento para a análise por IA, que é um aceite separado no cadastro.

## 2. O que se mede e de onde vem

O sistema já grava o necessário. O relatório traz só números agregados, sem nome, relato, documento ou mensagem.

| Medida | De onde vem | Como ver |
|---|---|---|
| Tempo de cada etapa: análise da IA, espera até a revisão, revisão, envio, total | O histórico de status do caso | `python -m juridico piloto` |
| Afirmações conferidas por ferramenta, pelo advogado, divergentes e pendentes | A conferência de cada afirmação | idem |
| Decisões da revisão (aprovar, corrigir, recusar) e se o advogado editou a resposta | As revisões | idem |
| Casos que voltaram para uma análise nova depois de uma correção | O histórico de status | idem |
| Tokens por análise | As análises | idem, mas fica **abaixo do real** (o banco não guarda os tokens do cache) |
| Custo exato da IA | O painel de uso da Anthropic, filtrado pela chave do piloto | No painel |
| Tempo do advogado fora do sistema e tempo de hoje no mesmo tipo de caso | A ficha do caso (seção 3) | A ficha |

Filtros do comando:

- `--exemplos so` mede só os exemplos apagáveis, e `--exemplos excluir` mede só os casos reais;
- `--desde AAAA-MM-DD` e `--area <código>` recortam por data e por área;
- `--saida piloto.md` grava o relatório em arquivo;
- `--preco-entrada` e `--preco-saida` (US$ por milhão de tokens) fazem a conta pelos tokens gravados. O sistema não
  supõe preço.

## 3. Ficha de cada caso (o advogado preenche)

Use o número interno do caso (por exemplo, 2026-000123 ou EXEMPLO-01). Não escreva nome, CPF ou detalhe do cliente.

| Campo | Resposta |
|---|---|
| Número interno do caso | |
| Área e serviço | |
| Quanto tempo este tipo de caso leva hoje, sem o sistema (minutos) | |
| Tempo gasto fora do sistema neste caso: pesquisa, conferência extra, reescrita (minutos) | |
| A análise ajudou? (sim / em parte / não) e por quê | |
| A conferência pegou algum erro da IA? Qual afirmação e qual fonte | |
| Passou algum erro que o sistema não pegou? Qual | |
| O que precisou mudar na resposta antes de aprovar | |

## 4. As 18 regras da IA, para o advogado marcar

O texto completo está em [`regras_do_agente.md`](regras_do_agente.md). Marque cada uma como **mantém**, **muda** ou
**tira** e escreva o porquê. As citações da regra sobre sigilo (EAOAB art. 7º, II e art. 34, VII; Código de Ética,
arts. 35 a 38) estão marcadas "a conferir" e precisam da sua leitura.

| Nº | Assunto | Mantém / muda / tira | Observação |
|---:|---|---|---|
| 1 | A IA trabalha para o advogado: rascunho, nunca fala com o cliente nem promete resultado | | |
| 2 | Nada vai ao cliente sem a aprovação do advogado | | |
| 3 | Toda afirmação jurídica com fonte e artigo; sem isso, fica pendente | | |
| 4 | Conferir com ferramenta, nunca de memória | | |
| 5 | Nunca inventar artigo, súmula, processo, julgado ou data | | |
| 6 | "Sem revogação registrada" não quer dizer "vigente" | | |
| 7 | Prazo só pela calculadora (CPC, Juizados, CLT, CPP; suspensão de 20/12 a 20/01) | | |
| 8 | Correção monetária só pela série oficial do Banco Central | | |
| 9 | Urgência: prisão, liminar, audiência marcada, violência doméstica, prazo em menos de 5 dias úteis | | |
| 10 | O status do caso só muda pelas transições permitidas | | |
| 11 | Proteção patrimonial: dívida ou processo encontrado leva o caso para defesa processual | | |
| 12 | A IA só lê texto pseudonimizado | | |
| 13 | Nada de dado pessoal em busca na web; DataJud só pelo número do processo | | |
| 14 | Acesso por caso e por área, negado por padrão; toda leitura e toda ação registradas | | |
| 15 | Recusar e registrar pedido de fraude, ocultação, simulação ou coação | | |
| 16 | Proteção patrimonial só lícita e transparente | | |
| 17 | Conflito de interesses conferido antes de qualquer análise de mérito | | |
| 18 | A resposta sempre no formato do modelo, com a incerteza dita | | |

Os outros rascunhos para a mesma revisão são as áreas (`areas.json`), os serviços (`servicos.json`), o catálogo de
fontes (`fontes.json`) e o termo de privacidade (`web_simples/termo.html`).

## 5. Antes da fase 2

Antes da fase 2, o escritório decide o que está em [`lgpd.md`](lgpd.md), seção 6:

- o prazo de guarda;
- o que acontece com o conteúdo dos casos na exclusão;
- o encarregado;
- o fornecedor de IA e o mecanismo da transferência internacional (art. 33);
- o texto final do termo.

## 6. Quando o piloto deu certo

O administrador e o advogado combinam os critérios **antes da fase 1**. Este roteiro não supõe números. Perguntas
para fixar os critérios:

- Quanto a revisão no sistema precisa ficar abaixo do tempo de hoje (coluna da ficha) para valer a pena?
- Quantos erros que passaram sem ser pegos são aceitáveis? A resposta esperada é zero, porque nada vai ao cliente sem
  a aprovação do advogado.
- Até quanto pode custar a IA por caso, pelo painel de uso?
