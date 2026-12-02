-- Migração 0006 (revisão do módulo 1 pelos agentes do ECC): o motivo de quem definiu a área (cifrado) e quem foi; a
-- conferência do relato pseudonimizado (o módulo 3 só manda à IA com ela); os nomes listados pelo cliente que não
-- apareceram no relato (cifrado), para a equipe conferir.
ALTER TABLE historico_area ADD COLUMN nota_cifrada TEXT;
ALTER TABLE historico_area ADD COLUMN por_usuario_id TEXT REFERENCES usuarios(id);
ALTER TABLE casos ADD COLUMN pseudonimizacao_conferida_em TEXT;
ALTER TABLE casos ADD COLUMN pseudonimizacao_conferida_por TEXT REFERENCES usuarios(id);
ALTER TABLE triagens ADD COLUMN nao_achados_cifrado TEXT;
