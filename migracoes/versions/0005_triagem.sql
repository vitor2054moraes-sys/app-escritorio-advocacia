-- Migração 0005 (módulo 1, triagem): o que o classificador achou em cada caso (só códigos e palavras do catálogo — sem
-- dado pessoal) e o selo "identidade conferida" do cliente (o vínculo conta↔caso é do escritório: o CPF do portal é só
-- declaração).
CREATE TABLE triagens (
    caso_id                 TEXT PRIMARY KEY REFERENCES casos(id),
    versao_catalogo         TEXT NOT NULL,
    area_sugerida_cliente   TEXT REFERENCES areas(codigo),
    confianca_motivo        TEXT NOT NULL,
    ranking_json            TEXT NOT NULL,
    urgencia_json           TEXT NOT NULL,
    envolvidos_json         TEXT NOT NULL,
    criado_em               TEXT NOT NULL
);
ALTER TABLE clientes ADD COLUMN identidade_conferida_em TEXT;
ALTER TABLE clientes ADD COLUMN identidade_conferida_por TEXT REFERENCES usuarios(id);
