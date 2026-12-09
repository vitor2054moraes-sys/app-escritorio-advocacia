# Módulo 5 — Prazos e cálculos

Sessão 13 (08/12/2026). O plano saiu com 11 perguntas jurídicas, e o usuário respondeu no mesmo dia. O módulo foi
feito com essas respostas. O que a conta não cobre aparece como ALERTA na memória (regras 7 e 8 de
`docs/regras_do_agente.md`), e quem confere é o advogado.

## As respostas do usuário
| Pergunta | Resposta | Como ficou |
|---|---|---|
| Quais contagens? | "TODOS" | CPC (dias úteis, art. 219), Juizados Especiais Cíveis (Lei 9.099, art. 12-A), CLT (art. 775) e CPP (dias corridos, art. 798). |
| De qual data a contagem começa? | "Por aquela que advogados usam" | **Disponibilização no Diário eletrônico** (padrão da tela): publicação no dia útil seguinte e começo no dia útil depois da publicação (Lei 11.419, art. 4º, §§ 3º e 4º; CPC, art. 224). Também a **intimação pelo sistema** (dia da ciência ou o 10º dia corrido do envio, Lei 11.419, art. 5º) e o **ato em data certa** (pessoal, audiência, juntada; CPC, art. 231). |
| Recesso de 20/12 a 20/01 | "Não pode ser alterado conforme adm ou advogado" | Sempre aplicado (CPC, art. 220; CLT, art. 775-A; CPP, art. 798-A; Juizados pelo CPC, art. 220). Não há opção para desligar, e um teste confere. Só as exceções que a própria lei traz (CPP, art. 798-A: réu preso, Lei Maria da Penha, medida urgente) o afastam, e elas ficam escritas na memória. |
| Índice de cada área e regra antes da Lei 14.905/2024 | "Utilize o mais utilizado" | Ver "Regimes" abaixo. A regra de antes de 30/08/2024 é a das tabelas práticas dos tribunais estaduais (INPC + 1% ao mês), com um alerta sobre a decisão da Corte Especial do STJ (Selic). |
| A BrasilAPI e o Banco Central | "Isso" (só o ano e o código da série) | `infra/fontes_publicas.py`: endereços fixos, prazo curto, resposta conferida, guardado no banco. |

As perguntas que ficaram sem resposta tiveram o padrão mais conservador, e cada uma aparece como alerta:
- **Prazo em dobro:** o advogado marca, e a memória pede para conferir a hipótese.
- **Feriado estadual, municipal ou do tribunal:** alerta em todo prazo, como diz a regra 7.
- **Prazo de direito material** (decadência, prescrição): fica fora desta versão.
- **Pro rata die:** não entra. A conta usa meses cheios, como as tabelas.
- **Quem usa a calculadora:** a equipe. O cliente não usa; o que chega a ele é a mensagem do advogado.

## Regimes de correção (padrão pela área do caso; o advogado pode escolher outro)
| Regime | Áreas (padrão) | Regra |
|---|---|---|
| Cível | consumidor, cível, família, empresarial, imobiliário, penal, proteção patrimonial, defesa processual | Até 08/2024: INPC + juros de 1% ao mês (CC, art. 406; CTN, art. 161, § 1º); antes de 2003, 0,5% (CC de 1916). Desde 09/2024: IPCA + taxa legal = Selic − IPCA, zero se negativa (CC, arts. 389 e 406, com a Lei 14.905/2024). |
| Trabalhista | trabalhista | Antes do ajuizamento: IPCA-E + juros pela TR (ADC 58; Lei 8.177, art. 39). Do ajuizamento a 08/2024: Selic. Desde 09/2024: IPCA + taxa legal. Alerta: conferir no PJe-Calc. |
| Fazenda Pública | previdenciário, administrativo | Selic uma única vez desde 12/2021 (EC 113/2021, art. 3º). Antes disso (Temas 810 do STF e 905 do STJ) a conta para e explica. |
| Tributário | tributário | Selic desde 01/1996 (Lei 9.250/1995, art. 39, § 4º). |

