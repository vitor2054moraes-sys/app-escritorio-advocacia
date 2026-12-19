-- Migração 0015 (sessão 19, módulo 7 parte 2 — certidões e mudança de lei).
-- Respostas do usuário (18/12/2026): vigiar só as leis citadas nos casos; alerta para a equipe no app e por e-mail;
-- a validade de cada certidão é a que a equipe digita (a que vem impressa nela), e o alerta sai 15 dias antes.
--
-- certidoes: a tabela da 0001 era RASCUNHO (nenhum código a usava) e sai. Volta no desenho do módulo, com os campos
-- dela que servem (a fonte do catálogo, o resultado, a emissão) e o que a vigilância pede. Em claro só o tipo e as datas
-- (a agenda escolhe o que vence sem abrir o cofre); "de quem é" fica CIFRADO (cofre).
DROP TABLE certidoes;

CREATE TABLE certidoes (
    id              TEXT PRIMARY KEY,
    caso_id         TEXT NOT NULL REFERENCES casos(id),
    fonte_id        TEXT NOT NULL,                 -- id de docs/fontes.json do tipo "certidao" (conferido no código)
    resultado       TEXT NOT NULL CHECK (resultado IN ('negativa', 'positiva', 'positiva_com_efeito_de_negativa')),
    emitida_em      TEXT NOT NULL,                 -- AAAA-MM-DD, digitada pela equipe
    valida_ate      TEXT NOT NULL,                 -- AAAA-MM-DD, digitada pela equipe (a que vem na certidão)
    sobre_cifrado   TEXT,                          -- de quem é (ex.: "vendedor do imóvel"), opcional (cofre)
    alertada_em     TEXT,                          -- quando saiu o alerta de vencimento (NULL = ainda não saiu)
    ativa           INTEGER NOT NULL DEFAULT 1 CHECK (ativa IN (0, 1)),   -- 0 = trocada por outra ou sem uso
    criado_por      TEXT NOT NULL REFERENCES usuarios(id),
    criado_em       TEXT NOT NULL
);
CREATE INDEX certidoes_caso ON certidoes (caso_id);
CREATE INDEX certidoes_vencendo ON certidoes (ativa, alertada_em, valida_ate);

-- leis_vigiadas: cada artigo de lei citado na análise de algum caso aberto, lido de novo toda semana no MCP "leis".
-- Uma linha por (fonte, artigo), não por caso: o mesmo artigo citado em dez casos é lido uma vez. Lei é dado público.
CREATE TABLE leis_vigiadas (
    id                  TEXT PRIMARY KEY,
    fonte_id            TEXT NOT NULL,             -- id de docs/fontes.json
    artigo              TEXT NOT NULL,             -- como a análise citou ("art. 26, I")
    situacao            TEXT NOT NULL DEFAULT 'aguardando'
                        CHECK (situacao IN ('aguardando', 'confere', 'problema', 'nao_conferivel', 'falhou')),
    motivo              TEXT,                      -- o problema que a conferência achou (revogado, vetado, não existe)
    impressao           TEXT,                      -- sha256 do texto lido (a redação mudou = a impressão mudou)
    acervo              TEXT,                      -- commit do acervo do leis-mcp na última leitura
    capturada_em        TEXT,                      -- data da captura do texto, segundo o leis-mcp
    proxima_em          TEXT NOT NULL,
    consulta_pedida_em  TEXT,                      -- na fila desde (NULL = nenhuma leitura pendente)
    ultima_em           TEXT,
    erro                TEXT,
    criado_em           TEXT NOT NULL,
    UNIQUE (fonte_id, artigo)
);
CREATE INDEX leis_vigiadas_proxima ON leis_vigiadas (proxima_em);

-- o alerta aponta para a certidão ou para a lei que o gerou (os de processo seguem em origem_id)
ALTER TABLE alertas ADD COLUMN certidao_id TEXT REFERENCES certidoes(id);
ALTER TABLE alertas ADD COLUMN lei_id TEXT REFERENCES leis_vigiadas(id);
