-- Migração 0009 (sessão 10, módulo 3 mínimo): por que a afirmação da IA ficou PENDENTE, escrito pelo verificador de
-- fontes em código (dominio/verificacao.py): "sem fonte ou sem artigo", "fonte fora do catálogo", "fonte do catálogo
-- ainda não conferida"... O advogado vê o motivo na revisão.
ALTER TABLE afirmacoes ADD COLUMN motivo_pendencia TEXT;
