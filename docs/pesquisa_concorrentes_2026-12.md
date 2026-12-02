# Pesquisa de concorrentes e próximos serviços (01/12/2026)

Pedido do usuário: *"Realize uma pesquisa de serviços e veja o que os concorrentes oferecem que ainda não temos e crie uma
lista de próximos serviços a fazer para oferecer também."*

**Como foi feita:** busca na web em 01/12/2026. A maior parte das fontes é material dos próprios fornecedores (blogs e
páginas de produto), então o que cada um "oferece" é o que ele **anuncia**, não o que foi testado. Números de clientes e
de ganho de tempo são autodeclarados e não entram aqui como fato.

## 1. Quem olhamos

| Tipo | Concorrentes | O que anunciam |
|---|---|---|
| Gestão do escritório | Astrea (Aurum), ADVBOX, Projuris ADV, EasyJur, Promad, Legal One (Thomson Reuters), TOTVS Jurídico | Processos, agenda e prazos, captura de intimações, tarefas com fluxo e responsáveis, financeiro (honorários, boletos), modelos de documentos, relatórios, IA para petições |
| IA jurídica | Jus IA (Jusbrasil), ChatADV, "Donna" da ADVBOX, Projuris IA | Pesquisa jurídica com referências, criação de peças, análise de documentos; ChatADV também no WhatsApp |
| Publicações e intimações | Projuris, EasyJur, Publicações Online (POL), Promad | Captura nos diários oficiais e no Domicílio Judicial Eletrônico, com o prazo calculado |
| Jurisprudência e dados | Turivius, Predictus, Escavador | Pesquisa de jurisprudência, jurimetria, consulta de processos por CPF/CNPJ/OAB por API |
| Cálculos | Cálculo Jurídico, Previdenciarista, Debit, Dr. Calc | Trabalhista (padrão PJe-Calc), previdenciário (leitura do CNIS, planejamento, RMI), cível, bancário, atualização monetária |
| Certidões | Docket, Central das Certidões, PortData | Pedido, leitura e gestão de certidões para due diligence |
| Atendimento e captação | RD Station, Agendor, SocialHub, módulos de CRM do EasyJur/ADVBOX/Projuris | CRM com funil, WhatsApp com triagem automática e agendamento |
| Referência internacional | Clio (Manage e Grow) | Formulários de entrada, portal do cliente com mensagens e pagamento, assinatura eletrônica, montagem de documentos por modelo |

## 2. O que já temos (e eles não destacam)

São diferenciais a manter. Nenhum concorrente pesquisado anuncia estes cuidados com essa clareza:

- **Fonte conferida em toda afirmação jurídica.** Afirmação sem fonte conferida deixa o caso "Pendente", e há um
  conferidor que pega artigo inventado.
- **Pseudonimização antes da IA.** A IA só lê o texto com marcadores.
- **Nada vai ao cliente sem a aprovação do advogado.** É regra do domínio, com teste.
- **Recusa registrada** de pedido de fraude ou ocultação de bens.
- **LGPD completa para o titular**: ver, exportar, consentir e revogar, pedir exclusão.
- **Auditoria encadeada** e verificação em duas etapas obrigatória.
- **Multiárea com advogados-agentes** por área e triagem automática (área, urgência, checklist de documentos).

## 3. O que eles oferecem e nós ainda não

"No plano" indica que algo parecido já está previsto num módulo de `docs/plano.md`.

