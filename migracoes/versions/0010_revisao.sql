-- Migração 0010 (sessão 11, módulo 4 — revisão pelo advogado):
-- - quem conferiu a fonte da afirmação (decisão do usuário: só o advogado da área confere, e assina);
-- - a mensagem que o cliente recebeu, CIFRADA pelo cofre (o SHA-256 dela já ficava em conteudo_sha256).
ALTER TABLE afirmacoes ADD COLUMN conferida_por_usuario_id TEXT REFERENCES usuarios(id);
ALTER TABLE envios_cliente ADD COLUMN mensagem_cifrada TEXT;
