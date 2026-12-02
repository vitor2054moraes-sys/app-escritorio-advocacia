-- Migração 0003: segundo fator (TOTP + códigos de recuperação), desafio do login em duas etapas e o texto do pedido
-- do titular (LGPD). Veja db/schema.sql (as mesmas tabelas, com os comentários).
CREATE TABLE segundos_fatores (
    titular_tipo    TEXT NOT NULL CHECK (titular_tipo IN ('usuario', 'cliente')),
    titular_id      TEXT NOT NULL,
    segredo_cifrado TEXT NOT NULL,
    ultimo_passo    INTEGER,
    criado_em       TEXT NOT NULL,
    confirmado_em   TEXT,
    PRIMARY KEY (titular_tipo, titular_id)
);
CREATE TABLE codigos_recuperacao (
    codigo_hmac     TEXT PRIMARY KEY,
    titular_tipo    TEXT NOT NULL CHECK (titular_tipo IN ('usuario', 'cliente')),
    titular_id      TEXT NOT NULL,
    criado_em       TEXT NOT NULL,
    usado_em        TEXT
);
CREATE INDEX codigos_recuperacao_titular ON codigos_recuperacao (titular_tipo, titular_id);
CREATE TABLE desafios_login (
    token_sha256    TEXT PRIMARY KEY,
    titular_tipo    TEXT NOT NULL CHECK (titular_tipo IN ('usuario', 'cliente')),
    titular_id      TEXT NOT NULL,
    criado_em       TEXT NOT NULL,
    expira_em       TEXT NOT NULL,
    tentativas      INTEGER NOT NULL DEFAULT 0,
    usado_em        TEXT
);
ALTER TABLE pedidos_titular ADD COLUMN detalhe_cifrado TEXT;
