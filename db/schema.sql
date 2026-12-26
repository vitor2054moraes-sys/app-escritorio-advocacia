-- ============================================================================================================
-- App de Advocacia — esquema do banco (RASCUNHO 2026-11-27-rascunho-1, para revisão)
--
-- Portável: roda igual no SQLite (o que temos neste computador) e no PostgreSQL (quando for para um servidor).
-- Por isso: ids TEXT (UUID gerado pela aplicação), datas TEXT em ISO-8601 UTC ('2026-11-27T21:00:00Z'), booleanos
-- INTEGER 0/1 com CHECK, dinheiro INTEGER em CENTAVOS, JSON em TEXT (validado pela aplicação). Sem tipos, gatilhos ou
-- funções de um banco só. O código usa SQLAlchemy + Alembic, e este arquivo é a referência que os testes conferem.
--
-- Regras de negócio que o BANCO garante (além do domínio):
-- * Nenhuma transição pula etapa: todo registro em historico_status tem (de, para) em transicoes_status (chave
--   estrangeira). A aplicação muda casos.status e grava o histórico NA MESMA transação.
-- * Envio ao cliente só com uma revisão: envios_cliente.revisao_id é obrigatório (o domínio confere que é 'aprovar').
-- * Dado pessoal cifrado pela aplicação (colunas *_cifrado); para achar um cliente pelo CPF/CNPJ usa-se o HMAC
--   (documento_hmac), nunca o número em claro. A IA só recebe texto pseudonimizado (tabela pseudonimos).
-- * Auditoria só cresce (append-only) e é encadeada por hash.
-- ============================================================================================================

-- ------------------------------------------------------------------ pessoas e acesso
CREATE TABLE usuarios (
    id              TEXT PRIMARY KEY,
    nome            TEXT NOT NULL,
    email           TEXT NOT NULL UNIQUE,
    papel           TEXT NOT NULL CHECK (papel IN ('admin', 'advogado', 'assistente', 'contador', 'cartorio')),
    oab_numero      TEXT,
    oab_uf          TEXT,
    senha_hash      TEXT NOT NULL,
    senha_definida_em TEXT NOT NULL,               -- a provisória vence SENHA_PROVISORIA_HORAS depois disto
    segundo_fator   INTEGER NOT NULL DEFAULT 0 CHECK (segundo_fator IN (0, 1)),   -- NÃO USADO: ver segundos_fatores
    trocar_senha    INTEGER NOT NULL DEFAULT 1 CHECK (trocar_senha IN (0, 1)),   -- senha provisória: troca no 1º login
    ativo           INTEGER NOT NULL DEFAULT 1 CHECK (ativo IN (0, 1)),
    criado_em       TEXT NOT NULL,
    CHECK (papel <> 'advogado' OR (oab_numero IS NOT NULL AND oab_uf IS NOT NULL))
);

-- sessões: dois segredos — o token no cookie e a chave de pedido no cabeçalho (cookie de 127.0.0.1 vale para
-- qualquer porta; a chave fica no sessionStorage, que é da origem com a porta). Aqui, só o SHA-256 dos dois.
CREATE TABLE sessoes (
    token_sha256    TEXT PRIMARY KEY,
    chave_sha256    TEXT NOT NULL,
    titular_tipo    TEXT NOT NULL CHECK (titular_tipo IN ('usuario', 'cliente')),
    titular_id      TEXT NOT NULL,
    criada_em       TEXT NOT NULL,
    ultimo_uso_em   TEXT NOT NULL,
    expira_em       TEXT NOT NULL,                 -- limite absoluto (a inatividade é conferida pelo ultimo_uso_em)
    encerrada_em    TEXT
);
CREATE INDEX sessoes_titular ON sessoes (titular_tipo, titular_id);

-- tentativas de entrar, pelo HMAC do e-mail (sem guardar o e-mail): o limite vale igual para conta que existe ou não
CREATE TABLE tentativas_login (
    chave_hmac      TEXT NOT NULL,
    em              TEXT NOT NULL
);
CREATE INDEX tentativas_chave ON tentativas_login (chave_hmac, em);

CREATE TABLE areas (
    codigo          TEXT PRIMARY KEY,              -- os códigos de docs/areas.json
    nome            TEXT NOT NULL,
    ativa           INTEGER NOT NULL DEFAULT 1 CHECK (ativa IN (0, 1))
);

-- sigilo por área: o advogado só vê casos das áreas dele (e os que forem atribuídos a ele)
CREATE TABLE advogado_areas (
    usuario_id      TEXT NOT NULL REFERENCES usuarios(id),
    area_codigo     TEXT NOT NULL REFERENCES areas(codigo),
    PRIMARY KEY (usuario_id, area_codigo)
);

CREATE TABLE clientes (
    id                  TEXT PRIMARY KEY,
    tipo                TEXT NOT NULL CHECK (tipo IN ('pf', 'pj')),
    nome_cifrado        TEXT NOT NULL,
    documento_hmac      TEXT NOT NULL UNIQUE,      -- HMAC do CPF/CNPJ (busca sem guardar o número em claro)
    documento_cifrado   TEXT NOT NULL,
    documento_final     TEXT NOT NULL,             -- só os 2 últimos dígitos, para a tela ("•••.•••.•••-12")
    email_cifrado       TEXT,
    telefone_cifrado    TEXT,
    senha_hash          TEXT,                      -- acesso ao portal do cliente
    criado_em           TEXT NOT NULL,
    anonimizado_em      TEXT,                      -- exclusão sob pedido (LGPD): dados trocados por marcas
    email_hmac TEXT,                               -- (migração 0002) busca do cliente pelo e-mail, sem o e-mail em claro
    identidade_conferida_em TEXT,                  -- (migração 0005) o escritório conferiu a identidade (o CPF do portal
    identidade_conferida_por TEXT REFERENCES usuarios(id)   --  é só declaração; o vínculo conta↔caso é do escritório)
);
CREATE UNIQUE INDEX clientes_email ON clientes (email_hmac);