| # | Serviço | Quem anuncia | No plano? |
|---|---|---|---|
| 1 | Captura automática de intimações e publicações (DJEN e Domicílio Judicial Eletrônico), virando prazo na agenda | Projuris, EasyJur, POL, Promad | Não. O módulo 7 monitora processos pelo DataJud, mas não lê publicações |
| 2 | Agenda com prazos e compromissos, sincronizada com Google/Outlook | EasyJur, Projuris, Astrea | Parcial: prazos no módulo 5, sem agenda |
| 3 | Tarefas com fluxo de trabalho, responsáveis, aprovação e produtividade da equipe | ADVBOX, EasyJur | Parcial: tarefas no módulo 6 |
| 4 | Financeiro: honorários (fixo, êxito, parcelado), boleto/Pix, inadimplência, fluxo de caixa, relatórios | EasyJur, Projuris, Conta Azul | Parcial: honorários e NFS-e no módulo 6 |
| 5 | Modelos de documentos (procuração, contrato de honorários, petições) preenchidos com os dados do caso | Projuris, EasyJur, Clio | Não |
| 6 | Assinatura eletrônica de procuração e contrato | Clio (via DocuSign) | Não |
| 7 | Peças escritas por IA a partir do caso (inicial, contestação, recursos) | ADVBOX, Jus IA, Projuris | Não: o módulo 3 faz a ANÁLISE, não a peça |
| 8 | Portal do cliente com mensagens, andamento em linguagem simples e pagamento | Clio, Astrea | Parcial: há portal com status e checklist |
| 9 | WhatsApp: avisos e triagem inicial pelo canal que o cliente usa | Projuris, EasyJur, ChatADV, SocialHub | Não |
| 10 | CRM e funil de captação (contato → consulta → proposta → contrato) | EasyJur, ADVBOX, RD Station, Clio Grow | Não |
| 11 | Cálculos especializados: trabalhista (padrão PJe-Calc) e previdenciário (leitura do CNIS, tempo, carência, RMI, planejamento) | Cálculo Jurídico, Previdenciarista | Parcial: o módulo 5 faz prazos e correção monetária |
| 12 | Pesquisa de jurisprudência e jurimetria | Turivius, Jus IA, Predictus | Parcial: súmulas e temas na base local |
| 13 | Certidões automáticas para due diligence | Docket, Central das Certidões | Parcial: o módulo 7 renova certidões, não emite |
| 14 | Relatórios gerenciais (prazos cumpridos, carteira, produtividade, financeiro) | Projuris, EasyJur | Não |
| 15 | Timesheet (horas por caso, para cobrar por hora) | EasyJur, Legal One | Não |
| 16 | Aplicativo de celular (cliente e equipe) | Astrea, Clio | Não: hoje é site local |

## 4. Lista de próximos serviços (proposta, em ordem)

A ordem mistura o valor para o escritório, o risco de perder prazo, o que encaixa no que já existe e o esforço.
**Os pontos "decisão sua" precisam de resposta antes de construir.**

### Prioridade 1: o que um escritório sente falta no dia 1
1. **Captura de intimações → prazo na agenda** (itens 1 e 2). Lê as comunicações do DJEN e do Domicílio Judicial
   Eletrônico do escritório e cria o prazo pela calculadora do módulo 5, com a memória de cálculo.
   - Decisão sua: usar as fontes do CNJ diretamente ou contratar um fornecedor de captura (custo mensal).
   - Os detalhes das APIs ainda precisam ser conferidos na documentação do CNJ.
2. **Contratação do cliente** (itens 5 e 6). Contrato de honorários e procuração gerados a partir do caso, assinatura
   eletrônica e o caso só avança com o contrato assinado.
   - Decisão sua: fornecedor de assinatura (por exemplo assinatura gov.br, ou um provedor pago) e os modelos do
     escritório.
3. **Financeiro básico** (item 4). Honorários por caso (fixo, êxito, parcelas), cobrança por Pix/boleto, aviso de
   atraso e recibo; a NFS-e já está no módulo 6.
   - Decisão sua: banco ou gateway de pagamento e o município (NFS-e).

### Prioridade 2: produtividade e relação com o cliente
4. **Agenda e tarefas da equipe** (itens 2 e 3). Prazos, audiências e tarefas com responsável; alertas; sincronização com
   o Google Agenda.
5. **Portal do cliente 2.0** (item 8). Mensagens seguras com o escritório, "o que aconteceu no meu caso" em linguagem
   simples (sempre aprovado pelo advogado) e pagamento.
6. **WhatsApp oficial** (item 9), só RECEPTIVO e para avisos que o cliente pediu.
   - O Provimento 205/2021 da OAB admite chatbot para os primeiros esclarecimentos, mas não captação ativa por disparo.
   - Decisão sua: número e conta do WhatsApp Business, com custo por conversa.
