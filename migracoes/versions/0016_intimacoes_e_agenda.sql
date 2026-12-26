-- Migração 0016 (sessão 27 — intimações do DJEN e agenda de prazos).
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

-- a agenda: o prazo cumprido sai da lista, com quem marcou e quando
ALTER TABLE prazos ADD COLUMN cumprido_em TEXT;
ALTER TABLE prazos ADD COLUMN cumprido_por TEXT REFERENCES usuarios(id);

-- a fila ganha o tipo 'intimacoes' (o CHECK não muda no lugar: a tabela é refeita com os mesmos dados)
DROP INDEX fila_proximas;
CREATE TABLE fila_nova (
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
INSERT INTO fila_nova (id, tipo, caso_id, carga_json, status, tentativas, rodar_depois_de, erro, criado_em)
    SELECT id, tipo, caso_id, carga_json, status, tentativas, rodar_depois_de, erro, criado_em FROM fila;
DROP TABLE fila;
ALTER TABLE fila_nova RENAME TO fila;
CREATE INDEX fila_proximas ON fila (status, rodar_depois_de);