-- (migração 0002) pedidos de redefinição de senha: token aleatório de uso único (só o SHA-256 aqui), vence em 30 min
CREATE TABLE redefinicoes_senha (
    token_sha256    TEXT PRIMARY KEY,
    titular_tipo    TEXT NOT NULL CHECK (titular_tipo IN ('usuario', 'cliente')),
    titular_id      TEXT NOT NULL,
    criada_em       TEXT NOT NULL,
    expira_em       TEXT NOT NULL,
    usada_em        TEXT
);
CREATE INDEX redefinicoes_titular ON redefinicoes_senha (titular_tipo, titular_id);

-- (migração 0003) segundo fator, OBRIGATÓRIO para toda conta (equipe e cliente): TOTP de 6 dígitos (RFC 6238).
-- A semente fica cifrada (DPAPI); `ultimo_passo` impede reusar um código; `confirmado_em` NULL = cadastro em andamento.
CREATE TABLE segundos_fatores (
    titular_tipo    TEXT NOT NULL CHECK (titular_tipo IN ('usuario', 'cliente')),
    titular_id      TEXT NOT NULL,
    segredo_cifrado TEXT NOT NULL,
    ultimo_passo    INTEGER,
    criado_em       TEXT NOT NULL,
    confirmado_em   TEXT,
    falhas          INTEGER NOT NULL DEFAULT 0,    -- (migração 0004) códigos errados seguidos; 10 = TOTP bloqueado
    PRIMARY KEY (titular_tipo, titular_id)
);
-- (migração 0004) cadastro do cliente à espera da confirmação pelo e-mail (a conta só nasce depois do link).
-- Dados cifrados (DPAPI); apagado ao confirmar ou ao vencer.
CREATE TABLE cadastros_pendentes (
    token_sha256    TEXT PRIMARY KEY,
    dados_cifrados  TEXT NOT NULL,
    senha_hash      TEXT NOT NULL,
    criado_em       TEXT NOT NULL,
    expira_em       TEXT NOT NULL
);
-- códigos de recuperação (perdeu o celular): 120 bits cada, uso único; aqui só o HMAC
CREATE TABLE codigos_recuperacao (
    codigo_hmac     TEXT PRIMARY KEY,
    titular_tipo    TEXT NOT NULL CHECK (titular_tipo IN ('usuario', 'cliente')),
    titular_id      TEXT NOT NULL,
    criado_em       TEXT NOT NULL,
    usado_em        TEXT
);
CREATE INDEX codigos_recuperacao_titular ON codigos_recuperacao (titular_tipo, titular_id);
-- login em duas etapas: senha certa → desafio (5 min, 5 tentativas, uso único) → código → sessão
CREATE TABLE desafios_login (
    token_sha256    TEXT PRIMARY KEY,
    titular_tipo    TEXT NOT NULL CHECK (titular_tipo IN ('usuario', 'cliente')),
    titular_id      TEXT NOT NULL,
    criado_em       TEXT NOT NULL,
    expira_em       TEXT NOT NULL,
    tentativas      INTEGER NOT NULL DEFAULT 0,
    usado_em        TEXT
);

-- LGPD: consentimento por finalidade, com a versão do termo (art. 7º, I e art. 8º)
CREATE TABLE consentimentos (
    id              TEXT PRIMARY KEY,
    cliente_id      TEXT NOT NULL REFERENCES clientes(id),
    finalidade      TEXT NOT NULL CHECK (finalidade IN ('atendimento_juridico', 'analise_por_ia', 'comunicacao')),
    versao_termo    TEXT NOT NULL,
    aceito_em       TEXT NOT NULL,
    revogado_em     TEXT
);

-- LGPD: pedidos do titular (art. 18) — acesso, correção, exclusão, portabilidade, revogação, bloqueio e
-- compartilhamento (os dois últimos na migração 0014)
CREATE TABLE pedidos_titular (
    id              TEXT PRIMARY KEY,
    cliente_id      TEXT NOT NULL REFERENCES clientes(id),
    tipo            TEXT NOT NULL CHECK (tipo IN ('acesso', 'correcao', 'exclusao', 'portabilidade', 'revogacao',
                                                  'bloqueio', 'compartilhamento')),
    recebido_em     TEXT NOT NULL,
    responder_ate   TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'aberto' CHECK (status IN ('aberto', 'atendido', 'negado_com_motivo')),
    motivo          TEXT,                          -- ex.: guarda obrigatória por lei ou para defesa em processo
    concluido_em    TEXT,
    detalhe_cifrado TEXT                           -- (migração 0003) o que o titular escreveu no pedido
);

-- ------------------------------------------------------------------ o fluxo do caso
CREATE TABLE status_caso (
    codigo          TEXT PRIMARY KEY,
    nome            TEXT NOT NULL,
    fase            TEXT NOT NULL CHECK (fase IN ('entrada', 'coleta', 'analise', 'revisao', 'execucao', 'fim')),
    ordem           INTEGER NOT NULL UNIQUE,
    terminal        INTEGER NOT NULL DEFAULT 0 CHECK (terminal IN (0, 1))
);

