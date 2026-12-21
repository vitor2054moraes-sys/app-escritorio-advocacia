# Decisões técnicas, explicadas

Para quem avalia o projeto e para quem vai defendê-lo numa entrevista. Cada decisão tem:
- a resposta curta (a que cabe em 20 segundos);
- o porquê;
- a alternativa que ficou de fora;
- o limite honesto;
- onde está no código.

---

## Segurança

### Por que scrypt para as senhas (e não SHA-256, bcrypt ou Argon2)?
**Curto:** scrypt é lento e gasta memória de propósito. Quem roubar o banco paga ~0,3 s e 128 MiB por tentativa, o que
mata o ataque com placa de vídeo.
- **Por quê:**
  - SHA-256 é rápido demais: uma GPU testa bilhões por segundo;
  - scrypt exige memória (N=2^17, r=8, p=1, o padrão da OWASP), e memória é o que a GPU tem pouco por núcleo;
  - está na biblioteca padrão do Python (`hashlib.scrypt`), então não precisa de dependência.
- **Alternativas:**
  - Argon2id é o primeiro da lista da OWASP hoje, mas precisa de biblioteca externa;
  - bcrypt corta a senha em 72 bytes.

  Com a regra de dependência mínima, scrypt foi o melhor da biblioteca padrão.
- **Detalhes que importam:**
  - os parâmetros ficam DENTRO do hash (`scrypt$N$r$p$sal$hash`), então dá para endurecer depois e refazer o hash no
    próximo login;
  - a comparação é em tempo constante;
  - o login de e-mail que não existe roda o scrypt contra um hash falso, com o mesmo tempo: não revela quem tem conta;
  - no máximo 4 scrypt ao mesmo tempo, para muitos logins juntos não derrubarem o app por memória.
- **Política:** 12 a 128 caracteres, sem regras de composição (NIST SP 800-63B). Recusa as 5000 senhas mais vazadas e
  a senha com o nome ou o e-mail da pessoa.
- **Onde:** `juridico/infra/senhas.py`.

### Por que a auditoria é encadeada por HMAC (e o que a "âncora" resolve)?
**Curto:** cada registro carrega o HMAC do anterior. Alterar, apagar ou inserir no meio quebra a cadeia, e a âncora
fora do banco pega até o apagamento do FIM.
- **Por quê:**
  - um log comum num banco é editável por quem tem o arquivo;
  - com `hash = HMAC(chave, campos + hash_anterior)`, mudar um registro exige refazer todos os seguintes, e isso exige a
    chave;
  - a chave não está no banco, está no cofre.
- **Por que HMAC e não SHA-256 puro:** com hash sem chave, quem mexe no banco recalcula a cadeia inteira. O HMAC exige o
  segredo.
- **A âncora:** a cadeia sozinha não pega quem apaga os últimos N registros, porque o que sobra continua coerente.
  - Por isso, depois de cada commit, o (número, hash) do último registro vai para um arquivo selado e cifrado.
  - Banco que termina antes da âncora = adulterado.
- **Limite honesto:** quem é o próprio usuário do Windows dono do cofre consegue refazer tudo. A proteção é contra
  quem mexe no arquivo sem ser ele: outra conta, um backup restaurado, um disco copiado.
- **Sem dado pessoal:** o detalhe com cara de CPF, CNPJ ou e-mail é recusado na gravação.
- **Onde:** `juridico/infra/auditoria.py` (`registrar`, `verificar`, `_gravar_ancora`).

### O que é a "chave de pedido por sessão" e por que não basta o cookie?
**Curto:** a sessão tem dois segredos. Um é o cookie (HttpOnly, SameSite=Strict). O outro é uma chave que a página
guarda no `sessionStorage` e manda num cabeçalho. Sem os dois, não há sessão.
- **Por quê:**
  - o site roda em `127.0.0.1`, e um cookie de `127.0.0.1` vale para QUALQUER porta;
  - outro programa local, numa porta qualquer, receberia o cookie se o navegador o mandasse;
  - o `sessionStorage` é isolado por origem, e a origem inclui a porta;
  - então só a página do próprio app tem a chave.
