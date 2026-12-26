-- Migração 0017 (sessão 29 — o prazo com responsável e data interna, e o resumo da manhã por e-mail).
-- responsavel_id NULL = vale o advogado do caso. interno_em = a data que o escritório se impõe, antes da fatal.
ALTER TABLE prazos ADD COLUMN responsavel_id TEXT REFERENCES usuarios(id);
ALTER TABLE prazos ADD COLUMN interno_em TEXT;

-- o resumo é de quem liga; ultimo_dia = AAAA-MM-DD do último que saiu (um por dia)
CREATE TABLE resumos_diarios (
    usuario_id          TEXT PRIMARY KEY REFERENCES usuarios(id),
    ativo               INTEGER NOT NULL DEFAULT 1 CHECK (ativo IN (0, 1)),
    ultimo_dia          TEXT
);