-- as ÚNICAS mudanças de status permitidas; quem pode fazer e se exige motivo
CREATE TABLE transicoes_status (
    de              TEXT NOT NULL REFERENCES status_caso(codigo),
    para            TEXT NOT NULL REFERENCES status_caso(codigo),
    quem            TEXT NOT NULL,                 -- papéis separados por vírgula: 'sistema', 'cliente', 'advogado'…
    exige_motivo    INTEGER NOT NULL DEFAULT 0 CHECK (exige_motivo IN (0, 1)),
    descricao       TEXT NOT NULL,
    PRIMARY KEY (de, para),
    CHECK (de <> para)
);

CREATE TABLE casos (
    id                  TEXT PRIMARY KEY,
    numero_interno      TEXT NOT NULL UNIQUE,      -- ex.: 2026-000123 (nunca o CPF)
    cliente_id          TEXT NOT NULL REFERENCES clientes(id),
    area_codigo         TEXT REFERENCES areas(codigo),
    area_confianca      TEXT CHECK (area_confianca IN ('alta', 'media', 'baixa')),
    status              TEXT NOT NULL DEFAULT 'rascunho' REFERENCES status_caso(codigo),
    urgencia            TEXT NOT NULL DEFAULT 'nenhuma' CHECK (urgencia IN ('nenhuma', 'atencao', 'urgente')),
    motivos_urgencia    TEXT,                      -- JSON: ["prisao", "prazo_menor_5_dias", ...]
    advogado_id         TEXT REFERENCES usuarios(id),
    motivo_encerramento TEXT CHECK (motivo_encerramento IN ('concluido', 'desistencia_cliente', 'fora_de_escopo',
                                    'pedido_ilicito', 'conflito_de_interesses', 'recusado_pelo_advogado')),
    criado_em           TEXT NOT NULL,
    atualizado_em       TEXT NOT NULL,
    pseudonimizacao_conferida_em  TEXT,                     -- (migração 0006) o advogado leu o relato com marcadores
    pseudonimizacao_conferida_por TEXT REFERENCES usuarios(id),  --  (o módulo 3 só manda à IA com isto)
    servico_codigo      TEXT                       -- (migração 0007) serviço escolhido no painel (docs/servicos.json)
);
CREATE INDEX casos_fila ON casos (area_codigo, status, urgencia);

CREATE TABLE historico_status (
    id              TEXT PRIMARY KEY,
    caso_id         TEXT NOT NULL REFERENCES casos(id),
    ordem           INTEGER NOT NULL,              -- 1, 2, 3… por caso (a hora em segundos não basta para ordenar)
    de              TEXT NOT NULL,
    para            TEXT NOT NULL,
    por_tipo        TEXT NOT NULL CHECK (por_tipo IN ('sistema', 'ia', 'cliente', 'usuario')),
    por_usuario_id  TEXT REFERENCES usuarios(id),
    motivo          TEXT,
    em              TEXT NOT NULL,
    FOREIGN KEY (de, para) REFERENCES transicoes_status (de, para),
    UNIQUE (caso_id, ordem)                        -- duas mudanças simultâneas no mesmo caso: uma falha
);

-- mudança de área (inclusive a regra do módulo patrimonial: dívida ou processo achado → defesa_processual)
CREATE TABLE historico_area (
    id              TEXT PRIMARY KEY,
    caso_id         TEXT NOT NULL REFERENCES casos(id),
    de_area         TEXT REFERENCES areas(codigo),
    para_area       TEXT NOT NULL REFERENCES areas(codigo),
    motivo          TEXT NOT NULL CHECK (motivo IN ('triagem', 'correcao_do_advogado', 'patrimonial_divida_ou_processo')),
    evidencia       TEXT,                          -- ex.: id da certidão positiva ou do processo no DataJud
    em              TEXT NOT NULL,
    nota_cifrada    TEXT,                          -- (migração 0006) o motivo escrito por quem definiu a área
    por_usuario_id  TEXT REFERENCES usuarios(id)   -- (migração 0006) quem definiu
);

-- ------------------------------------------------------------------ relato, pseudônimos e documentos
CREATE TABLE relatos (
    id                      TEXT PRIMARY KEY,
    caso_id                 TEXT NOT NULL REFERENCES casos(id),
    texto_cifrado           TEXT NOT NULL,         -- o que o cliente escreveu
    texto_pseudonimizado    TEXT NOT NULL,         -- o que a IA pode ler
    criado_em               TEXT NOT NULL
);

-- marcador → valor real (cifrado); só a aplicação troca de volta, na tela do advogado
CREATE TABLE pseudonimos (
    caso_id         TEXT NOT NULL REFERENCES casos(id),
    marcador        TEXT NOT NULL,                 -- [PESSOA_1], [CPF_1], [PROCESSO_1]…
    tipo            TEXT NOT NULL CHECK (tipo IN ('pessoa', 'empresa', 'cpf', 'cnpj', 'endereco', 'telefone', 'email',
                                                  'processo', 'placa', 'conta_bancaria', 'outro')),
    valor_cifrado   TEXT NOT NULL,
    PRIMARY KEY (caso_id, marcador)
);

-- (migração 0005, módulo 1) o que o classificador da triagem achou: só códigos e palavras do catálogo, sem dado pessoal
CREATE TABLE triagens (
    caso_id                 TEXT PRIMARY KEY REFERENCES casos(id),
    versao_catalogo         TEXT NOT NULL,
    area_sugerida_cliente   TEXT REFERENCES areas(codigo),
    confianca_motivo        TEXT NOT NULL,
    ranking_json            TEXT NOT NULL,         -- cifrado: [{"area": "penal", "palavras": ["preso", ...]}]
    urgencia_json           TEXT NOT NULL,         -- cifrado: {"nivel", "motivos", "conferir_data", "explicacao"}
    envolvidos_json         TEXT NOT NULL,         -- só quantos e de que tipo (os nomes ficam cifrados em `pseudonimos`)
    criado_em               TEXT NOT NULL,
    nao_achados_cifrado     TEXT,                  -- (migração 0006) nomes listados que não apareceram no relato
    area_classificada       TEXT,                  -- (migração 0007) a área que o classificador apontou
    area_classificada_confianca TEXT               --  e a confiança dele (para comparar com o serviço escolhido)
);

