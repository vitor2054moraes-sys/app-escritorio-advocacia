-- Migração 0007 (módulo 2: coleta de documentos por foto e serviços por área no painel do cliente).
-- Casos: o serviço que o cliente escolheu no painel (o catálogo fica em docs/servicos.json).
-- Triagens: a área que o CLASSIFICADOR apontou (para a equipe comparar com o serviço escolhido).
-- Documentos: o palpite da identificação pelo OCR (tipo e confiança), se o CPF/CNPJ do documento bate com o do
-- cadastro e quantas páginas o OCR leu. Checklist: quem conferiu (validou, recusou ou dispensou) e quando.
ALTER TABLE casos ADD COLUMN servico_codigo TEXT;
ALTER TABLE triagens ADD COLUMN area_classificada TEXT;
ALTER TABLE triagens ADD COLUMN area_classificada_confianca TEXT;
ALTER TABLE documentos ADD COLUMN identificado_codigo TEXT;
ALTER TABLE documentos ADD COLUMN identificado_confianca TEXT CHECK (identificado_confianca IN ('alta', 'media'));
ALTER TABLE documentos ADD COLUMN documento_confere TEXT
    CHECK (documento_confere IN ('confere', 'nao_confere', 'nao_achado', 'nao_se_aplica'));
ALTER TABLE documentos ADD COLUMN ocr_paginas INTEGER;
ALTER TABLE documentos_exigidos ADD COLUMN conferido_por TEXT REFERENCES usuarios(id);
ALTER TABLE documentos_exigidos ADD COLUMN conferido_em TEXT;
CREATE INDEX documentos_do_caso ON documentos (caso_id, apagado_em);
