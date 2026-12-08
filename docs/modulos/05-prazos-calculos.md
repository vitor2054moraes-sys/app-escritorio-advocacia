# Módulo 5 — Prazos e cálculos (PLANO, aguardando respostas)

Sessão 13 (08/12/2026). Só o plano: o código espera as respostas da seção "Perguntas", porque são regras jurídicas e a
regra do projeto é **perguntar antes de supor**. O que está escrito abaixo como "entendo que" é para o advogado
conferir; nada disso vira código sem a resposta.

## Objetivo
Uma calculadora que a IA e a equipe usam do mesmo jeito (regras 7 e 8 de `docs/regras_do_agente.md`):
- **prazo:** data-limite a partir de um ato (intimação, publicação, citação), com a memória de cálculo dia a dia;
- **correção:** valor atualizado por série oficial do Banco Central, com a memória mês a mês.

A IA nunca calcula de cabeça: ela pede o cálculo à ferramenta, e a memória vai junto para a revisão do advogado.

## Desenho proposto (camadas de sempre)
| Peça | Onde | O que faz |
|---|---|---|
| Regras de contagem | `dominio/prazos.py` (puro) | Recebe a data do ato, o número de dias, o tipo de contagem e o calendário; devolve a data-limite e a memória (cada dia: conta / não conta e por quê). |
| Calendário | `infra/feriados.py` | Feriados nacionais da BrasilAPI (`brasilapi_feriados` em `docs/fontes.json`), guardados no banco por ano; feriado estadual, municipal ou suspensão do tribunal que não esteja na lista vira **ALERTA** na memória (regra 7). |
| Séries | `infra/sgs.py` | IPCA 433, INPC 188, Selic 4390 do SGS (`bcb_sgs`), guardadas no banco por mês; mês sem dado publicado = o cálculo para e diz até quando dá. |
| Correção | `dominio/correcao.py` (puro) | Valor, data inicial, data final, índice e regra de juros → valor final e memória mês a mês. |
| Casos de uso | `casos_de_uso/calculos.py` | Quem pode calcular, o cálculo guardado no caso (versão, quem pediu), auditoria sem o valor. |
| Tela | `web_simples/app.js` | Calculadora na página do caso, com a memória e os alertas visíveis. |
| IA | ferramenta para o módulo 3 | A análise pede o prazo e a correção à ferramenta; o resultado volta como fonte "calculadora". |

Rede: só a BrasilAPI e a API do Banco Central, e só com o ano ou o código da série (nenhum dado do caso sai). Sem
dependência nova: o `httpx` já fixado basta (o plano antigo citava `python-bcb`; não é preciso).

## Perguntas (respostas do advogado / do usuário)

### Prazos processuais
1. **Quais contagens entram na primeira versão?** Entendo que são:
   - CPC: dias úteis (art. 219);
   - CPP: dias corridos (art. 798);
   - CLT: dias úteis (art. 775);
   - Juizados Especiais: dias úteis (Lei 9.099, art. 12-A).

   Fica só CPC + CPP, como diz a regra 7, ou entram as quatro?
2. **Começo da contagem:**
   - Entendo que no CPC se exclui o dia do começo e se inclui o do vencimento (art. 224).
   - No Diário eletrônico, a publicação é o primeiro dia útil depois da disponibilização, e a contagem começa no primeiro
     dia útil depois da publicação (art. 224, §§ 2º e 3º).
   - **A calculadora pede a data da disponibilização, a da publicação ou a da intimação?** E ela trata os casos do
     art. 231 (correio, oficial de justiça, intimação eletrônica com 10 dias para a consulta, Lei 11.419, art. 5º, § 3º)?
3. **Recesso:**
   - Entendo que os prazos do CPC ficam suspensos de 20/12 a 20/01 (art. 220), e na CLT também (art. 775-A).
   - A calculadora aplica essa suspensão sozinha?
   - E no CPP? Entendo que lá o prazo é contínuo (art. 798), e a calculadora só o prorroga quando termina em domingo ou
     feriado (§ 3º).
4. **Prazo em dobro** (Fazenda Pública, MP, Defensoria — arts. 180, 183, 186; litisconsortes, art. 229): a calculadora
   pergunta quem é a parte, ou fica para o advogado informar o número de dias já dobrado?
5. **Feriados fora da BrasilAPI** (estaduais, municipais, do tribunal, ponto facultativo, indisponibilidade do sistema
   do art. 224, § 1º):
   - só ALERTA, como diz a regra 7?
   - ou o escritório cadastra os da sua comarca e o alerta fica só para o que não estiver cadastrado?
6. **Prazos de direito material** (decadência e prescrição, como o CDC art. 26, que a triagem já cita em dias
   corridos): entram na calculadora ou ficam só com o advogado?

### Correção e juros
7. **Qual índice em cada caso, na falta de índice no contrato?** Entendo que, desde a Lei 14.905/2024:
   - a correção é pelo IPCA (CC art. 389, parágrafo único);
   - os juros legais são a Selic menos o IPCA, e o resultado negativo vale zero (CC art. 406, §§ 1º e 3º).

   Perguntas:
   - Qual a regra para o período ANTES de 30/08/2024 (transição)?
   - Na área trabalhista vale o que ficou da ADC 58 do STF, ou a Lei 14.905?
   - Débitos da Fazenda Pública: a Selic uma única vez (EC 113/2021, art. 3º)?
   - Onde entra o INPC (188)? Tabelas de tribunal? Previdenciário?
8. **Detalhes do cálculo:**
   - pro rata die no mês incompleto ou só meses cheios?
   - mês de IPCA negativo entra (deflação) ou é zerado?
   - juros simples ou compostos?
   - termo inicial dos juros: citação, vencimento ou evento danoso, conforme o caso?
9. **Tabelas dos tribunais** (por exemplo a do TJ do estado do escritório): é preciso bater com alguma, para o
   advogado comparar?

### Produto
10. **Quem usa a calculadora:** só advogado e assistente, ou o cliente também vê o resultado (pela mensagem do
    advogado, como no módulo 4)?
11. **Rede:** o servidor pode chamar a BrasilAPI e a API do Banco Central? Só vão o ano e o código da série.

## Testes previstos (antes do código)
- Contagem com sexta-feira, feriado nacional, fim de mês, ano bissexto e recesso.
- CPP prorrogado quando termina no domingo.
- Feriado faltando vira alerta, nunca silêncio.
- Correção com mês sem dado publicado: o cálculo para e diz até quando dá.
- Os valores conferidos contra a calculadora do Banco Central (Calculadora do Cidadão) em 3 ou 4 exemplos fixos.
- Sem rede nos testes: as séries e os feriados vêm de arquivos fictícios.