- **Junto com isso:**
  - toda escrita exige o cabeçalho `X-Advocacia-App` (um formulário de outro site não consegue mandar cabeçalho
    próprio);
  - pedido com `Sec-Fetch-Site` de outro site é recusado;
  - `TrustedHost` recusa nome de host estranho (DNS rebinding).
- **No banco:** só o SHA-256 do token e da chave. Um vazamento do banco não dá sessão.
- **Onde:** `juridico/casos_de_uso/contas.py` (topo do arquivo), `juridico/api/politica.py`, `juridico/api/app.py`.

### Segundo fator obrigatório (TOTP): o que foi além do básico?
- **Código usado uma vez só:** o passo aceito fica gravado, e nenhum código igual ou anterior vale de novo.
- **Tolerância:** ±1 passo (relógio do celular fora). O servidor confere os 3 passos sempre, em tempo igual.
- **Desafio de uso único entre a senha e o código:** com prazo e número de tentativas.
- **10 códigos de recuperação:** guardados como HMAC (com chave), nunca em claro.
- **Aviso por e-mail** em toda mudança do fator.
- **Onde:** `juridico/infra/totp.py`, `juridico/casos_de_uso/segundo_fator.py`.

### "Negado por padrão": como isso é garantido, e não só prometido?
Toda rota declara a política (`exige("admin", "advogado")`) e o app NÃO SOBE se alguma rota de `/api` ficar sem
política (`politica.conferir`). Um teste percorre todas as rotas. Advogado só vê casos da própria área, e um caso de
outra área responde "não encontrado" (não revela que existe). Toda leitura de caso fica registrada.

### Como funciona a pseudonimização, e por que ela vem antes da IA?
- **Curto:** CPF, CNPJ, e-mail, telefone, número de processo, placa, CEP e os nomes citados pelo cliente viram
  marcadores (`[CPF_1]`, `[PESSOA_1]`…). O mapa de volta fica cifrado no banco.
- **Por quê:** a IA trabalha para o advogado e não precisa saber quem é o cliente (LGPD: minimização; sigilo
  profissional).
  - O mesmo valor vira o mesmo marcador: "529.982.247-25" e "52998224725" são o mesmo CPF.
  - Um advogado CONFERE o texto com marcadores antes da IA ("Conferi o relato"), porque regex não acha tudo (nome não
    listado, dado de saúde).
- **Limite honesto:** o texto lido pelo OCR não passa pela pseudonimização, por isso ele NÃO vai para a IA.
- **Onde:** `juridico/dominio/triagem.py` (`pseudonimizar`), `juridico/casos_de_uso/analise.py`.

---

## IA (módulo 3)

### Como impedir que a IA invente lei?
**Curto:** a IA não decide o que é verdade. Um verificador em CÓDIGO decide.
- Toda afirmação precisa de `fonte_id` do catálogo e de artigo.
- Fonte fora do catálogo, sem artigo ou ainda não conferida por ferramenta → "pendente", com o motivo.
- O que a IA escreve no campo `verificacao` é ignorado.
- Caso com pendência não fica "concluído": vai para "Pendente", e o advogado confere na revisão.
- Nada vai ao cliente sem revisão aprovada: é regra do fluxo, com o banco recusando transição fora da tabela.
- **Onde:** `juridico/dominio/verificacao.py`, `juridico/casos_de_uso/analise.py`, `db/schema.sql` (`transicoes_status`).

### Por que saída estruturada (JSON Schema) e não "pedir JSON no prompt"?
- Com `output_config.format`, o modelo só consegue responder no formato.
- A resposta ainda passa pelo validador completo, porque a saída estruturada aceita só parte do JSON Schema.
- A parte fixa do pedido (regras, agente da área, catálogo de fontes) vai com cache de prompt, e o caso vem depois. As
  análises da mesma área reaproveitam o cache.
- **Onde:** `juridico/infra/ia.py` (`IaClaude`, `schema_para_api`).

### Por que o laço da IA roda no servidor do escritório (e não num agente hospedado)?
Sigilo profissional: o histórico de um agente hospedado fica guardado do lado do provedor até ser apagado. As etapas são
fixas pelas regras de negócio (triagem → coleta → análise → revisão), então o código decide o fluxo e a IA só escreve o
rascunho de uma etapa.