CREATE TABLE documentos_exigidos (
    id              TEXT PRIMARY KEY,
    caso_id         TEXT NOT NULL REFERENCES casos(id),
    codigo          TEXT NOT NULL,                 -- código do catálogo de docs/areas.json
    obrigatorio     INTEGER NOT NULL CHECK (obrigatorio IN (0, 1)),
    origem          TEXT NOT NULL CHECK (origem IN ('area', 'condicional', 'ia', 'advogado')),
    status          TEXT NOT NULL DEFAULT 'pendente'
                    CHECK (status IN ('pendente', 'recebido', 'em_ocr', 'validado', 'recusado', 'dispensado')),
    motivo          TEXT,                          -- por que foi recusado ou dispensado
    atualizado_em   TEXT NOT NULL,
    conferido_por   TEXT REFERENCES usuarios(id),  -- (migração 0007) quem validou, recusou ou dispensou
    conferido_em    TEXT,
    UNIQUE (caso_id, codigo)
);

CREATE TABLE documentos (
    id                      TEXT PRIMARY KEY,
    caso_id                 TEXT NOT NULL REFERENCES casos(id),
    exigido_id              TEXT REFERENCES documentos_exigidos(id),
    nome_arquivo_cifrado    TEXT NOT NULL,
    tipo_mime               TEXT NOT NULL,
    tamanho_bytes           INTEGER NOT NULL,
    sha256                  TEXT NOT NULL,         -- do arquivo original (integridade)
    chave_armazenamento     TEXT NOT NULL UNIQUE,  -- nome opaco no armazenamento cifrado (nunca o nome original)
    versao_chave            TEXT NOT NULL,         -- qual chave cifrou (para trocar a chave depois)
    ocr_status              TEXT NOT NULL DEFAULT 'nao_precisa'
                            CHECK (ocr_status IN ('nao_precisa', 'pendente', 'feito', 'falhou')),
    texto_extraido_cifrado  TEXT,
    enviado_por_tipo        TEXT NOT NULL CHECK (enviado_por_tipo IN ('cliente', 'usuario')),
    enviado_em              TEXT NOT NULL,
    apagado_em              TEXT,
    identificado_codigo     TEXT,                  -- (migração 0007) o tipo que o OCR identificou (palpite)
    identificado_confianca  TEXT CHECK (identificado_confianca IN ('alta', 'media')),
    documento_confere       TEXT CHECK (documento_confere IN ('confere', 'nao_confere', 'nao_achado', 'nao_se_aplica')),
    ocr_paginas             INTEGER                -- quantas páginas o OCR leu
);
CREATE INDEX documentos_do_caso ON documentos (caso_id, apagado_em);

-- ------------------------------------------------------------------ análise da IA, fontes e revisão
CREATE TABLE analises (
    id                  TEXT PRIMARY KEY,
    caso_id             TEXT NOT NULL REFERENCES casos(id),
    versao              INTEGER NOT NULL,
    modelo              TEXT NOT NULL,             -- ex.: claude-opus-5-5
    modelo_resposta     TEXT NOT NULL,             -- versão de docs/modelo_resposta.json
    resposta_json       TEXT,                      -- a resposta, já pseudonimizada
    schema_valido       INTEGER NOT NULL DEFAULT 0 CHECK (schema_valido IN (0, 1)),
    afirmacoes_pendentes INTEGER NOT NULL DEFAULT 0,
    tokens_entrada      INTEGER,
    tokens_saida        INTEGER,
    iniciada_em         TEXT NOT NULL,
    concluida_em        TEXT,
    erro                TEXT,
    UNIQUE (caso_id, versao)
);

CREATE TABLE afirmacoes (
    id              TEXT PRIMARY KEY,
    analise_id      TEXT NOT NULL REFERENCES analises(id),
    codigo          TEXT NOT NULL,                 -- A1, A2… (o id dentro da resposta)
    texto           TEXT NOT NULL,
    fonte_id        TEXT,                          -- id de docs/fontes.json
    artigo          TEXT,
    trecho_citado   TEXT,
    verificacao     TEXT NOT NULL DEFAULT 'pendente' CHECK (verificacao IN ('verificada', 'pendente', 'divergente')),
    verificada_por  TEXT CHECK (verificada_por IN ('mcp_leis', 'base_advocacia_aberta', 'datajud', 'advogado')),
    url_oficial     TEXT,
    verificada_em   TEXT,
    motivo_pendencia TEXT,                         -- (migração 0009) por que ficou pendente (verificador de fontes)
    conferida_por_usuario_id TEXT REFERENCES usuarios(id),   -- (migração 0010) o advogado que conferiu a fonte
    UNIQUE (analise_id, codigo),
    CHECK (verificacao <> 'verificada' OR (fonte_id IS NOT NULL AND artigo IS NOT NULL AND verificada_por IS NOT NULL))
);

CREATE TABLE revisoes (
    id              TEXT PRIMARY KEY,
    caso_id         TEXT NOT NULL REFERENCES casos(id),
    analise_id      TEXT NOT NULL REFERENCES analises(id),
    advogado_id     TEXT NOT NULL REFERENCES usuarios(id),
    decisao         TEXT NOT NULL CHECK (decisao IN ('aprovar', 'corrigir', 'recusar')),
    comentario      TEXT,
    json_editado    TEXT,                          -- o JSON depois da edição do advogado (o que vale)
    em              TEXT NOT NULL,
    CHECK (decisao = 'aprovar' OR comentario IS NOT NULL)
);

