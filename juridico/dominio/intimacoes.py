"""Intimações do Diário de Justiça Eletrônico Nacional (DJEN): o que se aproveita de cada comunicação — puro, sem rede.

Sessão 27 (25/12/2026). A comunicação do DJEN vem com muita coisa. Aqui fica só o que o advogado usa para decidir se há
prazo: o processo, o tribunal, o órgão, o tipo, a data da disponibilização, o texto e o link oficial. A lista das partes
(nomes) não entra: o texto já diz de quem se trata, e lista de pessoas é dado a mais (LGPD, necessidade).

O texto é escrito por terceiros (o tribunal): entra como DADO. Vira texto puro, sem marca de HTML, e o link só vale se for
https de um endereço `.jus.br`.

O prazo que aparece no texto é uma SUGESTÃO, com o trecho de onde saiu: quem diz o rito e os dias é o advogado, na
calculadora (regra 7 de `docs/regras_do_agente.md`). Nenhum prazo nasce sozinho.
"""
from __future__ import annotations

import re
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urlsplit

from . import processos

TEXTO_MAX = 60_000            # uma decisão inteira cabe; o resto é cortado, com aviso
SUGESTOES_MAX = 3
UFS = frozenset("AC AL AP AM BA CE DF ES GO MA MG MS MT PA PB PE PI PR RJ RN RO RR RS SC SE SP TO".split())
_DATA = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_BLOCO = frozenset(("p", "div", "br", "li", "tr", "table", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "td"))
_CALADAS = frozenset(("script", "style", "head", "title"))


class OabInvalida(ValueError):
    pass


def normalizar_oab(numero: str | None, uf: str | None) -> tuple[str, str]:
    """('123456', 'PR'). O DJEN recebe o número sem ponto e sem zero à esquerda. A letra da inscrição suplementar sai."""
    n = re.sub(r"[.\s-]", "", (numero or "").strip().upper())
    n = re.sub(r"[A-Z]$", "", n).lstrip("0")
    u = (uf or "").strip().upper()
    if not re.fullmatch(r"\d{1,7}", n):
        raise OabInvalida("o número da OAB desta conta não é válido: peça ao administrador para conferir")
    if u not in UFS:
        raise OabInvalida("o estado da OAB desta conta não é válido: peça ao administrador para conferir")
    return n, u


