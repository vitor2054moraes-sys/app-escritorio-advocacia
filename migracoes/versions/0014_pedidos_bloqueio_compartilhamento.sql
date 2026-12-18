-- Migração 0014 (sessão 18): dois pedidos do titular que o termo já prometia e o sistema não aceitava:
-- 'bloqueio' (LGPD art. 18, IV) e 'compartilhamento' (art. 18, VII: com quem os dados foram compartilhados).
-- Mudar um CHECK pede refazer a tabela: no SQLite não há ALTER CONSTRAINT, e no PostgreSQL o nome da restrição foi
-- gerado. Criar a nova, copiar, apagar a velha e renomear funciona nos dois. Nenhuma tabela aponta para esta.
CREATE TABLE pedidos_titular_nova (
    id              TEXT PRIMARY KEY,
    cliente_id      TEXT NOT NULL REFERENCES clientes(id),
    tipo            TEXT NOT NULL CHECK (tipo IN ('acesso', 'correcao', 'exclusao', 'portabilidade', 'revogacao',
                                                  'bloqueio', 'compartilhamento')),
    recebido_em     TEXT NOT NULL,
    responder_ate   TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'aberto' CHECK (status IN ('aberto', 'atendido', 'negado_com_motivo')),
    motivo          TEXT,
    concluido_em    TEXT,
    detalhe_cifrado TEXT
);
INSERT INTO pedidos_titular_nova (id, cliente_id, tipo, recebido_em, responder_ate, status, motivo, concluido_em,
                                  detalhe_cifrado)
    SELECT id, cliente_id, tipo, recebido_em, responder_ate, status, motivo, concluido_em, detalhe_cifrado
    FROM pedidos_titular;
DROP TABLE pedidos_titular;
ALTER TABLE pedidos_titular_nova RENAME TO pedidos_titular;
