# Módulo 1 — Triagem

Começado em 01/12/2026, depois do "continue" do usuário à proposta "terminar penal/defesa e começar o módulo 1 (triagem,
coleta e o vínculo cliente↔caso feito pelo escritório)". Coleta (upload, OCR) é o módulo 2: aqui só nasce o checklist.

## Objetivo
O cliente conta o caso pelo portal e o sistema:
- guarda o relato cifrado e uma cópia PSEUDONIMIZADA, a única que a IA vai ler (regra 12);
- registra os consentimentos (LGPD art. 7º e 8º);
- classifica a área pelas palavras-chave do `docs/areas.json`, com a confiança;
- detecta a urgência (regra 9);
- com a área clara, gera o checklist de documentos da área e põe o caso em "aguardando documentos". Sem área clara, o
  caso fica em "triagem" para a equipe decidir.

## Entregas
1. **`dominio/triagem.py`** (puro, sem I/O):
   - `normalizar`: minúsculas, sem acento, espaços simples (a mesma regra das palavras do catálogo);
   - `classificar_area`: casa palavra ou expressão INTEIRA; pontos por área; desempate pelo catálogo; confiança:
     - **alta**: 2+ palavras da área e pelo menos o dobro da segunda;
     - **média**: a área ganha, mas sem essa folga;
     - **baixa**: empate ou só uma palavra;
     - **nenhuma palavra**: sem área (a equipe decide);
   - `detectar_urgencia`: as listas `urgencias` do catálogo + as datas do relato, pelas regras 7 e 9:
     - prisão, liminar e violência doméstica → urgente;
     - audiência ou prazo com data nos próximos 7 dias corridos → urgente (5 dias úteis nunca passam de 7 corridos:
       o corte não deixa escapar nenhum caso; a data certa é da calculadora, no módulo 5);
     - audiência ou prazo SEM data, ou com data passada → urgente "conferir a data" (regra 9: na dúvida, urgente);
     - data mais longe → atenção;
   - `pseudonimizar`: troca CPF, CNPJ, e-mail, telefone, número de processo (CNJ), placa e CEP por marcadores
     ([CPF_1]…), e os NOMES que o próprio cliente listar em "pessoas e empresas envolvidas" ([PESSOA_1], [EMPRESA_1]),
     mais o nome dele ([CLIENTE]). Devolve o texto e o mapa.
2. **`casos_de_uso/triagem.py`**:
   - `enviar_relato` (cliente logado): confere o consentimento + caso + relato + pseudônimos + triagem + status, tudo numa
     transação; no máximo 5 casos novos por cliente por dia;
   - `definir_area` (advogado ou administrador, com motivo): para o caso que ficou em "triagem";
   - `meus_casos` / `meu_caso` (cliente): só o status, a área e o checklist — nunca a análise;
   - `conferir_identidade` (equipe): marca que a identidade do cliente foi conferida (o vínculo conta↔caso é do
     escritório: o CPF do portal é só declaração).
3. **Migração 0005**: tabela `triagens` (o que o classificador achou: códigos e palavras do catálogo, sem dado
   pessoal) e `clientes.identidade_conferida_em/_por`.
4. **Rotas**: `POST/GET /api/cliente/casos`, `GET /api/cliente/casos/{id}`, `GET /api/triagem/formulario`,
   `PUT /api/casos/{id}/area`, `POST /api/clientes/{id}/identidade`. Cada uma com a política declarada.
5. **Tela** (`web_simples/`, como na sessão 04): "Contar meu caso" e "Meus casos" para o cliente; no caso, a triagem
   para a equipe (palavras achadas, confiança, motivos de urgência, identidade conferida ou não) e "Definir a área".
6. **Testes**: os 12 casos fictícios têm de cair na área esperada e com a urgência esperada; pseudonimização;
   transação; política das rotas; cliente não vê caso de outro.

## Decisões provisórias (para o usuário confirmar)
1. **Nomes de terceiros**: sem modelo de reconhecimento de nomes instalado (o `lener-br` precisa de um), o portal pede
   que o cliente liste as pessoas e empresas envolvidas, e o sistema troca esses nomes. Nome que ele não listar fica no
   texto: o advogado confere o relato pseudonimizado antes da IA (módulo 3).
2. **Consentimentos**: os do CADASTRO (sessão 04) valem: sem o de "atendimento jurídico" ativo, o relato não é aceito;
   o de "análise por IA" continua opcional e se muda em Minha conta (sem ele, o caso segue só com a equipe — o
   fornecedor de IA ainda está em aberto, art. 33). A triagem não pede de novo.
3. **Identidade conferida**: neste módulo é só um selo (com quem e quando) e um aviso na tela da equipe. Se ela deve
   BLOQUEAR algo (por exemplo, o envio da resposta ao cliente), é decisão do usuário.
4. **Área sugerida pelo cliente**: campo opcional; vale só como dica para a equipe, não decide a área.
5. **Confiança baixa ou sem área**: o caso fica em "triagem" até alguém da equipe definir a área (com motivo). Quem vê
   caso sem área continua como hoje (qualquer advogado) até a decisão pendente desde a sessão 03.
6. **A tela segue em HTML/JS sem build** (`web_simples/`). Passar para Vite + React pede baixar pacotes do npm: fica
   para quando o usuário liberar.

## Como testar
- `& "$env:USERPROFILE\.venvs\app-advocacia\Scripts\python.exe" tools\ci.py`
- Demonstração: `.\demo.ps1` → entrar como cliente → "Contar meu caso".
