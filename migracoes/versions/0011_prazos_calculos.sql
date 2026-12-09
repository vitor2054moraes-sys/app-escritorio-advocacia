-- Migração 0011 (sessão 13, módulo 5 — prazos e cálculos).
-- As tabelas `prazos` e `calculos` da 0001 eram RASCUNHO: nenhum código as usava, e a regra não tinha a CLT nem os
-- Juizados (decisão do usuário em 08/12/2026: entram todas as contagens). Saem e voltam no desenho do módulo.
-- `tarefas` (módulo 6, ainda sem código) aponta para `prazos`: sai antes e volta IGUAL, para valer também no PostgreSQL.
DROP TABLE tarefas;
DROP TABLE prazos;
DROP TABLE calculos;

CREATE TABLE prazos (
    id                  TEXT PRIMARY KEY,
    caso_id             TEXT NOT NULL REFERENCES casos(id),
    rito                TEXT NOT NULL CHECK (rito IN ('cpc', 'juizado', 'clt', 'cpp')),
    evento              TEXT NOT NULL CHECK (evento IN ('diario', 'portal', 'ato')),
    dias                INTEGER NOT NULL CHECK (dias > 0),
    vencimento          TEXT NOT NULL,             -- em claro: a lista dos vencimentos (urgência) não abre o cofre
    resultado_cifrado   TEXT NOT NULL,             -- a entrada, a memória dia a dia e os alertas (cofre)
    calculado_por       TEXT NOT NULL REFERENCES usuarios(id),
    calculado_em        TEXT NOT NULL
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