-- nada vai ao cliente sem uma revisão (o domínio confere que ela é 'aprovar' e que não há afirmação pendente)
CREATE TABLE envios_cliente (
    id              TEXT PRIMARY KEY,
    caso_id         TEXT NOT NULL REFERENCES casos(id),
    revisao_id      TEXT NOT NULL REFERENCES revisoes(id),
    canal           TEXT NOT NULL CHECK (canal IN ('portal', 'email')),
    conteudo_sha256 TEXT NOT NULL,                 -- o que exatamente foi enviado
    enviado_por     TEXT NOT NULL REFERENCES usuarios(id),
    enviado_em      TEXT NOT NULL,
    mensagem_cifrada TEXT                          -- (migração 0010) a mensagem do advogado ao cliente, cifrada
);

-- ------------------------------------------------------------------ prazos, cálculos e execução
-- (migração 0011, sessão 13 — módulo 5) a entrada e a memória ficam cifradas; o vencimento, em claro
CREATE TABLE prazos (
    id                  TEXT PRIMARY KEY,
    caso_id             TEXT NOT NULL REFERENCES casos(id),
    rito                TEXT NOT NULL CHECK (rito IN ('cpc', 'juizado', 'clt', 'cpp')),
    evento              TEXT NOT NULL CHECK (evento IN ('diario', 'portal', 'ato')),
    dias                INTEGER NOT NULL CHECK (dias > 0),
    vencimento          TEXT NOT NULL,             -- em claro: a lista dos vencimentos (urgência) não abre o cofre
    resultado_cifrado   TEXT NOT NULL,             -- a entrada, a memória dia a dia e os alertas (cofre)
    calculado_por       TEXT NOT NULL REFERENCES usuarios(id),
    calculado_em        TEXT NOT NULL,
    cumprido_em         TEXT,                      -- (migração 0016) sai da agenda
    cumprido_por        TEXT REFERENCES usuarios(id),
    responsavel_id      TEXT REFERENCES usuarios(id),   -- (migração 0017) NULL = o advogado do caso
    interno_em          TEXT                       -- (migração 0017) a data que o escritório se impõe, antes da fatal
);
CREATE INDEX prazos_vencimento ON prazos (vencimento);
CREATE INDEX prazos_caso ON prazos (caso_id);

CREATE TABLE calculos (
    id                  TEXT PRIMARY KEY,
    caso_id             TEXT NOT NULL REFERENCES casos(id),
    regime              TEXT NOT NULL CHECK (regime IN ('civel', 'trabalhista', 'fazenda', 'tributario')),
    resultado_cifrado   TEXT NOT NULL,             -- valores, datas, memória mês a mês e alertas (cofre)
    calculado_por       TEXT NOT NULL REFERENCES usuarios(id),
    calculado_em        TEXT NOT NULL
);
CREATE INDEX calculos_caso ON calculos (caso_id);

CREATE TABLE tarefas (
    id              TEXT PRIMARY KEY,
    caso_id         TEXT NOT NULL REFERENCES casos(id),
    titulo          TEXT NOT NULL,
    responsavel     TEXT NOT NULL CHECK (responsavel IN ('advogado', 'assistente', 'contador', 'cartorio', 'cliente')),
    responsavel_id  TEXT REFERENCES usuarios(id),
    prazo_id        TEXT REFERENCES prazos(id),
    status          TEXT NOT NULL DEFAULT 'aberta' CHECK (status IN ('aberta', 'em_andamento', 'concluida', 'cancelada')),
    vence_em        TEXT,
    criada_em       TEXT NOT NULL,
    concluida_em    TEXT
);

-- Fontes públicas guardadas (o pedido só leva o ano ou o código da série — autorização do usuário, 08/12/2026)
CREATE TABLE feriados (
    data        TEXT PRIMARY KEY,                  -- AAAA-MM-DD
    nome        TEXT NOT NULL,
    ano         INTEGER NOT NULL
);
CREATE TABLE feriados_anos (
    ano         INTEGER PRIMARY KEY,
    fonte       TEXT NOT NULL,
    obtido_em   TEXT NOT NULL
);
CREATE TABLE indices_mensais (
    serie       INTEGER NOT NULL,                  -- código do SGS do Banco Central
    mes         TEXT NOT NULL,                     -- AAAA-MM
    valor       TEXT NOT NULL,                     -- variação do mês em %, como o Banco Central publica
    obtido_em   TEXT NOT NULL,
    PRIMARY KEY (serie, mes)
);
CREATE TABLE indices_consultas (
    serie           INTEGER PRIMARY KEY,
    consultado_em   TEXT NOT NULL
);

CREATE TABLE honorarios (
    id              TEXT PRIMARY KEY,
    caso_id         TEXT NOT NULL REFERENCES casos(id),
    valor_centavos  INTEGER NOT NULL CHECK (valor_centavos > 0),
    descricao       TEXT NOT NULL,
    nfse_status     TEXT NOT NULL DEFAULT 'rascunho' CHECK (nfse_status IN ('rascunho', 'emitida', 'cancelada', 'erro')),
    nfse_numero     TEXT,
    municipio_ibge  TEXT,
    emitida_em      TEXT,
    xml_sha256      TEXT
);

