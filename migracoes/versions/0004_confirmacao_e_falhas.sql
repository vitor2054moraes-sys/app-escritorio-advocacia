-- Migração 0004: cadastro do cliente confirmado pelo e-mail (a conta só nasce depois do link) e contador de falhas
-- seguidas do código do aplicativo (bloqueia o TOTP; o código de recuperação continua valendo).
CREATE TABLE cadastros_pendentes (
    token_sha256    TEXT PRIMARY KEY,
    dados_cifrados  TEXT NOT NULL,
    senha_hash      TEXT NOT NULL,
    criado_em       TEXT NOT NULL,
    expira_em       TEXT NOT NULL
);
ALTER TABLE segundos_fatores ADD COLUMN falhas INTEGER NOT NULL DEFAULT 0;