7. **Peças a partir da análise aprovada** (item 7). Primeira versão da petição feita sobre a análise já revisada, com as
   mesmas regras de fonte conferida; o advogado revisa antes de qualquer uso. Depende do módulo 3 e da chave da API.

### Prioridade 3: especialização e gestão
8. **Cálculos por área** (item 11).
   - Previdenciário: o CNIS lido pelo OCR do Windows, com tempo de contribuição, carência e simulações.
   - Trabalhista: verbas rescisórias e horas extras.
   - Encaixa nas áreas que já temos e no módulo 5.
9. **Certidões para due diligence** (item 13). Pedido e acompanhamento das certidões de proteção patrimonial e imobiliário,
   e a regra 11 (dívida achada leva o caso para defesa processual) passa a rodar sozinha.
10. **Pesquisa de jurisprudência** (item 12). Primeiro na base local (súmulas e temas), depois nas fontes dos tribunais;
    nada "de memória" (regra 4).
11. **CRM e funil** (item 10). Do primeiro contato ao contrato, com taxa de conversão por área.
12. **Relatórios gerenciais e timesheet** (itens 14 e 15).
13. **Celular** (item 16). Primeiro como site instalável no celular (PWA), sem loja de aplicativos. Exige o site fora
    deste computador: decisão de hospedagem.

### O que NÃO recomendo copiar
- **Consulta de processos de terceiros por CPF** (Escavador, Predictus). Choca com a regra 13 (DataJud só com o número do
  processo e com autorização) e com a LGPD. Só com base legal clara e decisão sua.
- **"Análise de juiz"** (jurimetria por magistrado). Envolve dado pessoal de magistrados e pede cuidado ético. Se vier,
  que seja por tribunal ou órgão, não por pessoa.
- **Disparo de mensagens para captar clientes.** O Provimento 205/2021 veda a captação ativa.

## 5. Fontes