-- ------------------------------------------------------------------ monitoramento
-- sessão 19 (migração 0015): a certidão do caso (validade digitada pela equipe; "de quem é" cifrado)
CREATE TABLE certidoes (
    id              TEXT PRIMARY KEY,
    caso_id         TEXT NOT NULL REFERENCES casos(id),
    fonte_id        TEXT NOT NULL,                 -- id de docs/fontes.json do tipo "certidao" (conferido no código)
    resultado       TEXT NOT NULL CHECK (resultado IN ('negativa', 'positiva', 'positiva_com_efeito_de_negativa')),
    emitida_em      TEXT NOT NULL,                 -- AAAA-MM-DD, digitada pela equipe
    valida_ate      TEXT NOT NULL,                 -- AAAA-MM-DD, digitada pela equipe (a que vem na certidão)
    sobre_cifrado   TEXT,                          -- de quem é (ex.: "vendedor do imóvel"), opcional (cofre)
    alertada_em     TEXT,                          -- quando saiu o alerta de vencimento (NULL = ainda não saiu)
    ativa           INTEGER NOT NULL DEFAULT 1 CHECK (ativa IN (0, 1)),   -- 0 = trocada por outra ou sem uso
    criado_por      TEXT NOT NULL REFERENCES usuarios(id),
    criado_em       TEXT NOT NULL
);
CREATE INDEX certidoes_caso ON certidoes (caso_id);
CREATE INDEX certidoes_vencendo ON certidoes (ativa, alertada_em, valida_ate);

-- sessão 19 (migração 0015) — leis_vigiadas: cada artigo de lei citado na análise de algum caso aberto, lido de
-- novo toda semana no MCP "leis".
-- Uma linha por (fonte, artigo), não por caso: o mesmo artigo citado em dez casos é lido uma vez. Lei é dado público.
CREATE TABLE leis_vigiadas (
    id                  TEXT PRIMARY KEY,
    fonte_id            TEXT NOT NULL,             -- id de docs/fontes.json
    artigo              TEXT NOT NULL,             -- como a análise citou ("art. 26, I")
    situacao            TEXT NOT NULL DEFAULT 'aguardando'
                        CHECK (situacao IN ('aguardando', 'confere', 'problema', 'nao_conferivel', 'falhou')),
    motivo              TEXT,                      -- o problema que a conferência achou (revogado, vetado, não existe)
    impressao           TEXT,                      -- sha256 do texto lido (a redação mudou = a impressão mudou)
    acervo              TEXT,                      -- commit do acervo do leis-mcp na última leitura
    capturada_em        TEXT,                      -- data da captura do texto, segundo o leis-mcp
    proxima_em          TEXT NOT NULL,
    consulta_pedida_em  TEXT,                      -- na fila desde (NULL = nenhuma leitura pendente)
    ultima_em           TEXT,
    erro                TEXT,
    criado_em           TEXT NOT NULL,
    UNIQUE (fonte_id, artigo)
);
CREATE INDEX leis_vigiadas_proxima ON leis_vigiadas (proxima_em);

-- sessão 15 (migração 0012): o número e o resultado CIFRADOS; em claro só o tribunal, a situação e as datas
CREATE TABLE monitoramentos (
    id                  TEXT PRIMARY KEY,
    caso_id             TEXT NOT NULL REFERENCES casos(id),
    tipo                TEXT NOT NULL CHECK (tipo IN ('certidao', 'lei', 'processo')),
    alvo_cifrado        TEXT NOT NULL,             -- o número CNJ, a URN da norma ou o id da certidão (cofre)
    tribunal            TEXT,                      -- processo: o tribunal na API do DataJud (ex.: tjsp, trf4, trt9)
    a_cada_dias         INTEGER NOT NULL CHECK (a_cada_dias > 0),
    proxima_em          TEXT NOT NULL,
    consulta_pedida_em  TEXT,                      -- na fila desde (NULL = nenhuma consulta pendente)
    ultima_em           TEXT,
    situacao            TEXT NOT NULL DEFAULT 'aguardando'
                        CHECK (situacao IN ('aguardando', 'encontrado', 'nao_encontrado', 'sigiloso', 'falhou')),
    resultado_cifrado   TEXT,                      -- o resumo e os últimos andamentos (cofre)
    resultado_em        TEXT,                      -- quando o resultado guardado foi obtido
    erro                TEXT,                      -- a última falha (sem o número)
    ativo               INTEGER NOT NULL DEFAULT 1 CHECK (ativo IN (0, 1)),
    criado_por          TEXT NOT NULL REFERENCES usuarios(id),
    criado_em           TEXT NOT NULL
);
CREATE INDEX monitoramentos_caso ON monitoramentos (caso_id);
CREATE INDEX monitoramentos_proxima ON monitoramentos (ativo, proxima_em);

CREATE TABLE alertas (
    id              TEXT PRIMARY KEY,
    caso_id         TEXT NOT NULL REFERENCES casos(id),
    origem_id       TEXT REFERENCES monitoramentos(id),
    tipo            TEXT NOT NULL CHECK (tipo IN ('processo_andamento', 'certidao', 'lei')),
    mensagem        TEXT NOT NULL,                 -- sem o número do processo nem o texto do andamento
    gravidade       TEXT NOT NULL CHECK (gravidade IN ('baixa', 'media', 'alta')),
    criado_em       TEXT NOT NULL,
    visto_em        TEXT,
    visto_por       TEXT REFERENCES usuarios(id),
    certidao_id     TEXT REFERENCES certidoes(id),       -- (migração 0015) a certidão que vence
    lei_id          TEXT REFERENCES leis_vigiadas(id)    -- (migração 0015) o artigo de lei que mudou
);
CREATE INDEX alertas_caso ON alertas (caso_id, visto_em);

