"""O número do processo (padrão CNJ) e o resumo do que o DataJud devolve — puro, sem rede.

Sessão 15 (módulo 7). Decisões do usuário (09/12/2026): o advogado digita o número, conferido AQUI pelos dígitos do CNJ
antes de qualquer consulta; o resultado fica guardado no caso; só a equipe vê.

Número único (Resolução CNJ 65/2008): NNNNNNN-DD.AAAA.J.TR.OOOO, 20 dígitos.
- N: o número sequencial na origem; DD: os dígitos verificadores; AAAA: o ano do ajuizamento;
- J: o segmento da Justiça; TR: o tribunal (ou a região); OOOO: a vara de origem.
- Conferência: int(N + AAAA + J + TR + OOOO + DD) mod 97 == 1 (ISO 7064, módulo 97-10).

O resumo leva SÓ o que a equipe precisa para acompanhar (classe, órgão, assuntos, andamentos). As partes e qualquer
outro campo ficam de fora, mesmo que a API passe a mandar.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

MAX_ANDAMENTOS = 100          # os últimos andamentos guardados de cada processo
MAX_ASSUNTOS = 20
_TEXTO_MAX = 300


class NumeroInvalido(ValueError):
    """Número fora do padrão CNJ, com dígito errado ou de um tribunal fora da consulta automática."""


# ------------------------------------------------------------------ o número
def normalizar(texto: str) -> str:
    """Os 20 dígitos do número (aceita com ou sem pontos e traços). Confere os dígitos verificadores."""
    if not isinstance(texto, str) or len(texto) > 40 or re.search(r"[^\d.\-\s/]", texto):
        raise NumeroInvalido("digite o número do processo no padrão do CNJ: NNNNNNN-DD.AAAA.J.TR.OOOO")
    d = re.sub(r"\D", "", texto)
    if len(d) != 20:
        raise NumeroInvalido(f"o número do processo tem 20 dígitos no padrão do CNJ (veio com {len(d)})")
    if not digitos_conferem(d):
        raise NumeroInvalido("os dígitos verificadores não conferem: confira o número digitado")
    return d


def digitos_conferem(d: str) -> bool:
    if len(d) != 20 or not d.isdigit():
        return False
    n, dd, resto = d[0:7], d[7:9], d[9:20]
    return int(n + resto + dd) % 97 == 1


def calcular_digitos(n: str, ano: str, j: str, tr: str, origem: str) -> str:
    """Os dois dígitos verificadores (98 − resto da divisão por 97 do número com "00" no lugar deles)."""
    return f"{98 - int(n + ano + j + tr + origem + '00') % 97:02d}"


def com_digitos(sequencial: int, ano: int, j: int, tr: int, origem: int) -> str:
    """Um número VÁLIDO montado das partes (testes e demonstração usam números fictícios assim)."""
    n, a, jj, t, o = f"{sequencial:07d}", f"{ano:04d}", str(j), f"{tr:02d}", f"{origem:04d}"
    if len(n + a + jj + t + o) != 18:
        raise ValueError("parte do número fora do tamanho")
    return n + calcular_digitos(n, a, jj, t, o) + a + jj + t + o


def formatar(d: str) -> str:
    return f"{d[0:7]}-{d[7:9]}.{d[9:13]}.{d[13]}.{d[14:16]}.{d[16:20]}"


# ------------------------------------------------------------------ o tribunal na API do DataJud
UFS = {1: "ac", 2: "al", 3: "ap", 4: "am", 5: "ba", 6: "ce", 7: "dft", 8: "es", 9: "go", 10: "ma", 11: "mt", 12: "ms",
       13: "mg", 14: "pa", 15: "pb", 16: "pr", 17: "pe", 18: "pi", 19: "rj", 20: "rn", 21: "rs", 22: "ro", 23: "rr",
       24: "sc", 25: "se", 26: "sp", 27: "to"}
SEGMENTOS = {1: "Supremo Tribunal Federal", 2: "Conselho Nacional de Justiça", 3: "Superior Tribunal de Justiça",
             4: "Justiça Federal", 5: "Justiça do Trabalho", 6: "Justiça Eleitoral", 7: "Justiça Militar da União",
             8: "Justiça Estadual", 9: "Justiça Militar Estadual"}
FORA = ("a consulta automática cobre a Justiça Estadual, a Federal, a do Trabalho, o STJ e o TST; {qual}: acompanhe "
        "no site do tribunal")


@dataclass(frozen=True)
class Tribunal:
    alias: str          # o nome na API pública (api_publica_<alias>)
    sigla: str          # para a tela
    segmento: str


def tribunal(d: str) -> Tribunal:
    """O tribunal do número, SÓ entre os conferidos na API pública do DataJud (os outros: `NumeroInvalido`)."""
    j, tr = int(d[13]), int(d[14:16])
    segmento = SEGMENTOS.get(j)
    if segmento is None:
        raise NumeroInvalido("o segmento da Justiça (o 14º dígito) não existe no padrão do CNJ")
    alias = None
    if j == 3 and tr == 0:
        alias = "stj"
    elif j == 4 and 1 <= tr <= 6:
        alias = f"trf{tr}"
    elif j == 5 and tr == 0:
        alias = "tst"
    elif j == 5 and 1 <= tr <= 24:
        alias = f"trt{tr}"
    elif j == 8 and tr in UFS:
        alias = f"tj{UFS[tr]}"
    if alias is None:
        if j in (3, 4, 5, 8):
            raise NumeroInvalido(f"o código do tribunal ({d[14:16]}) não existe neste segmento ({segmento})")
        raise NumeroInvalido(FORA.format(qual=f"este número é {'do' if j in (1, 2) else 'da'} {segmento}"))
    return Tribunal(alias, alias.upper(), segmento)


# ------------------------------------------------------------------ o resumo do que o DataJud devolve
def _texto(v, limite: int = _TEXTO_MAX) -> str | None:
    if v is None:
        return None
    s = re.sub(r"\s+", " ", str(v)).strip()
    return s[:limite] or None


def _data(v) -> str | None:
    """ISO (AAAA-MM-DDThh:mm:ss) a partir dos dois formatos que os tribunais mandam: ISO ou AAAAMMDDhhmmss."""
    if v is None:
        return None
    s = str(v).strip()
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})(\d{2})?(\d{2})?(\d{2})?", s)
    if m:
        a, me, di, h, mi, se = m.groups()
        return f"{a}-{me}-{di}T{h or '00'}:{mi or '00'}:{se or '00'}"
    m = re.match(r"(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2}(?::\d{2})?))?", s)
    if m:
        hora = m.group(2) or "00:00:00"
        return f"{m.group(1)}T{hora if len(hora) == 8 else hora + ':00'}"
    return None


def _nome(v) -> str | None:
    return _texto(v.get("nome")) if isinstance(v, dict) else _texto(v) if isinstance(v, str) else None


def _complementos(m: dict) -> list[str]:
    out = []
    for c in m.get("complementosTabelados") or []:
        if isinstance(c, dict):
            partes = [_texto(c.get("descricao"), 80), _texto(c.get("nome"), 120)]
            t = ": ".join(p for p in partes if p)
            if t:
                out.append(t)
    return out[:5]


def _andamento(m: dict, grau: str | None) -> dict | None:
    if not isinstance(m, dict):
        return None
    nome, data = _texto(m.get("nome")), _data(m.get("dataHora"))
    if not nome or not data:
        return None
    cod = m.get("codigo")
    return {"data": data, "nome": nome, "codigo": cod if isinstance(cod, int) else None, "grau": grau,
            "complementos": _complementos(m)}


def chave(a: dict) -> tuple:
    return (a["data"], a.get("codigo"), a["nome"], a.get("grau"))


def _ordem(a: dict) -> tuple:
    """Para ordenar: sem None no meio (andamentos na mesma hora, um com código e outro sem, não podem quebrar)."""
    return (a["data"], a["codigo"] if isinstance(a.get("codigo"), int) else -1, a["nome"], a.get("grau") or "")


def consolidar(fontes: list[dict], numero: str) -> tuple[str, dict | None]:
    """("encontrado", resumo) | ("nao_encontrado", None) | ("sigiloso", None).

    O DataJud devolve um documento por grau (1º grau, 2º grau, juizado…) do mesmo número: entram todos, e os andamentos
    vêm juntos, do mais novo para o mais antigo. Qualquer documento com sigilo = nada guardado (o conteúdo fica no
    sistema do tribunal)."""
    docs = [f for f in fontes if isinstance(f, dict) and re.sub(r"\D", "", str(f.get("numeroProcesso", ""))) == numero]
    if not docs:
        return "nao_encontrado", None
    for f in docs:
        try:
            sigilo = int(f.get("nivelSigilo") or 0)
        except (TypeError, ValueError):
            sigilo = 1           # fora do formato: trata como sigiloso (o lado seguro)
        if sigilo > 0:
            return "sigiloso", None
    instancias, andamentos, assuntos = [], [], []
    for f in docs:
        grau = _texto(f.get("grau"), 20)
        instancias.append({
            "grau": grau, "classe": _nome(f.get("classe")), "orgao_julgador": _nome(f.get("orgaoJulgador")),
            "sistema": _nome(f.get("sistema")), "formato": _nome(f.get("formato")),
            "ajuizado_em": _data(f.get("dataAjuizamento")),
            "atualizado_no_datajud_em": _data(f.get("dataHoraUltimaAtualizacao")),
        })
        for a in f.get("assuntos") or []:
            n = _nome(a[0] if isinstance(a, list) and a else a)
            if n and n not in assuntos:
                assuntos.append(n)
        andamentos += [x for x in (_andamento(m, grau) for m in f.get("movimentos") or []) if x]
    vistos, unicos = set(), []
    for a in sorted(andamentos, key=_ordem, reverse=True):
        if chave(a) not in vistos:
            vistos.add(chave(a))
            unicos.append(a)
    instancias.sort(key=lambda i: i["grau"] or "")
    return "encontrado", {"instancias": instancias, "assuntos": assuntos[:MAX_ASSUNTOS],
                          "andamentos": unicos[:MAX_ANDAMENTOS], "total_andamentos": len(unicos)}


def novos(anterior: dict | None, atual: dict) -> list[dict]:
    """Os andamentos de `atual` que não estavam em `anterior`. Sem resultado anterior não há "novo" (é a primeira
    consulta, a base da comparação). Só conta o que é igual ou mais novo que o mais novo já visto: andamento antigo
    que saiu do corte dos 100 não vira alerta."""
    if not anterior:
        return []
    if not anterior.get("andamentos"):
        return list(atual.get("andamentos", []))
    ja = {chave(a) for a in anterior["andamentos"]}
    mais_novo = max(a["data"] for a in anterior["andamentos"])
    return [a for a in atual.get("andamentos", []) if a["data"] >= mais_novo and chave(a) not in ja]
