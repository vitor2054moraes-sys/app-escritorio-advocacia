# Módulo 8 — Intimações do DJEN e agenda de prazos

Sessão 27 (25/12/2026). Era a prioridade 1 da pesquisa de concorrentes (`docs/pesquisa_concorrentes_2026-12.md`, itens 1 e 2): os sistemas pagos
cobram por OAB acompanhada e por calculadora de prazo.

## O caminho
1. O advogado abre **Intimações** e liga a própria OAB. Antes disso, nada sai do computador.
2. O sistema lê o Diário de Justiça Eletrônico Nacional (DJEN) quatro vezes por dia, pela API pública do CNJ.
3. Cada publicação chega como **nova**. Se o processo já está cadastrado num caso, ela já vem ligada a ele.
4. O advogado lê e decide: **tem prazo** (rito e dias vêm sugeridos, com o trecho do texto) ou **não tem prazo**.
5. A conta é a da calculadora do módulo 5, com a mesma memória, a partir do dia da disponibilização.
6. O prazo aparece na **Agenda**, que junta todos os casos da pessoa, do vencido ao mais distante.

## O que garante
| Cuidado | Como |
|---|---|
| Nenhum prazo nasce sozinho | O texto sugere e a pessoa confirma. Sem decisão, a publicação continua nas novas. |
| "Nada novo" não esconde falha | Leitura incompleta, com erro ou atrasada mais de 30 horas vira aviso na tela. O cursor só anda até o dia lido sem buraco. |
| Nada se perde por atraso do tribunal | Cada leitura volta 3 dias. |
| O mínimo sai do computador | Só o número da OAB, o estado e o período. O pedido da tela não aceita número: vale a OAB da conta. |
| O mínimo fica guardado | Processo, órgão, classe, texto e link, cifrados. A lista das partes não entra. |
| Texto de fora é dado | Vira texto puro, sem HTML. O link só vale se for https de um endereço `.jus.br`. |
| Quem vê | Quem recebeu e o administrador; ligada a um caso, também a equipe que vê o caso. O cliente não vê. Abrir fica registrado. |
| Só advogado descarta | O assistente liga ao caso e calcula, mas não diz "não tem prazo". |
| O vencido não some | Fica no topo da agenda até alguém marcar como cumprido, com nome e hora. |
| Calendário sem dado do caso | O arquivo `.ics` leva só o número interno do caso e a área. |

## O que NÃO cobre
- **O Domicílio Judicial Eletrônico** (citação e intimação pessoal): pede certificado digital e credencial do CNJ.
- **Tribunal que ainda publica fora do DJEN**, e intimação feita só no portal do sistema.
- **Feriado estadual, municipal e do tribunal:** continua como alerta na memória (regra 7).
- **Prazo em horas ou meses:** a tela avisa que o texto fala nele e pede a conta à mão.

## Onde está
`dominio/intimacoes.py` (texto, sugestão, link), `dominio/ics.py` (calendário), `infra/djen.py` (a API), `casos_de_uso/intimacoes.py`,
`casos_de_uso/agenda.py`, migração 0016, `web_simples/app.js` (`telaAgenda`, `telaIntimacoes`). `JURIDICO_DJEN=gravado` usa publicações fictícias, e
`desligado` desliga.

## A API
`GET https://comunicaapi.pje.jus.br/api/v1/comunicacao`, sem chave, com `numeroOab`, `ufOab`, `dataDisponibilizacaoInicio`, `dataDisponibilizacaoFim`
(AAAA-MM-DD), `pagina` e `itensPorPagina` (100). A página oficial da documentação recusa leitura automática (403 em 25/12/2026), então o formato foi conferido
em três fontes que o usam: os projetos [Rito](https://github.com/matheusmongarde/rito) e [consulta-pje](https://github.com/haderalva/consulta-pje), e o
[guia da enwp](https://enwp.com.br/blog/api-oab). **Nunca rodou contra o CNJ de verdade daqui:** a primeira leitura real é a do advogado do piloto.

Limite: cerca de 20 pedidos por minuto. O sistema faz um de cada vez, com 3,5 segundos entre eles, e divide o período quando passa de mil publicações.

## Como testar
`tests/test_intimacoes.py` (73 testes, sem rede). Na demonstração (`.\demo.ps1`), a advogada de consumidor já recebe três publicações fictícias.

## Perguntas para o advogado
1. O assistente deve poder marcar "não tem prazo"? Hoje não pode.
2. A primeira leitura traz os últimos 30 dias. É o bastante para quem começa a usar?
3. O e-mail diário deve listar os prazos do dia, além das publicações novas?
