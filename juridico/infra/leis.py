"""MCP "leis" (`leis-mcp`, versão fixa no `.mcp.json`) pela linha de comando `read`. Sessão 14.

Serve a três coisas:
- `tools/conferir_fontes.py`: confere as leis do catálogo (`docs/fontes.json`);
- a análise da IA (módulo 3): confere o trecho que a IA citou no texto da lei (regra 4: "o trecho citado é o que a
  ferramenta devolveu");
- a vigilância das leis citadas (módulo 7, sessão 19): lê de novo, toda semana, cada artigo citado num caso aberto e
  compara com a leitura anterior (`impressao`, `atualizar_indice`).

Por que a linha de comando e não o protocolo MCP: a conferência é uma pergunta fechada (esta norma, este artigo). O
`read` devolve o mesmo JSON da ferramenta `ler_artigo` do servidor, sem cliente MCP (dependência nova) e sem servidor
aberto.

O que sai do computador:
- o leis-mcp baixa o texto da norma do acervo público (GitHub `ctresb/leis`, no commit do índice);
- manda a URN da norma ao normas.leg.br e ao Senado (vigência).
Nada do caso vai. A norma vem do catálogo, nunca da IA. O artigo passa por um formato fechado (número, parágrafo,
inciso, alínea) antes de virar argumento, então não leva texto livre nem opção de linha de comando.

Regra 6: "sem revogação registrada" NÃO quer dizer "vigente". Esta conferência diz que o artigo existe, que a fonte não o
dá como revogado e que o trecho está no texto, e guarda de quando é a captura.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
TEMPO_S = 90                  # a primeira leitura de uma norma baixa o texto e consulta a vigência online
MAX_INTERVALO = 15            # "arts. 158 a 165": lê todos até 15 artigos; acima disso, só o primeiro e o último
TRECHO_MIN = 20               # trecho citado curto demais não prova nada ("a lei" está em toda lei)


class LeisIndisponivel(Exception):
    """O leis-mcp não rodou (sem uvx, sem rede na primeira leitura, tempo esgotado, resposta quebrada)."""


class ArtigoInvalido(ValueError):
    """O texto do artigo não está num formato que a conferência lê."""


def pacote(raiz: Path = RAIZ) -> str:
    """`leis-mcp@0.3.0`: a MESMA versão fixa do `.mcp.json` (uma fonte só para a versão)."""
    conf = json.loads((raiz / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["leis"]
    nome = conf["args"][0]
    if not re.fullmatch(r"leis-mcp@\d+\.\d+\.\d+", nome):
        raise ValueError(f".mcp.json: o MCP 'leis' precisa de versão fixa (veio {nome!r})")
    return nome


# ------------------------------------------------------------------ o artigo
@dataclass(frozen=True)
class Pedido:
    artigo: str                          # "5", "1711", "798-A"
    paragrafo: str | None = None         # "1", "único"
    inciso: str | None = None            # "II"
    alinea: str | None = None            # "a"

    def argumentos(self) -> list[str]:
        args = [self.artigo]
        for opcao, valor in (("-p", self.paragrafo), ("-c", self.inciso), ("-s", self.alinea)):
            if valor:
                args += [opcao, valor]
        return args

    def acima(self) -> "Pedido | None":
        """Um nível acima, para o trecho que traz o cabeçalho: a alínea sobe para o inciso; o inciso de um parágrafo sobe
        para o parágrafo. Nunca até o artigo inteiro (o inciso solto já vem com o caput)."""
        if self.alinea:
            return Pedido(self.artigo, self.paragrafo, self.inciso)
        if self.inciso and self.paragrafo:
            return Pedido(self.artigo, self.paragrafo)
        return None

    def citacao(self) -> str:
        partes = [f"art. {self.artigo}"]
        if self.paragrafo:
            partes.append("parágrafo único" if self.paragrafo == "único" else f"§ {self.paragrafo}º")
        partes += [x for x in (self.inciso, f"{self.alinea})" if self.alinea else None) if x]
        return ", ".join(partes)


_NUM = r"\d{1,3}(?:\.\d{3})|\d{1,4}"
_ART = rf"(?:{_NUM})\s*[º°o]?(?:\s*-\s*[A-Z])?"
_FORMATO = re.compile(
    rf"^\s*[Aa]rts?\.?\s*(?P<a1>{_ART})"
    rf"(?:\s*(?P<sep>a|até|e)\s*(?P<a2>{_ART}))?"
    r"(?P<seg>\s*e\s+seguintes)?"
    r"(?:\s*,\s*caput)?"
    r"(?:\s*,\s*(?:§\s*(?P<par>\d{1,3})\s*[º°o]?|(?P<unico>[Pp]ar[áa]grafo\s+[úu]nico)))?"
    r"(?:\s*,\s*(?:inciso\s+)?(?P<inc>[IVXLC]{1,8}))?"
    r"(?:\s*,\s*(?:al[íi]nea\s+)?[\"“]?(?P<ali>[a-z])[\"”]?\)?)?"
    r"\s*\.?\s*$")


def _numero(texto: str) -> str:
    """'1.711' → '1711'; '5º' → '5'; '798 - A' → '798-A'."""
    t = re.sub(r"[\s.º°]", "", texto)
    t = re.sub(r"(?<=\d)o(?=-|$)", "", t)
    return t


_COMPOSTO = re.compile(rf"^\s*[Aa]rt\.?\s*(?P<a1>{_ART})(?P<resto>[^\d.].*|)$")
_PARTES = re.compile(
    r"\s*(?:,|;|\be\b|\ba\b|caput|§§?\s*\d{1,3}\s*[º°o]?|\d{1,3}\s*[º°]|[IVXLC]{1,8}\b|[a-z]\)|incisos?\b|al[íi]neas?\b|"
    r"par[áa]grafos?\b|[úu]nico\b|\((?:parte final|primeira parte|segunda parte|pena)\))\s*")


def _composto(artigo: str) -> list[Pedido] | None:
    """'art. 219, caput e parágrafo único', 'art. 13, I e II', 'art. 310, caput, I a III': várias partes de UM artigo
    viram a leitura do artigo inteiro. Mais de um artigo ('arts. 1.711, caput, e 1.715, caput') não entra."""
    m = _COMPOSTO.match(artigo or "")
    if not m:
        return None
    resto, pos = m["resto"], 0
    while pos < len(resto):
        p = _PARTES.match(resto, pos)
        if not p or p.end() == pos:
            return None
        pos = p.end()
    return [Pedido(_numero(m["a1"]))]


def pedidos(artigo: str, flexivel: bool = False) -> list[Pedido]:
    """Os artigos a ler: 'art. 6º, VIII', 'arts. 158 a 165', 'arts. 186 e 927', 'art. 914 e seguintes', 'art. 42,
    parágrafo único', 'art. 14, § 3º, II'. Intervalo, 'e' e 'e seguintes' só com o artigo inteiro. `flexivel` (o que a IA
    escreve): várias partes de um mesmo artigo viram o artigo inteiro."""
    m = _FORMATO.match(artigo or "")
    if not m:
        composto = _composto(artigo) if flexivel else None
        if composto:
            return composto
        raise ArtigoInvalido(f"formato de artigo que a conferência não lê: {artigo!r}")
    a1 = _numero(m["a1"])
    par = "único" if m["unico"] else m["par"]
    if m["a2"] and m["seg"]:
        raise ArtigoInvalido(f"formato de artigo que a conferência não lê: {artigo!r}")
    if m["a2"] or m["seg"]:
        if par or m["inc"] or m["ali"]:
            raise ArtigoInvalido(f"intervalo de artigos com parágrafo ou inciso: {artigo!r}")
        if m["seg"]:
            return [Pedido(a1)]
        a2 = _numero(m["a2"])
        if m["sep"] == "e":
            return [Pedido(a1), Pedido(a2)]
        if a1.isdigit() and a2.isdigit():
            i, f = int(a1), int(a2)
            if f < i:
                raise ArtigoInvalido(f"intervalo de artigos ao contrário: {artigo!r}")
            if f - i <= MAX_INTERVALO:
                return [Pedido(str(n)) for n in range(i, f + 1)]
        return [Pedido(a1), Pedido(a2)]
    return [Pedido(a1, par, m["inc"], m["ali"])]


# ------------------------------------------------------------------ a resposta
@dataclass
class Leitura:
    citacao: str
    ok: bool
    motivo: str | None = None            # por que não confere (vai para o advogado)
    texto: str = ""                      # o dispositivo (e o caput, se veio)
    urn: str | None = None
    fonte: str | None = None             # link do normas.leg.br
    acervo: str | None = None            # commit do acervo (12 primeiros)
    capturada_em: str | None = None      # data da captura do texto
    avisos: list[str] = field(default_factory=list)


def _norma_confere(fonte: dict, norma: dict) -> bool:
    urn = fonte.get("urn_lexml") or ""
    if ":constituicao:" in urn:          # o índice não traz URN da Constituição: confere pelo título
        return (norma.get("titulo") or "").strip() == (fonte.get("referencia") or "").strip()
    return bool(urn) and norma.get("urn") == urn


def julgar(fonte: dict, pedido: Pedido, resposta: dict) -> Leitura:
    """Puro: a resposta do `read` confere com a fonte do catálogo?"""
    norma = resposta.get("norma") or {}
    disp = resposta.get("dispositivo") or {}
    vig = (resposta.get("vigencia") or {}).get("estado")
    red = resposta.get("redacao") or {}
    online = ((resposta.get("vigencia_online") or {}).get("dispositivo") or {}).get("situacao") or ""
    sit = disp.get("situacao") or {}
    texto = "\n".join(x for x in (disp.get("caput"), disp.get("texto")) if x)
    leitura = Leitura(citacao=disp.get("citacao") or pedido.citacao(), ok=False, texto=texto, urn=norma.get("urn"),
                      fonte=resposta.get("fonte"), acervo=(red.get("commit_acervo") or "")[:12] or None,
                      capturada_em=red.get("capturada_em"), avisos=list(resposta.get("avisos") or []))
    if not _norma_confere(fonte, norma):
        leitura.motivo = (f"a norma achada ({norma.get('urn') or norma.get('titulo')}) não é a do catálogo "
                          f"({fonte.get('urn_lexml')})")
    elif norma.get("revogada") or vig in ("revogada", "sem_vigencia_na_fonte"):
        leitura.motivo = "a fonte dá a norma como revogada ou sem vigência"
    elif vig == "conflitante":
        leitura.motivo = "as fontes divergem sobre a vigência da norma"
    elif sit.get("revogado") or sit.get("vetado"):
        leitura.motivo = f"o dispositivo está {'revogado' if sit.get('revogado') else 'vetado'} segundo o próprio texto"
    elif "revogad" in online.lower():
        leitura.motivo = "o normas.leg.br ou o Senado registra o dispositivo como revogado"
    elif not (disp.get("texto") or "").strip():
        leitura.motivo = "o dispositivo veio sem texto"
    else:
        leitura.ok = True
    return leitura


def _normalizar(t: str) -> str:
    t = unicodedata.normalize("NFKC", t or "").replace("*", "")      # NFKC já troca "º" por "o"
    t = re.sub(r"(?<=\d)\s*[°o](?![a-z])", "o", t)                       # "§ 3 o" e "1°" (Planalto, grau) = "3º"
    t = re.sub(r"[“”«»]", '"', t)
    t = re.sub(r"[‘’`´]", "'", t)
    t = re.sub(r"[–—]", "-", t)
    t = re.sub(r"\s+([,;:.)])", r"\1", t)                                   # "caput ," = "caput,"
    return re.sub(r"\s+", " ", t).strip().casefold()


def impressao(texto: str) -> str:
    """sha256 do texto normalizado (sessão 19): a mesma redação com outro espaço, negrito ou aspas dá a mesma impressão;
    outra redação, outra impressão. É o que a vigilância das leis citadas compara de uma semana para a outra."""
    return hashlib.sha256(_normalizar(texto).encode("utf-8")).hexdigest()


_RETICENCIAS = re.compile(r"\s*(?:\[\s*(?:\.\.\.|…)\s*\]|\(\s*(?:\.\.\.|…)\s*\)|\.\.\.|…)\s*")


def trecho_no_texto(trecho: str | None, texto: str) -> bool:
    """O trecho citado está, literalmente, no texto (sem diferença de espaço, maiúscula, aspas, negrito)? As
    reticências ('[...]', '(...)', '...') separam pedaços, que precisam aparecer na ordem."""
    alvo = _normalizar(texto)
    pedacos = [p.strip(" \"'") for p in _RETICENCIAS.split(_normalizar(trecho or ""))]
    pedacos = [p for p in pedacos if p]
    if sum(len(p) for p in pedacos) < TRECHO_MIN:
        return False
    pos = 0
    for p in pedacos:
        i = alvo.find(p, pos)
        if i == -1:
            return False
        pos = i + len(p)
    return True


def norma_do_catalogo(fonte: dict) -> str:
    """O que vai no `read`: a referência do catálogo ('Lei nº 10.406/2002'); a Constituição pelo apelido."""
    if ":constituicao:" in (fonte.get("urn_lexml") or ""):
        return "constituição"
    ref = (fonte.get("referencia") or "").strip()
    if not re.fullmatch(r"(?:Lei Complementar|Lei|Decreto-Lei|Decreto) nº [\d.]+/\d{4}", ref):
        raise ArtigoInvalido(f"referência do catálogo fora do formato 'Lei nº N/AAAA': {ref!r}")
    return ref


def conferivel(fonte: dict | None) -> bool:
    return bool(fonte) and fonte.get("tipo") == "lei" and (fonte.get("verificacao") or {}).get("como") == "mcp_leis"


# ------------------------------------------------------------------ o adaptador
class Leis:
    def __init__(self, comando: list[str], executar=subprocess.run, tempo_s: int = TEMPO_S):
        self.comando, self._executar, self.tempo_s = comando, executar, tempo_s
        self._memoria: dict[tuple, dict] = {}

    @classmethod
    def do_ambiente(cls) -> "Leis | None":
        """`JURIDICO_LEIS=desligado` desliga. Senão liga se o `uvx` existir (fora dele: desligado, sem erro)."""
        if (os.environ.get("JURIDICO_LEIS") or "").strip().lower() in ("desligado", "0", "nao", "não"):
            return None
        uvx = shutil.which("uvx")
        return cls([uvx, "-q", pacote(), "read"]) if uvx else None

    def ler(self, norma: str, pedido: Pedido) -> dict | None:
        """A resposta do `read`, ou None quando o artigo não existe na norma."""
        chave = (norma, pedido)
        if chave in self._memoria:
            return self._memoria[chave]
        ambiente = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        try:
            r = self._executar([*self.comando, norma, *pedido.argumentos()], capture_output=True, timeout=self.tempo_s,
                               env=ambiente, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise LeisIndisponivel(f"o leis-mcp não respondeu ({type(e).__name__})") from e
        saida = (r.stdout or b"").decode("utf-8", "replace")
        if r.returncode != 0:
            erro = (r.stderr or b"").decode("utf-8", "replace")
            ultima = (erro.strip().splitlines() or [""])[-1][:200]
            if "não encontrado" in erro or "nao encontrado" in erro:
                self._guardar(chave, None)
                return None
            if "Não entendi a referência" in erro:
                raise ArtigoInvalido(f"o leis-mcp não entendeu a norma {norma!r}")
            if "formato não reconhecido" in erro:
                raise ArtigoInvalido("o acervo do MCP 'leis' não traz os artigos desta norma num formato legível: "
                                     "conferir no site oficial")
            raise LeisIndisponivel(f"o leis-mcp saiu com código {r.returncode}: {ultima}")
        try:
            dados = json.loads(saida)
        except json.JSONDecodeError as e:
            raise LeisIndisponivel("o leis-mcp devolveu uma resposta que não é JSON") from e
        self._guardar(chave, dados)
        return dados

    def atualizar_indice(self) -> bool:
        """`leis-mcp update` (sessão 19, vigilância das leis citadas): baixa o índice mais novo do acervo, se mudou. O
        texto de um artigo vem do índice instalado; sem isto, uma redação nova nunca apareceria. Devolve se rodou bem.
        Falha não para a vigilância: a leitura segue com o índice que já está aqui (e a vigência online continua)."""
        comando = [*self.comando[:-1], "update"] if self.comando and self.comando[-1] == "read" else None
        if comando is None:
            return False
        ambiente = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        try:
            r = self._executar(comando, capture_output=True, timeout=self.tempo_s * 4, env=ambiente, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return False
        if r.returncode == 0:
            self._memoria.clear()                      # o texto pode ter mudado: nada da memória vale mais
        return r.returncode == 0

    def _guardar(self, chave: tuple, dados: dict | None) -> None:
        if len(self._memoria) >= 256:          # servidor ligado por meses: a vigência pode mudar; o leis-mcp tem cache
            self._memoria.clear()
        self._memoria[chave] = dados

    def leitura(self, fonte: dict, p: Pedido) -> Leitura:
        resposta = self.ler(norma_do_catalogo(fonte), p)
        if resposta is None:
            return Leitura(citacao=p.citacao(), ok=False, motivo=f"{p.citacao()} não existe nesta norma")
        return julgar(fonte, p, resposta)

    def conferir(self, fonte: dict, artigo: str, flexivel: bool = False) -> list[Leitura]:
        """Lê cada artigo pedido e julga. Artigo inexistente vira Leitura com ok=False."""
        norma_do_catalogo(fonte)                       # referência fora do formato: erro antes de rodar qualquer coisa
        return [self.leitura(fonte, p) for p in pedidos(artigo, flexivel)]

    def conferir_afirmacao(self, fonte: dict, artigo: str | None, trecho: str | None) -> tuple[bool, str | None, Leitura | None]:
        """(verificada?, motivo se não, a leitura que confirmou). Nunca levanta por causa do texto da IA."""
        if not trecho or not trecho.strip():
            return False, "sem trecho citado para conferir no texto da lei", None
        try:
            lista = pedidos(artigo or "", flexivel=True)
            leituras = self.conferir(fonte, artigo or "", flexivel=True)
            ruins = [x for x in leituras if not x.ok]
            if ruins:
                return False, f"MCP 'leis': {ruins[0].motivo}", None
            for x in leituras:
                if trecho_no_texto(trecho, x.texto):
                    return True, None, x
            for p in lista:                            # o trecho traz o cabeçalho do parágrafo ou do inciso
                cima = p.acima()
                if cima:
                    x = self.leitura(fonte, cima)
                    if x.ok and trecho_no_texto(trecho, x.texto):
                        return True, None, x
        except ArtigoInvalido as e:
            return False, f"conferência automática: {e}", None
        return False, "MCP 'leis': o trecho citado não está no texto do artigo", None
