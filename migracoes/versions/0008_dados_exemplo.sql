-- Migração 0008 (sessão 08): o que é EXEMPLO de demonstração no site real (pedido do usuário: "gostaria de ver a
-- demonstração na minha conta de ADM, mas que possa ser apagada depois"). Guarda os ids criados pelos exemplos (contas
-- da equipe, clientes e casos); apagar os exemplos parte desta lista e segue as chaves estrangeiras. Sem chave
-- estrangeira aqui de propósito: a lista sai por último.
CREATE TABLE dados_exemplo (
    tabela      TEXT NOT NULL CHECK (tabela IN ('usuarios', 'clientes', 'casos')),
    id          TEXT NOT NULL,
    criado_em   TEXT NOT NULL,
    PRIMARY KEY (tabela, id)
);