-- ------------------------------------------------------------------ intimações do DJEN (migração 0016, sessão 27)
-- oabs_vigiadas: o advogado liga o acompanhamento da própria OAB. Número de OAB é dado público da profissão: em claro.
CREATE TABLE oabs_vigiadas (
    id                  TEXT PRIMARY KEY,
    usuario_id          TEXT NOT NULL UNIQUE REFERENCES usuarios(id),
    numero              TEXT NOT NULL,
    uf                  TEXT NOT NULL,
    ativa               INTEGER NOT NULL DEFAULT 1 CHECK (ativa IN (0, 1)),
    lida_ate            TEXT,                      -- AAAA-MM-DD: o último dia do Diário lido sem buraco
    proxima_em          TEXT NOT NULL,
    consulta_pedida_em  TEXT,                      -- na fila desde (NULL = nenhuma consulta pendente)
    ultima_em           TEXT,
    incompleta          INTEGER NOT NULL DEFAULT 0 CHECK (incompleta IN (0, 1)),   -- a última leitura deixou parte de fora
    erro                TEXT,
    criado_em           TEXT NOT NULL
);
CREATE INDEX oabs_vigiadas_proxima ON oabs_vigiadas (ativa, proxima_em);

-- intimacoes: uma linha por comunicação do DJEN, mesmo que dois advogados do escritório a recebam (intimacoes_destinos).
-- Em claro só o tribunal, a data e o que a equipe fez; o número do processo e o texto ficam CIFRADOS (cofre).
CREATE TABLE intimacoes (
    id                  TEXT PRIMARY KEY,
    djen_id             TEXT NOT NULL UNIQUE,      -- o número da comunicação no DJEN (não repete)
    tribunal            TEXT NOT NULL,
    disponibilizada_em  TEXT NOT NULL,             -- AAAA-MM-DD
    conteudo_cifrado    TEXT NOT NULL,             -- processo, tipo, órgão, classe, texto e link (cofre)
    cancelada           INTEGER NOT NULL DEFAULT 0 CHECK (cancelada IN (0, 1)),    -- o tribunal cancelou a comunicação
    caso_id             TEXT REFERENCES casos(id), -- NULL = ainda não ligada a um caso
    situacao            TEXT NOT NULL DEFAULT 'nova' CHECK (situacao IN ('nova', 'com_prazo', 'sem_prazo')),
    prazo_id            TEXT REFERENCES prazos(id),
    tratada_por         TEXT REFERENCES usuarios(id),
    tratada_em          TEXT,
    recebida_em         TEXT NOT NULL,
    CHECK ((situacao = 'com_prazo') = (prazo_id IS NOT NULL))
);
CREATE INDEX intimacoes_situacao ON intimacoes (situacao, disponibilizada_em);
CREATE INDEX intimacoes_caso ON intimacoes (caso_id);

CREATE TABLE intimacoes_destinos (
    intimacao_id        TEXT NOT NULL REFERENCES intimacoes(id),
    usuario_id          TEXT NOT NULL REFERENCES usuarios(id),
    PRIMARY KEY (intimacao_id, usuario_id)
);
CREATE INDEX intimacoes_destinos_usuario ON intimacoes_destinos (usuario_id);

-- fila de tarefas assíncronas no próprio banco (análise, OCR, monitoramento, NFS-e) — sem servidor de fila
CREATE TABLE fila (
    id              TEXT PRIMARY KEY,
    tipo            TEXT NOT NULL CHECK (tipo IN ('analise', 'ocr', 'monitoramento', 'nfse', 'verificar_fontes', 'intimacoes')),
    caso_id         TEXT REFERENCES casos(id),
    carga_json      TEXT NOT NULL,                 -- sem dado pessoal em claro
    status          TEXT NOT NULL DEFAULT 'pendente' CHECK (status IN ('pendente', 'rodando', 'feita', 'falhou')),
    tentativas      INTEGER NOT NULL DEFAULT 0,
    rodar_depois_de TEXT NOT NULL,
    erro            TEXT,
    criado_em       TEXT NOT NULL
);
CREATE INDEX fila_proximas ON fila (status, rodar_depois_de);

-- ------------------------------------------------------------------ auditoria e registro de acesso
-- toda ação da IA, do advogado, do cliente e do sistema; sem dado pessoal em texto aberto; encadeada por hash
CREATE TABLE auditoria (
    seq             INTEGER PRIMARY KEY,           -- a aplicação numera em sequência (sem buraco)
    em              TEXT NOT NULL,
    ator_tipo       TEXT NOT NULL CHECK (ator_tipo IN ('ia', 'usuario', 'cliente', 'sistema')),
    ator_id         TEXT,
    acao            TEXT NOT NULL,                 -- ex.: 'caso.status', 'analise.concluida', 'documento.baixado'
    caso_id         TEXT,
    detalhe_json    TEXT,
    hash_anterior   TEXT NOT NULL,
    hash            TEXT NOT NULL UNIQUE
);

-- LGPD/sigilo: quem abriu o quê (inclusive leitura)
-- (migração 0008) o que é EXEMPLO de demonstração no site real: os ids criados pelos exemplos (para apagar depois)
CREATE TABLE dados_exemplo (
    tabela      TEXT NOT NULL CHECK (tabela IN ('usuarios', 'clientes', 'casos')),
    id          TEXT NOT NULL,
    criado_em   TEXT NOT NULL,
    PRIMARY KEY (tabela, id)
);

CREATE TABLE acessos (
    id              TEXT PRIMARY KEY,
    usuario_tipo    TEXT NOT NULL CHECK (usuario_tipo IN ('usuario', 'cliente')),
    usuario_id      TEXT NOT NULL,
    caso_id         TEXT REFERENCES casos(id),
    recurso         TEXT NOT NULL,
    acao            TEXT NOT NULL CHECK (acao IN ('ver', 'baixar', 'editar', 'exportar')),
    em              TEXT NOT NULL
);
CREATE INDEX acessos_caso ON acessos (caso_id, em);

