"""Confere se os rascunhos combinam entre si — só biblioteca padrão (roda com `py -3.12 tools/validar_rascunhos.py`).

- docs/fontes.json, docs/areas.json, docs/modelo_resposta.json, docs/exemplo_resposta.json e .mcp.json
- db/schema.sql executado num SQLite em memória (com chaves estrangeiras ligadas)

O que é conferido:
1. Toda fonte, documento e área citado existe no catálogo de onde vem.
2. O modelo de resposta cabe na saída estruturada da Claude (todo objeto fechado, todo campo em required, sem palavras
   que ela não aceita) e o exemplo segue o modelo.
3. O fluxo de status: nenhum caminho chega ao envio para o cliente pulando uma etapa obrigatória; todo status é
   alcançável e todo status chega ao fim; o banco RECUSA uma transição que não está na tabela.
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
NAO_SUPORTADO = {"minLength", "maxLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
                 "pattern", "minItems", "maxItems", "uniqueItems", "patternProperties", "dependentRequired"}
OBRIGATORIAS = ["triagem", "aguardando_documentos", "documentos_completos", "em_analise", "em_revisao", "aprovado"]


def carregar(nome: str):
    return json.loads((RAIZ / nome).read_text(encoding="utf-8"))


# ------------------------------------------------------------------ validador mínimo do subconjunto de JSON Schema usado
def validar(valor, schema: dict, raiz: dict, caminho: str = "$") -> list[str]:
    if "$ref" in schema:
        alvo = raiz
        for parte in schema["$ref"].lstrip("#/").split("/"):
            alvo = alvo[parte]
        return validar(valor, alvo, raiz, caminho)
    if "anyOf" in schema:
        if any(not validar(valor, s, raiz, caminho) for s in schema["anyOf"]):
            return []
        return [f"{caminho}: não casa com nenhuma opção de anyOf"]
    erros = []
    tipos = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float), "boolean": bool,
             "null": type(None)}
    t = schema.get("type")
    if t:
        esperado = tipos[t]
        if not isinstance(valor, esperado) or (t in ("integer", "number") and isinstance(valor, bool)):
            return [f"{caminho}: esperado {t}, veio {type(valor).__name__}"]
    if "const" in schema and valor != schema["const"]:
        erros.append(f"{caminho}: esperado {schema['const']!r}")
    if "enum" in schema and valor not in schema["enum"]:
        erros.append(f"{caminho}: {valor!r} fora de {schema['enum']}")
    if schema.get("format") == "date" and isinstance(valor, str) and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", valor):
        erros.append(f"{caminho}: data fora do formato AAAA-MM-DD")
    if t == "object":
        props = schema.get("properties", {})
        for k in schema.get("required", []):
            if k not in valor:
                erros.append(f"{caminho}: falta {k!r}")
        if schema.get("additionalProperties") is False:
            erros += [f"{caminho}: campo a mais {k!r}" for k in valor if k not in props]
        for k, v in valor.items():
            if k in props:
                erros += validar(v, props[k], raiz, f"{caminho}.{k}")
    if t == "array" and "items" in schema:
        for i, v in enumerate(valor):
            erros += validar(v, schema["items"], raiz, f"{caminho}[{i}]")
    return erros


def objetos_do_schema(s, caminho="$"):
    """Todo sub-schema de objeto (para conferir as exigências da saída estruturada)."""
    if isinstance(s, dict):
        if s.get("type") == "object":
            yield caminho, s
        for k, v in s.items():
            yield from objetos_do_schema(v, f"{caminho}.{k}")
    elif isinstance(s, list):
        for i, v in enumerate(s):
            yield from objetos_do_schema(v, f"{caminho}[{i}]")


def palavras_do_schema(s):
    if isinstance(s, dict):
        for k, v in s.items():
            if k != "properties":
                yield k
            yield from palavras_do_schema(v)
    elif isinstance(s, list):
        for v in s:
            yield from palavras_do_schema(v)


def banco() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.execute("PRAGMA foreign_keys = ON")
    c.executescript((RAIZ / "db" / "schema.sql").read_text(encoding="utf-8"))
    return c


class Rascunhos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fontes = carregar("docs/fontes.json")
        cls.areas = carregar("docs/areas.json")
        cls.modelo = carregar("docs/modelo_resposta.json")
        cls.exemplo = carregar("docs/exemplo_resposta.json")
        cls.mcp = carregar(".mcp.json")
        cls.ids_fontes = [f["id"] for f in cls.fontes["fontes"]]

    # ---------------------------------------------------------------- catálogos
    def test_fontes_sem_repeticao_e_verificadas_so_com_prova(self):
        """Toda fonte nasce pendente. Sessão 14: a lei só vira "verificada" pelo `tools/conferir_fontes.py` (MCP "leis"),
        que grava a data e o commit do acervo conferido."""
        self.assertEqual(len(self.ids_fontes), len(set(self.ids_fontes)))
        for f in self.fontes["fontes"]:
            self.assertIn(f["tipo"], self.fontes["tipos"], f["id"])
            v = f["verificacao"]
            self.assertIn(v["status"], ("pendente", "verificada"), f["id"])
            if v["status"] == "verificada":
                self.assertEqual((f["tipo"], v["como"]), ("lei", "mcp_leis"), f"{f['id']}: só lei conferida no MCP 'leis'")
                self.assertRegex(v.get("verificado_em") or "", r"^\d{4}-\d{2}-\d{2}$", f["id"])
                self.assertRegex(v.get("acervo") or "", r"^[0-9a-f]{12}$", f"{f['id']}: falta o commit do acervo")
            else:
                self.assertIsNone(v.get("verificado_em"), f"{f['id']}: pendente não tem data de verificação")
            if f["tipo"] == "lei" and f["urn_lexml"]:
                self.assertRegex(f["urn_lexml"], r"^urn:lex:br:federal:[a-z.]+:\d{4}-\d{2}-\d{2};\d+$", f["id"])
        for m in self.fontes["modulos"].values():
            self.assertLessEqual(set(m["fontes"]), set(self.ids_fontes))

    def test_areas_citam_so_o_que_existe(self):
        docs = set(self.areas["documentos"])
        codigos = [a["codigo"] for a in self.areas["areas"]]
        self.assertEqual(len(codigos), len(set(codigos)))
        self.assertEqual(set(codigos), set(self.modelo["$defs"]["codigo_area"]["enum"]))
        for a in self.areas["areas"]:
            usados = a["documentos_obrigatorios"] + a["documentos_recomendados"] + [d["documento"] for d in a["documentos_condicionais"]]
            self.assertLessEqual(set(usados), docs, a["codigo"])
            self.assertIn("identidade", a["documentos_obrigatorios"], a["codigo"])
            self.assertLessEqual(set(a["fontes"]), set(self.ids_fontes), a["codigo"])
            for p in a["prazos_atencao"]:
                self.assertIn(p["fonte_id"], self.ids_fontes, a["codigo"])
                self.assertTrue(p["artigo"], a["codigo"])
            self.assertIn(a["desempate"]["com"], codigos, a["codigo"])
        for u in self.areas["urgencias"]:
            if "fonte_id" in u:
                self.assertIn(u["fonte_id"], self.ids_fontes)

    def test_patrimonial_desvia_para_defesa_processual(self):
        self.assertIn("defesa_processual", self.fontes["modulos"]["protecao_patrimonial"]["regra_de_desvio"])
        self.assertIn("defesa_processual", [a["codigo"] for a in self.areas["areas"]])

    # ---------------------------------------------------------------- modelo de resposta
    def test_modelo_cabe_na_saida_estruturada(self):
        for caminho, obj in objetos_do_schema(self.modelo):
            self.assertIs(obj.get("additionalProperties"), False, f"{caminho}: precisa de additionalProperties false")
            self.assertEqual(set(obj.get("required", [])), set(obj.get("properties", {})),
                             f"{caminho}: todo campo em required (opcional = aceita null)")
        usadas = set(palavras_do_schema(self.modelo))
        self.assertFalse(usadas & NAO_SUPORTADO, f"palavras não aceitas pela saída estruturada: {usadas & NAO_SUPORTADO}")

    def test_exemplo_segue_o_modelo_e_a_regra_das_fontes(self):
        self.assertEqual(validar(self.exemplo, self.modelo, self.modelo), [])
        for a in self.exemplo["afirmacoes"]:
            self.assertIn(a["fonte_id"], self.ids_fontes)
        pendente = any(a["verificacao"] == "pendente" or not a["fonte_id"] for a in self.exemplo["afirmacoes"])
        self.assertEqual(self.exemplo["status_sugerido"], "pendente" if pendente else "analise_concluida")
        docs = set(self.areas["documentos"])
        self.assertLessEqual({d["codigo"] for d in self.exemplo["documentos_cliente"]}, docs)

    def test_validador_pega_erro(self):
        ruim = json.loads(json.dumps(self.exemplo))
        ruim["area"]["codigo"] = "astrologia"
        ruim["campo_inventado"] = 1
        del ruim["recusa"]
        erros = validar(ruim, self.modelo, self.modelo)
        self.assertTrue(any("astrologia" in e for e in erros) and any("campo a mais" in e for e in erros)
                        and any("recusa" in e for e in erros), erros)

    # ---------------------------------------------------------------- banco e fluxo
    def test_schema_roda_e_fluxo_nao_pula_etapa(self):
        c = banco()
        status = {r[0]: r[1] for r in c.execute("SELECT codigo, terminal FROM status_caso")}
        arestas = [tuple(r) for r in c.execute("SELECT de, para FROM transicoes_status")]

        def alcanca(origem, proibido=None):
            vistos, pilha = {origem}, [origem]
            while pilha:
                x = pilha.pop()
                for de, para in arestas:
                    if de == x and para != proibido and para not in vistos:
                        vistos.add(para)
                        pilha.append(para)
            return vistos

        self.assertEqual(alcanca("rascunho"), set(status), "todo status alcançável a partir do rascunho")
        for s in status:
            self.assertIn("encerrado", alcanca(s), f"{s} não chega ao fim")
        for etapa in OBRIGATORIAS:
            self.assertNotIn("enviado_cliente", alcanca("rascunho", proibido=etapa),
                             f"dá para chegar ao envio sem passar por {etapa}")
        self.assertEqual([s for s, t in status.items() if t], ["encerrado"])

    def test_banco_recusa_transicao_fora_da_tabela(self):
        c = banco()
        agora = "2026-11-27T21:00:00Z"
        c.execute("INSERT INTO clientes (id, tipo, nome_cifrado, documento_hmac, documento_cifrado, documento_final, criado_em) "
                  "VALUES ('cl1', 'pf', 'x', 'h1', 'x', '12', ?)", (agora,))
        c.execute("INSERT INTO casos (id, numero_interno, cliente_id, criado_em, atualizado_em) VALUES ('c1', '2026-000001', 'cl1', ?, ?)",
                  (agora, agora))
        c.execute("INSERT INTO historico_status (id, caso_id, ordem, de, para, por_tipo, em) VALUES ('h1', 'c1', 1, 'rascunho', 'triagem', 'cliente', ?)",
                  (agora,))
        with self.assertRaises(sqlite3.IntegrityError):    # pular da triagem direto para aprovado
            c.execute("INSERT INTO historico_status (id, caso_id, ordem, de, para, por_tipo, em) VALUES ('h2', 'c1', 2, 'triagem', 'aprovado', 'sistema', ?)",
                      (agora,))
        with self.assertRaises(sqlite3.IntegrityError):    # afirmação "verificada" sem fonte
            c.execute("INSERT INTO analises (id, caso_id, versao, modelo, modelo_resposta, iniciada_em) VALUES ('a1', 'c1', 1, 'm', 'v', ?)", (agora,))
            c.execute("INSERT INTO afirmacoes (id, analise_id, codigo, texto, verificacao) VALUES ('f1', 'a1', 'A1', 't', 'verificada')")
        with self.assertRaises(sqlite3.IntegrityError):    # advogado sem OAB
            c.execute("INSERT INTO usuarios (id, nome, email, papel, senha_hash, senha_definida_em, criado_em) "
                      "VALUES ('u1', 'n', 'e@example.com', 'advogado', 'h', ?, ?)", (agora, agora))

    # ---------------------------------------------------------------- MCP
    def test_mcp_leis_e_juridico_com_versao_fixa(self):
        s = self.mcp["mcpServers"]
        self.assertEqual(set(s), {"leis", "juridico"})
        for nome, conf in s.items():
            self.assertEqual(conf["command"], "uvx", nome)
            self.assertRegex(conf["args"][0], r"^[a-z0-9-]+@\d+\.\d+\.\d+$", f"{nome}: versão fixa (pacote@x.y.z)")
            self.assertNotIn("env", conf, f"{nome}: segredo nunca no .mcp.json (vai no .env)")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    unittest.main(verbosity=2)