Em todos os regimes:
- meses cheios, do mês da data inicial ao mês ANTERIOR ao da data final;
- juros simples sobre o valor corrigido;
- a deflação entra, sem baixar do valor original;
- se faltar o mês na série do Banco Central, a conta para e diz até quando dá;
- não calcula antes do Plano Real (07/1994).

## Entregas
| Peça | Onde | O que garante |
|---|---|---|
| Contagem | `dominio/prazos.py` (puro) | Os 4 ritos, os 3 eventos, a suspensão fixa, a Súmula 310 e o art. 798, § 3º no CPP, o prazo em dobro, a urgência (regra 9: menos de 5 dias úteis). Memória dia a dia e alertas. |
| Correção | `dominio/correcao.py` (puro) | Os 4 regimes, as séries do SGS (IPCA 433, INPC 188, Selic 4390, IPCA-E 10764, TR 7811). Memória mês a mês. |
| Fontes | `infra/fontes_publicas.py` | Feriados por ano e índices por mês guardados (migração 0011). O ano corrente é renovado a cada 30 dias, e o mês ainda não publicado é perguntado de novo no máximo a cada 6 h. Fonte fora do ar = erro 503 claro, nada gravado. |
| Caso de uso | `casos_de_uso/calculos.py` | Só a equipe que vê o caso; resultado CIFRADO no caso (o vencimento fica em claro para a lista de urgência); auditoria sem valores; ver a lista registra acesso. |
| Rotas | `GET /casos/{id}/calculos`, `GET …/calculos/opcoes`, `POST …/calculos/prazo`, `POST …/calculos/correcao` | Equipe (administrador, advogado da área, assistente). Outra área: 404. |
| Tela | `web_simples/app.js` → `blocoCalculos` | Seção "Prazos e cálculos" na página do caso: os dois formulários, a lista com a situação (no prazo, urgente, vencido) e a memória em `<details>`. |
| Banco | migração 0011 | As tabelas `prazos` e `calculos` da 0001 eram rascunho (sem uso) e foram refeitas; mais `feriados`, `feriados_anos`, `indices_mensais` e `indices_consultas`. |

## Conferido
- O IPCA e o INPC de 2024 vindos do Banco Central dão 4,83% e 4,77%, os acumulados oficiais. Os testes usam esses
  valores.
- Os feriados de 2026 e 2027 da BrasilAPI trazem Carnaval, Sexta-feira Santa e Corpus Christi.
- Na demonstração, com dados reais:
  - disponibilização em 15/12/2026 e 15 dias úteis no CPC → vence em 10/02/2027, passando pela suspensão e pelo
    Carnaval de 2027;
  - R$ 1.000,00 de 15/01/2024 a 10/01/2025 no regime cível → R$ 1.148,16 (INPC + 1% até 08/2024, IPCA + taxa legal
    depois).

## Como testar
- `tests/test_prazos.py` (16 testes): cada rito, cada evento, a suspensão, o Carnaval, o CPP com e sem exceção, a
  ciência no sábado, o 10º dia no domingo, o prazo em dobro, a urgência e a entrada inválida.
- `tests/test_calculos.py` (18 testes): os regimes, a taxa legal negativa, a deflação, os juros a partir de uma data,
  o mês não publicado, as três fases trabalhistas, os períodos fora da conta, o cifrado e a auditoria, o cache das
  fontes, a fonte fora do ar e as permissões nas rotas.
- Nenhum teste vai à rede: o `conftest.py` bloqueia, e os testes trocam as buscas por funções de teste.

## Fora desta versão
- A IA pedir o prazo e a correção à calculadora (ferramenta na chamada do módulo 3). Hoje a análise escreve "calcular
  pela calculadora", e o advogado calcula na página do caso.
- Feriados estaduais e municipais cadastrados pelo escritório (hoje: alerta).
- Os Temas 810 e 905 (Fazenda antes de 12/2021), pro rata die e prazos de direito material.