- Comparativos e funcionalidades de gestão:
  - [Salesforce: software para advogados](https://www.salesforce.com/br/blog/software-para-advogados/)
  - [EasyJur: comparativo 2026](https://easyjur.com/blog/melhores-softwares-juridicos-comparativo/)
  - [Projuris: melhores softwares](https://www.projuris.com.br/blog/melhores-softwares-juridicos-do-mercado/)
  - [Projuris ADV](https://projuris.com.br/adv)
  - [Thomson Reuters: guia](https://www.thomsonreuters.com.br/pt/juridico/melhor-software-juridico.html)
  - [ADVBOX: funcionalidades](https://advbox.com.br/blog/qual-software-de-gestao-da-usuarios-ilimitados-e-melhor-custo-beneficio/)
  - [ADVBOX: IA](https://www.advbox.com.br/inteligencia-artificial)
  - [ADVBOX: recursos](https://advbox.com.br/recursos)
  - [ADVBOX: CRM](https://advbox.com.br/crm)
  - [EasyJur: principais recursos](https://easyjur.com/blog/principais-recursos-do-easyjur-que-todo-advogado-deveria-conhecer/)
  - [TOTVS Jurídico](https://www.totvs.com/juridico/)
  - [Conta Azul: advocacia](https://contaazul.com/segmentos/escritorios-de-advocacia/)
- IA jurídica:
  - [Alura: ferramentas de IA para advogados](https://www.alura.com.br/artigos/ia-para-advogados)
  - [Times Brasil: Jus IA](https://timesbrasil.com.br/empresas-e-negocios/tecnologia-e-inovacao/jusbrasil-inteligencia-artificial-advogados/)
  - [estudo experimental (arXiv)](https://arxiv.org/html/2510.18108v1)
  - [OAB-RJ: cartilha de uso ético da IA](https://oabrj.org.br/sites/default/files/cartilha_para_o_uso_etico_da_ia_na_pratica_juridica.pdf)
- Publicações e intimações:
  - [Projuris: monitoramento de publicações](https://www.projuris.com.br/blog/monitoramento-de-publicacoes/)
  - [Migalhas: captura de intimações](https://www.migalhas.com.br/depeso/286482/como-capturar-intimacoes-e-nao-perder-prazos-com-o-projuris)
  - [Folha Vitória: POL e Promad com o DJE](https://www.folhavitoria.com.br/geral/publicacoes-online-e-promad-expandem-servicos-para-apoiar-profissionais-juridico/)
  - [CNJ: manual do Domicílio Judicial Eletrônico](https://www.cnj.jus.br/wp-content/uploads/2025/02/manual-domicilio-ed3-2025-1.pdf)
  - [CNJ/OAB: folder Jus.br](https://cnj.jus.br/wp-content/uploads/2025/03/folder-jus-br-oab-2025-ajustado.pdf)
  - [TJMG: protocolo DJEN e Domicílio](https://tjmg.jus.br/data/files/D4/44/4E/4A/FB82B91042A101B99128CCA8/Protocolo%20DJEN%20e%20Domicilio%20Judicial%20Eletronico%20_externos_%20-%20Ago%2025.pdf)
- Jurisprudência e dados:
  - [Turivius: jurimetria](https://turivius.com/jurimetria/)
  - [Escavador: API](https://www.escavador.com/blog/categoria/api-juridica/)
  - [Predictus](https://www.nsctotal.com.br/?p=7396636)
  - [CNJ: API pública do DataJud](https://www.cnj.jus.br/wp-content/uploads/2023/05/tutorial-api-publica-datajud-beta.pdf)
- Cálculos:
  - [Cálculo Jurídico](https://calculojuridico.com.br/calculos-judiciais/)
  - [Previdenciarista](https://previdenciarista.com/)
  - [Previdenciarista: IA para cálculos](https://previdenciarista.com/inteligencia-artificial-analisar-calculos-previdenciarios/)
  - [Debit](https://www.debit.com.br/revenda)
  - [CNJ: plataforma de cálculos judiciais](https://www.cnj.jus.br/plataforma-que-simplifica-calculos-judiciais-e-disponibilizada-para-todos-os-tribunais-do-pais/)
- Certidões:
  - [ComputerWeekly: Docket](https://www.computerweekly.com/br/reportagen/Plataforma-de-IA-permite-desburocratizar-operacoes-de-empresas)
  - [Canaltech: Central das Certidões](https://canaltech.com.br/internet/site-permite-solicitar-documentos-em-mais-de-12-mil-cartorios-do-brasil-206110/)
- Atendimento, CRM e WhatsApp:
  - [Projuris: autoatendimento no WhatsApp](https://www.projuris.com.br/blog/autoatendimento-via-whatsapp/)
  - [EasyJur: CRM no WhatsApp](https://easyjur.com/blog/crm-no-whatsapp-para-escritorio-de-advocacia-como-centralizar-o-atendimento/)
  - [ADVBOX: CRM integrado](https://advbox.com.br/blog/crm-integrado)
  - [RD Station: CRM para advogados](https://www.rdstation.com/produtos/crm/solucoes/para-advogados)
  - [SocialHub](https://www.socialhub.pro/blog/whatsapp-para-advogados-escritorios-advocacia-captar-atender-fidelizar/)
  - [Estado de Minas: IA no WhatsApp](https://www.em.com.br/mundo-corporativo/2026/07/amp/7469453-ia-no-whatsapp-muda-o-atendimento-na-advocacia.html)
- Ética e publicidade:
  - [OAB: Provimento 205/2021](https://www.oab.org.br/leisnormas/legislacao/provimentos/205-2021)
  - [Projuris: o provimento](https://www.projuris.com.br/blog/provimento-205-2021/)
- Internacional:
  - [Clio: formulários de entrada](https://clio.com/features/online-intake-forms/)
  - [Clio Suite](https://www.clio.com/suite/)
  - [Above the Law: Clio](https://abovethelaw.com/legal-innovation-center/member-content/clio-empowers-law-firms-to-put-clients-first-and-manage-matters-and-financials-from-anywhere-at-anytime)