-- ============================================================================================================
-- Dados fixos: status e transições (o resto — áreas, usuários — entra pela aplicação)
-- ============================================================================================================
INSERT INTO status_caso (codigo, nome, fase, ordem, terminal) VALUES
    ('rascunho',              'Rascunho do cliente',             'entrada',  1, 0),
    ('triagem',               'Em triagem',                      'entrada',  2, 0),
    ('aguardando_documentos', 'Aguardando documentos',           'coleta',   3, 0),
    ('documentos_completos',  'Documentos completos',            'coleta',   4, 0),
    ('em_analise',            'Em análise pela IA',              'analise',  5, 0),
    ('pendente',              'Pendente (fonte sem verificação)', 'analise', 6, 0),
    ('analise_concluida',     'Análise concluída',               'analise',  7, 0),
    ('em_revisao',            'Em revisão pelo advogado',        'revisao',  8, 0),
    ('correcao_solicitada',   'Correção solicitada',             'revisao',  9, 0),
    ('aprovado',              'Aprovado pelo advogado',          'revisao', 10, 0),
    ('recusado',              'Recusado',                        'revisao', 11, 0),
    ('enviado_cliente',       'Enviado ao cliente',              'execucao', 12, 0),
    ('em_execucao',           'Em execução',                     'execucao', 13, 0),
    ('monitoramento',         'Em monitoramento',                'execucao', 14, 0),
    ('encerrado',             'Encerrado',                       'fim',     15, 1);

INSERT INTO transicoes_status (de, para, quem, exige_motivo, descricao) VALUES
    ('rascunho',              'triagem',               'cliente,usuario',  0, 'Relato enviado.'),
    ('rascunho',              'encerrado',             'cliente,usuario',  1, 'Desistência antes de enviar.'),
    ('triagem',               'aguardando_documentos', 'sistema',          0, 'Área classificada e checklist gerado.'),
    ('triagem',               'encerrado',             'advogado',         1, 'Fora de escopo, pedido ilícito ou conflito de interesses.'),
    ('aguardando_documentos', 'documentos_completos',  'sistema',          0, 'Todos os documentos obrigatórios validados.'),
    ('aguardando_documentos', 'encerrado',             'cliente,advogado', 1, 'Desistência ou abandono.'),
    ('documentos_completos',  'aguardando_documentos', 'advogado',         1, 'Documento recusado ou ilegível.'),
    ('documentos_completos',  'em_analise',            'sistema',          0, 'Entrou na fila de análise.'),
    ('em_analise',            'analise_concluida',     'sistema',          0, 'Toda afirmação com fonte verificada — ou o pedido recusado pela IA, com o motivo.'),
    ('em_analise',            'pendente',              'sistema',          0, 'Há afirmação sem fonte verificada.'),
    ('em_analise',            'aguardando_documentos', 'sistema',          1, 'A IA pediu documento ou o caso mudou de área (patrimonial → defesa processual).'),
    ('pendente',              'em_analise',            'sistema,advogado', 0, 'Nova análise depois de completar as fontes.'),
    ('pendente',              'em_revisao',            'advogado',         1, 'O advogado assume a conferência das fontes na revisão.'),
    ('analise_concluida',     'em_revisao',            'sistema',          0, 'Entrou na fila do advogado da área.'),
    ('em_revisao',            'aprovado',              'advogado',         0, 'Aprovado (sem afirmação pendente — regra do domínio).'),
    ('em_revisao',            'correcao_solicitada',   'advogado',         1, 'Volta para a IA com as notas do advogado.'),
    ('em_revisao',            'recusado',              'advogado',         1, 'O escritório não vai atuar no caso.'),
    ('em_revisao',            'encerrado',             'cliente,advogado', 1, 'Desistência durante a revisão.'),
    ('correcao_solicitada',   'em_analise',            'sistema',          0, 'Nova análise com as correções.'),
    ('recusado',              'encerrado',             'sistema,advogado', 0, 'Cliente avisado da recusa.'),
    ('aprovado',              'enviado_cliente',       'advogado',         0, 'Resposta aprovada enviada ao cliente.'),
    ('enviado_cliente',       'em_execucao',           'advogado',         0, 'Tarefas e prazos em andamento.'),
    ('enviado_cliente',       'encerrado',             'advogado',         1, 'Cliente não seguiu adiante.'),
    ('em_execucao',           'monitoramento',         'advogado',         0, 'Acompanhamento de certidões, lei e processos.'),
    ('em_execucao',           'encerrado',             'advogado',         1, 'Trabalho concluído.'),
    ('monitoramento',         'encerrado',             'advogado',         1, 'Fim do acompanhamento.');

-- sessão 17 (migração 0013): o guia de primeiro acesso marcado NA CONTA (antes ficava no navegador).
-- Só o tipo, o id e a data: nenhum dado pessoal. Sem chave estrangeira porque o titular é usuário OU cliente (como
-- em segundos_fatores); "apagar exemplos" já limpa as tabelas com titular_tipo + titular_id.
CREATE TABLE guias_vistos (
    titular_tipo    TEXT NOT NULL CHECK (titular_tipo IN ('usuario', 'cliente')),
    titular_id      TEXT NOT NULL,
    visto_em        TEXT NOT NULL,
    PRIMARY KEY (titular_tipo, titular_id)
);

-- sessão 29 (migração 0017): o resumo da manhã por e-mail. É de quem liga; ultimo_dia = AAAA-MM-DD do último que saiu.
CREATE TABLE resumos_diarios (
    usuario_id          TEXT PRIMARY KEY REFERENCES usuarios(id),
    ativo               INTEGER NOT NULL DEFAULT 1 CHECK (ativo IN (0, 1)),
    ultimo_dia          TEXT
);