### Como testar IA sem gastar e sem rede?
- A IA é uma interface com três implementações: Claude, respostas gravadas e desligada.
- Os testes usam uma IA falsa e um cliente falso do SDK. Eles conferem o que o código garante em volta:
  - o que vai e o que não vai;
  - o verificador;
  - o status do caso;
  - a auditoria;
  - a recusa, o corte e o JSON quebrado.
- A chamada real liga só com a chave no `.env`.

### Por que o cliente recebe uma mensagem do advogado, e não a análise da IA? (módulo 4)
- **A regra:** a análise é um rascunho técnico PARA O ADVOGADO (regra 1), com riscos, fundamentos e afirmações
  internas.
- **O rascunho da mensagem:**
  - o sistema monta um texto em linguagem simples: a recomendação, os documentos que faltam e as perguntas;
  - os marcadores voltam aos nomes reais, porque o cliente lê os próprios dados;
  - o advogado edita e assina.
- **Garantias:**
  - enviar exige revisão aprovada (regra 2);
  - a mensagem vai cifrada, com o SHA-256 do que foi enviado;
  - o e-mail só avisa que há resposta no portal; o conteúdo jurídico não trafega por e-mail.
- **Conferir a fonte é ato do advogado da área**, assinado (quem, quando, o link oficial).
- **A edição guarda o original da IA:** a auditoria registra quais campos mudaram, sem o conteúdo.
- **A rota genérica de status não aprova nem envia:** esses passos registram a revisão. Antes, aprovar por ela deixava o
  caso sem revisão, e ele nunca podia ser enviado; o teste do fluxo pegou isso.
- **Onde:** `juridico/casos_de_uso/revisao.py`, `docs/modulos/04-revisao.md`.

---

## Plataforma

### "Só roda no Windows?"
- **Não mais.** Cofre, OCR e banco são interfaces com implementações trocáveis, escolhidas por variável de ambiente:

  | Peça | No Windows (padrão) | Fora do Windows (Linux, contêiner, nuvem) |
  |---|---|---|
  | Cofre | DPAPI | AES-256-GCM com chave mestra vinda do gerenciador de segredos/KMS (`JURIDICO_CHAVE_MESTRA`) |
  | OCR | `Windows.Media.Ocr` | Tesseract + pdftoppm |
  | Banco | SQLite local | PostgreSQL (`JURIDICO_BANCO_URL`) |

- **Por que começou no Windows:**
  - é um escritório pequeno, num computador só;
  - o DPAPI e o OCR do Windows vêm com o sistema: zero instalação e zero dependência;
  - a cópia do documento nunca fica em claro no disco.
- **Prova:** a integração contínua roda a MESMA suíte no Windows, no Linux (AES-GCM e Tesseract de verdade) e no
  PostgreSQL (`.github/workflows/ci.yml`).
- **Onde:** `juridico/infra/cofre.py`, `ocr.py`, `ocr_tesseract.py`, `config.banco_url`.

### "O porte para PostgreSQL foi testado ou só é 'portável'?"
- **Testado.** A suíte inteira roda num PostgreSQL 17 na integração contínua, com um schema por teste.
- **E achou dois problemas reais** que o SQLite escondia:
  - 12 tentativas de login simultâneas passavam do limite de 5;
  - 4 primeiros acessos simultâneos criavam 4 administradores.
- **Por quê:**
  - no SQLite toda escrita é `BEGIN IMMEDIATE`, uma de cada vez;
  - no PostgreSQL as transações correm em paralelo, e o "confere e depois grava" precisa de trava (`LOCK TABLE … IN
    SHARE ROW EXCLUSIVE MODE`, que conflita consigo mesmo e deixa a leitura livre).
- **Onde:** `juridico/infra/banco.py` (`serializar_escrita`).

### Por que SQLAlchemy Core com o esquema refletido, e migrações com SQL "congelado"?
- **SQL congelado:** o esquema é escrito UMA vez em SQL (`db/schema.sql`), legível por quem não programa em Python. A
  migração 0001 aplica uma cópia congelada dele.