# ------------------------------------------------------------------ o texto
class _SoTexto(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.partes: list[str] = []
        self._calada = 0

    def handle_starttag(self, tag, attrs):
        if tag in _CALADAS:
            self._calada += 1
        elif tag in _BLOCO:
            self.partes.append("\n")

    def handle_endtag(self, tag):
        if tag in _CALADAS:
            self._calada = max(0, self._calada - 1)
        elif tag in _BLOCO:
            self.partes.append("\n")

    def handle_data(self, dados):
        if not self._calada:
            self.partes.append(dados)


def texto_puro(bruto) -> tuple[str, bool]:
    """(texto sem HTML, foi cortado?). Aceita texto simples, que passa igual."""
    s = "" if bruto is None else str(bruto)[: TEXTO_MAX * 4]
    if "<" in s or "&" in s:
        p = _SoTexto()
        p.feed(s)
        p.close()
        s = "".join(p.partes)
    s = re.sub(r"[^\S\n]+", " ", s.replace("\r", "\n").replace("\x00", ""))
    s = re.sub(r" *\n *", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s).strip()
    return s[:TEXTO_MAX], len(s) > TEXTO_MAX


def _curto(v, limite: int) -> str | None:
    s = re.sub(r"\s+", " ", "" if v is None else str(v)).strip()
    return s[:limite] or None


def link_oficial(v) -> str | None:
    """Só https de um endereço .jus.br, sem usuário nem porta estranha: o link vem de fora e vira clicável."""
    s = str(v or "").strip()
    if not s or len(s) > 1000 or re.search(r"[\s\x00-\x1f\\]", s):
        return None
    try:
        u = urlsplit(s)
        porta = u.port
    except ValueError:
        return None
    host = (u.hostname or "").rstrip(".")
    if u.scheme != "https" or u.username or u.password or porta not in (None, 443):
        return None
    return s if host.endswith(".jus.br") else None


def normalizar(item) -> dict | None:
    """A comunicação no formato daqui, ou None (fora do formato: sem id, sem data ou sem processo do CNJ)."""
    if not isinstance(item, dict):
        return None
    ident = str(item.get("id") or "")
    dia = str(item.get("data_disponibilizacao") or item.get("datadisponibilizacao") or "")[:10]
    numero = re.sub(r"\D", "", str(item.get("numero_processo") or item.get("numeroprocessocommascara") or ""))
    if not re.fullmatch(r"\d{1,20}", ident) or not _DATA.match(dia) or len(numero) != 20:
        return None
    try:
        date.fromisoformat(dia)
    except ValueError:
        return None
    texto, cortado = texto_puro(item.get("texto"))
    return {"djen_id": ident, "disponibilizada_em": dia, "tribunal": (_curto(item.get("siglaTribunal"), 20) or "—").upper(),
            "cancelada": item.get("ativo") is False or bool(item.get("data_cancelamento")),
            "conteudo": {"numero": numero, "numero_formatado": processos.formatar(numero),
                         "tipo": _curto(item.get("tipoComunicacao"), 100), "documento": _curto(item.get("tipoDocumento"), 100),
                         "orgao": _curto(item.get("nomeOrgao"), 200), "classe": _curto(item.get("nomeClasse"), 200),
                         "texto": texto, "cortado": cortado, "link": link_oficial(item.get("link"))}}


# ------------------------------------------------------------------ o que o texto sugere
_NUMERAIS = {"um": 1, "dois": 2, "tres": 3, "três": 3, "cinco": 5, "oito": 8, "dez": 10, "quinze": 15, "vinte": 20,
             "trinta": 30, "sessenta": 60}
_PRAZO = re.compile(
    r"prazo[^.;\n]{0,60}?\b(?:(\d{1,3})\s*(?:\(\s*[a-zçãõéêíóú\s]+\))?|(" + "|".join(_NUMERAIS) + r")\s*(?:\(\s*(\d{1,3})\s*\))?)"
    r"\s*(dias?|horas?|meses|m[eê]s)(\s+(?:[uú]teis|corridos))?", re.IGNORECASE)


def sugestoes_de_prazo(texto: str) -> list[dict]:
    """Os prazos escritos no texto, na ordem, sem repetir: [{'dias': 15, 'trecho': '…prazo de 15 (quinze) dias…'}].
    Prazo em horas ou meses vem com `dias` nulo: a calculadora só conta dias, e o advogado precisa ver que ele existe."""
    achados: list[dict] = []
    vistos: set = set()
    for m in _PRAZO.finditer(texto or ""):
        n = int(m[1] or m[3] or _NUMERAIS[m[2].lower()])
        unidade = m[4].lower()
        em_dias = unidade.startswith("dia")
        chave = (n, "dias" if em_dias else unidade[:2])
        if n < 1 or (em_dias and n > 365) or chave in vistos:
            continue
        vistos.add(chave)
        a, b = max(0, m.start() - 60), min(len(texto), m.end() + 60)
        while a and not texto[a - 1].isspace():            # não começa nem termina no meio de uma palavra
            a -= 1
        while b < len(texto) and not texto[b].isspace():
            b += 1
        trecho = re.sub(r"\s+", " ", texto[a:b]).strip()
        achados.append({"dias": n if em_dias else None, "texto": f"{n} {unidade}{(m[5] or '').lower()}",
                        "trecho": ("…" if a else "") + trecho + ("…" if b < len(texto) else "")})
        if len(achados) == SUGESTOES_MAX:
            break
    return achados


def rito_sugerido(numero: str, classe: str | None, orgao: str | None) -> str:
    """Um ponto de partida para o campo do rito (o advogado confere): pelo segmento do número e pelo nome da classe."""
    onde = f"{classe or ''} {orgao or ''}".lower()
    if numero[13:14] == "5":
        return "clt"
    if re.search(r"criminal|penal|crime|habeas corpus|inqu[eé]rito policial|execu[cç][aã]o da pena", onde) \
            and not re.search(r"c[ií]vel e criminal", onde):
        return "cpp"
    if re.search(r"juizado|recurso inominado", onde):
        return "juizado"
    return "cpc"
