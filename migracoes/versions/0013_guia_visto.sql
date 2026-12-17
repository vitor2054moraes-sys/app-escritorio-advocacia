-- Migração 0013 (sessão 17): o guia de primeiro acesso marcado NA CONTA (antes ficava no navegador).
-- Só o tipo, o id e a data: nenhum dado pessoal. Sem chave estrangeira porque o titular é usuário OU cliente (como
-- em segundos_fatores); "apagar exemplos" já limpa as tabelas com titular_tipo + titular_id.
CREATE TABLE guias_vistos (
    titular_tipo    TEXT NOT NULL CHECK (titular_tipo IN ('usuario', 'cliente')),
    titular_id      TEXT NOT NULL,
    visto_em        TEXT NOT NULL,
    PRIMARY KEY (titular_tipo, titular_id)
);
