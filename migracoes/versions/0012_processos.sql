-- Migração 0012 (sessão 15, módulo 7 — processos do caso no DataJud).
-- As tabelas `monitoramentos` e `alertas` da 0001 eram RASCUNHO: nenhum código as usava, e o número do processo ficava
-- em claro (`alvo`). Saem e voltam no desenho do módulo: o número e o resultado CIFRADOS (cofre), em claro só o
-- tribunal, a situação e as datas (a consulta diária escolhe o que vencer sem abrir o cofre).
DROP TABLE alertas;
DROP TABLE monitoramentos;

CREATE TABLE monitoramentos (
    id                  TEXT PRIMARY KEY,
    caso_id             TEXT NOT NULL REFERENCES casos(id),
    tipo                TEXT NOT NULL CHECK (tipo IN ('certidao', 'lei', 'processo')),
    alvo_cifrado        TEXT NOT NULL,             -- o número CNJ, a URN da norma ou o id da certidão (cofre)
    tribunal            TEXT,                      -- processo: o tribunal na API do DataJud (ex.: tjsp, trf4, trt9)
    a_cada_dias         INTEGER NOT NULL CHECK (a_cada_dias > 0),
    proxima_em          TEXT NOT NULL,
    consulta_pedida_em  TEXT,                      -- na fila desde (NULL = nenhuma consulta pendente)
    ultima_em           TEXT,
    situacao            TEXT NOT NULL DEFAULT 'aguardando'
                        CHECK (situacao IN ('aguardando', 'encontrado', 'nao_encontrado', 'sigiloso', 'falhou')),
    resultado_cifrado   TEXT,                      -- o resumo e os últimos andamentos (cofre)
    resultado_em        TEXT,                      -- quando o resultado guardado foi obtido
    erro                TEXT,                      -- a última falha (sem o número)
    ativo               INTEGER NOT NULL DEFAULT 1 CHECK (ativo IN (0, 1)),
    criado_por          TEXT NOT NULL REFERENCES usuarios(id),
    criado_em           TEXT NOT NULL
);
CREATE INDEX monitoramentos_caso ON monitoramentos (caso_id);
CREATE INDEX monitoramentos_proxima ON monitoramentos (ativo, proxima_em);

CREATE TABLE alertas (
    id              TEXT PRIMARY KEY,
    caso_id         TEXT NOT NULL REFERENCES casos(id),
    origem_id       TEXT REFERENCES monitoramentos(id),
    tipo            TEXT NOT NULL CHECK (tipo IN ('processo_andamento', 'certidao', 'lei')),
    mensagem        TEXT NOT NULL,                 -- sem o número do processo nem o texto do andamento
    gravidade       TEXT NOT NULL CHECK (gravidade IN ('baixa', 'media', 'alta')),
    criado_em       TEXT NOT NULL,
    visto_em        TEXT,
    visto_por       TEXT REFERENCES usuarios(id)
);
CREATE INDEX alertas_caso ON alertas (caso_id, visto_em);