- **Refletido:** as tabelas são lidas do próprio banco, e nenhuma coluna é repetida em Python.
- **Teste:** um teste confere que as migrações dão o mesmo banco que o `schema.sql`, com regras e dados fixos.
- **Sem ORM:** as transições de status, as condições de cada etapa e a auditoria são explícitas, na transação de quem
  chama.

### Por que JavaScript sem framework na tela?
- **Superfície mínima:** sem dependência de front-end, sem build e sem `innerHTML` (tudo por `textContent`). Não há
  XSS por construção.
- **CSP estrita:** só scripts do próprio site.
- **Limite:** escala pior que React para telas grandes. O plano previa Vite + React, que ficou para quando a tela
  crescer.

### Por que a apresentação antes da entrada é HTML estático, e o motion vem sem biblioteca? (20/12/2026)
- **O pedido:** uma apresentação com motion, aberta toda vez que o site abre, antes de entrar.
- **Texto no `index.html`, movimento em `apresentacao.js`:**
  - a página aparece antes do script;
  - o script só divide o texto que já existe em `<span>`, por `textContent`, e nunca monta HTML;
  - "Entrar" chama o mesmo `iniciar()` de sempre, e a apresentação sai da página.
- **Motion com CSS e a Web Animations API do navegador:** nenhuma dependência, nada externo, e a CSP não mudou.
  Com `prefers-reduced-motion`, tudo aparece parado, no estado final.
- **Fonte (trocada em 21/12/2026, a pedido: "fontes mais profissionais"):**
  - títulos e trechos de lei em **Literata**, uma serifa de leitura longa com tamanho óptico (o desenho muda entre o
    título grande e o texto do artigo);
  - texto corrido em **Hanken Grotesk**, uma sem serifa sóbria;
  - as duas são OFL 1.1, vêm do Google Fonts sem alteração, só o recorte latino, e ficam em `web_simples/fontes/` com
    a licença ao lado (110 kB e 35 kB). A CSP continua `font-src 'self'`: nada é baixado de fora;
  - ficaram de fora as serifas que todo site usa (Playfair, Lora, Fraunces, Cormorant) e as do Rêmora (Source Serif 4
    e Libre Franklin), para cada app ter a sua cara;
  - o servidor registra `font/woff2` (`mimetypes.add_type` em `juridico/api/app.py`): com `nosniff`, o tipo certo
    evita que algum navegador recuse o arquivo. Antes era a Sitka do Windows, que some em outro sistema.
- **Mais fluido (21/12/2026):**
  - a mesma curva de mola do Rêmora (`--ap-mola`, uma `linear()` amortecida) nas setas, no marcador das etapas, no
    calendário e no selo "verificada";
  - onde o navegador tem `animation-timeline: view()`, cada bloco surge preso à rolagem (sobe, ganha nitidez e
    opacidade); sem isso, continua o `IntersectionObserver` de antes;
  - a barra do topo escurece sobre as seções azuis (conferência e fecho) e volta clara no papel;
  - o relato fictício perdeu a barra só de um lado e ganhou uma borda inteira com fundo tingido.
- **Conteúdo só com fatos do projeto:**
  - as etapas e quem faz cada uma vêm da tabela `transicoes_status`;
  - o relato fictício passou pelo `pseudonimizar` de verdade;
  - a afirmação A13 é a resposta gravada do caso fictício de Tributário;
  - o texto do CTN, art. 174, é o do acervo do MCP "leis";
  - o calendário é a memória que `prazos.calcular` devolveu: CPC, intimação em 10/12/2026, 15 dias, vencimento em
    02/02/2027.

---

## Processo

### Como foi usada a IA para escrever o código?
- **Ferramenta:** Claude Code, como par de programação, em sessões curtas.
- **Divisão de papéis:**
  - os requisitos, as decisões de negócio e as respostas às perguntas foram do autor;
  - o código foi revisado com agentes de revisão de código e de segurança;
  - cada achado virou um teste (`tests/test_revisao_m0.py`).
- **O que sustenta o resultado é o que se verifica, não a ferramenta:**
  - testes (209, com cobertura mínima de 80% na integração);
  - gitleaks, Semgrep e Trivy;
  - a lista dos ataques comuns conferidos (`docs/verificacao_ataques_comuns.md`).
