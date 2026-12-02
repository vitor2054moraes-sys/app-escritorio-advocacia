-- Migração 0002 (sessão 04, 28/11/2026): cadastro do cliente e "esqueci a senha".
ALTER TABLE clientes ADD COLUMN email_hmac TEXT;
CREATE UNIQUE INDEX clientes_email ON clientes (email_hmac);

-- pedidos de redefinição de senha: token aleatório de uso único (só o SHA-256 aqui), vence em 30 min
CREATE TABLE redefinicoes_senha (
    token_sha256    TEXT PRIMARY KEY,
    titular_tipo    TEXT NOT NULL CHECK (titular_tipo IN ('usuario', 'cliente')),
    titular_id      TEXT NOT NULL,
    criada_em       TEXT NOT NULL,
    expira_em       TEXT NOT NULL,
    usada_em        TEXT
);
CREATE INDEX redefinicoes_titular ON redefinicoes_senha (titular_tipo, titular_id);
