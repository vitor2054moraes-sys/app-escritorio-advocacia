"""Triagem (módulo 1) — puro, sem I/O: área pelas palavras-chave, urgência e pseudonimização do relato.

- O catálogo é o `docs/areas.json` (rascunho para o advogado revisar): palavras em minúsculas e sem acento; casa
  palavra ou expressão INTEIRA (regra `normalizacao_palavras`). "presa" não casa com "empresa".
- A classificação é a 1ª passada: diz a área provável e a CONFIANÇA. Sem área clara, a equipe decide; a IA (módulo 3)
  refina depois. Nada aqui é decisão jurídica. Roda sobre o texto JÁ pseudonimizado: nome de gente ("Maria da Penha") e
  e-mail ("joao.preso@…") não viram palavra-chave (revisão de código, sessão 05).
- Urgência pelas regras 7 e 9 de docs/regras_do_agente.md: prisão, liminar, violência doméstica, audiência ou prazo em menos de 5 dias
  úteis → urgente; NA DÚVIDA SOBRE A DATA, URGENTE e pede a conferência. A data que conta é a da MESMA FRASE da palavra
  ("intimação" + outra data qualquer do relato não é a data da intimação). Dia útil quem conta é a calculadora
  (módulo 5): aqui o corte é de 7 dias CORRIDOS, que nunca deixa escapar um prazo de 5 dias úteis. Data sem ano: o ano
  que deixa a data mais perto de hoje, e "conferir a data".
- Pseudonimização (regra 12): a IA só lê o texto com marcadores. Sem modelo de reconhecimento de nomes instalado, os
  NOMES trocados são os que o próprio cliente listou (e o dele), sem depender de acento; os identificadores com formato
  (CPF, CNPJ, RG, e-mail, telefone, processo, placa, CEP, endereço com número, data de nascimento) saem por padrão de
  texto. Nome que o cliente não listar e dado de saúde ficam no texto: o advogado CONFERE o relato pseudonimizado antes
  de qualquer análise (módulo 3 só roda com a conferência).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta

from .documentos import cpf_valido

JANELA_URGENTE_DIAS = 7       # 5 dias úteis cabem em 7 corridos (sem feriado); com feriado, a calculadora confere
SEM_DATA = ("audiencia", "prazo_menor_5_dias")   # motivos que dependem de uma data


_MARCADOR = re.compile(r"\[[A-Z]+(?:_\d+)?\]")


def sem_acento(texto: str) -> str:
    s = unicodedata.normalize("NFKD", texto or "")
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def normalizar(texto: str) -> str:
    """Minúsculas, sem acento, só letras/números separados por um espaço (pontuação vira espaço). Os marcadores da
    pseudonimização ([EMPRESA_1], [PROCESSO_1]…) saem antes: "[EMPRESA_1]" não é a palavra "empresa"."""
    s = sem_acento(_MARCADOR.sub(" ", texto or "")).lower()
    s = re.sub(r"[^0-9a-z]+", " ", s)
    return f" {s.strip()} "        # espaços nas pontas: casar " palavra " é casar a palavra inteira


def _sem_ignorados(texto_normal: str, ignorar=()) -> str:
    for x in ignorar:
        alvo = normalizar(x)
        if alvo.strip():
            texto_normal = texto_normal.replace(alvo, " ")
    return texto_normal


def _achadas(texto_normal: str, palavras: list[str], ignorar=()) -> list[str]:
    """As palavras/expressões do catálogo que aparecem INTEIRAS no texto. `ignorar`: expressões tiradas antes
    ("prazo de tolerância" não é prazo processual)."""
    t = _sem_ignorados(texto_normal, ignorar)
    out = []
    for p in palavras:
        alvo = normalizar(p)
        if alvo.strip() and alvo in t:
            out.append(p)
    return out


# ------------------------------------------------------------------ área
@dataclass(frozen=True)
class Pontuacao:
    area: str
    palavras: tuple[str, ...]

    @property
    def pontos(self) -> int:
        return len(self.palavras)


@dataclass(frozen=True)
class Classificacao:
    area: str | None                  # None = nenhuma palavra do catálogo: a equipe decide
    confianca: str | None             # 'alta' | 'media' | 'baixa' (None sem área)
    ranking: tuple[Pontuacao, ...]    # as áreas com pelo menos uma palavra, da maior para a menor
    empate_com: tuple[str, ...] = ()  # áreas com os mesmos pontos da primeira
    motivo: str = ""


def classificar_area(relato: str, catalogo: dict) -> Classificacao:
    """Pontos = quantas palavras/expressões DIFERENTES da área aparecem no relato.
    - alta: 2+ palavras e pelo menos o dobro da 2ª colocada;
    - média: a 1ª ganha sozinha, sem essa folga;
    - baixa: empate na frente ou só uma palavra;
    - sem área: nenhuma palavra."""
    t = normalizar(relato)
    ranking = []
    for a in catalogo["areas"]:
        achou = _achadas(t, a.get("palavras_chave", []))
        if achou:
            ranking.append(Pontuacao(a["codigo"], tuple(achou)))
    ordem = {a["codigo"]: i for i, a in enumerate(catalogo["areas"])}
    ranking.sort(key=lambda p: (-p.pontos, ordem[p.area]))
    if not ranking:
        return Classificacao(None, None, (), motivo="nenhuma palavra-chave do catálogo no relato")
    primeiro = ranking[0]
    empate = tuple(p.area for p in ranking[1:] if p.pontos == primeiro.pontos)
    segundo = ranking[1].pontos if len(ranking) > 1 else 0
    if empate:
        conf, motivo = "baixa", f"empate com {', '.join(empate)}"
    elif primeiro.pontos == 1:
        conf, motivo = "baixa", "só uma palavra-chave"
    elif primeiro.pontos >= 2 * max(segundo, 1):
        conf, motivo = "alta", f"{primeiro.pontos} palavras-chave, folga sobre a 2ª área"
    else:
        conf, motivo = "media", f"{primeiro.pontos} contra {segundo} da 2ª área"
    return Classificacao(primeiro.area, conf, tuple(ranking), empate, motivo)


# ------------------------------------------------------------------ urgência
_DATA = re.compile(r"(?<![\d/.-])(\d{1,2})[/.-](\d{1,2})(?:[/.-](\d{4}|\d{2}))?(?![\d/])")
# fim de frase: . ! ? ; ou quebra de linha — mas não o ponto ENTRE dígitos (12.11.2026, R$ 4.000)
_FRASE = re.compile(r"(?<!\d)[.!?;]+(?!\d)|\n+")


def _datas(texto: str, hoje: date) -> list[tuple[date, bool]]:
    """(data, ano_suposto). Sem ano: o ano (passado, este ou o próximo) que deixa a data mais perto de hoje — em
    03/01, "18/12" é o de dezembro passado. Data impossível é ignorada."""
    out = []
    for d, m, a in _DATA.findall(texto or ""):
        if a:
            ano = int(a) + (2000 if len(a) == 2 else 0)
            try:
                out.append((date(ano, int(m), int(d)), False))
            except ValueError:
                continue
            continue
        candidatas = []
        for ano in (hoje.year - 1, hoje.year, hoje.year + 1):
            try:
                candidatas.append(date(ano, int(m), int(d)))
            except ValueError:
                continue
        if candidatas:
            out.append((min(candidatas, key=lambda x: abs((x - hoje).days)), True))
    return out


def datas_do_relato(relato: str, hoje: date) -> list[date]:
    """Datas escritas como dd/mm/aaaa, dd/mm/aa ou dd/mm. Data impossível é ignorada."""
    return [d for d, _ in _datas(relato, hoje)]


@dataclass(frozen=True)
class Urgencia:
    nivel: str                                    # 'nenhuma' | 'atencao' | 'urgente'
    motivos: tuple[str, ...]                      # ids do catálogo: 'prisao', 'audiencia', ...
    conferir_data: bool = False                   # a urgência depende de uma data que ninguém conferiu ainda
    explicacao: tuple[str, ...] = field(default_factory=tuple)


def _avaliar_frases(relato: str, palavras: list[str], ignorar, hoje: date) -> tuple[str, bool, str]:
    """Para audiência e prazo: olha cada FRASE que tem a palavra e as datas DESSA frase.
    → (nível, conferir, explicação). Qualquer frase urgente torna urgente."""
    piores: list[tuple[int, bool, str]] = []       # (0 urgente | 1 atenção, conferir, explicação)
    for frase in _FRASE.split(relato or ""):
        if not _achadas(normalizar(frase), palavras, ignorar):
            continue
        datas = _datas(frase, hoje)
        futuras = sorted((d, sup) for d, sup in datas if d >= hoje)
        if futuras and (futuras[0][0] - hoje).days <= JANELA_URGENTE_DIAS:
            dias = (futuras[0][0] - hoje).days
            piores.append((0, True, f"data em {dias} dia(s) corrido(s) — conferir na calculadora"))
        elif futuras:
            dias = (futuras[0][0] - hoje).days
            piores.append((1, futuras[0][1], f"data em {dias} dias corridos" + (" (ano suposto: conferir)" if futuras[0][1] else "")))
        else:                                       # sem data na frase, ou só data passada: na dúvida, urgente (regra 9)
            piores.append((0, True, "sem data futura na frase — conferir a data (na dúvida, urgente)"))
    if not piores:                                  # a palavra só aparece cortada entre frases: trate como sem data
        return "urgente", True, "conferir a data (na dúvida, urgente)"
    piores.sort(key=lambda x: x[0])
    nivel = "urgente" if piores[0][0] == 0 else "atencao"
    return nivel, any(c for _, c, _ in piores), piores[0][2]


def detectar_urgencia(relato: str, catalogo: dict, hoje: date) -> Urgencia:
    t = normalizar(relato)
    urgs = {u["id"]: u for u in catalogo.get("urgencias", [])}
    achados = {uid: _achadas(t, u.get("palavras", []), u.get("ignorar", [])) for uid, u in urgs.items()}
    achados = {k: v for k, v in achados.items() if v}
    if not achados:
        return Urgencia("nenhuma", ())
    nivel, motivos, explic, conferir = "atencao", [], [], False
    for uid, palavras in achados.items():
        nome = urgs[uid].get("nome", uid)
        motivos.append(uid)
        if uid not in SEM_DATA:                    # prisão, liminar, violência doméstica: urgente sempre
            nivel = "urgente"
            explic.append(f"{nome}: {', '.join(palavras)}")
            continue
        n, conf, texto = _avaliar_frases(relato, urgs[uid].get("palavras", []), urgs[uid].get("ignorar", []), hoje)
        if n == "urgente":
            nivel = "urgente"
        conferir = conferir or conf
        explic.append(f"{nome}: {texto}")
    return Urgencia(nivel, tuple(dict.fromkeys(motivos)), conferir, tuple(explic))


# ------------------------------------------------------------------ pseudonimização
def _so_digitos(s: str) -> str:
    return re.sub(r"\D", "", s)


_EMAIL = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){1,8}")   # limitado: sem custo quadrático
_PROCESSO = re.compile(r"(?<!\d)\d{7}-?\d{2}\.?\d{4}\.?\d\.?\d{2}\.?\d{4}(?!\d)")
_CNPJ = re.compile(r"(?<!\d)\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}(?!\d)")
_CPF = re.compile(r"(?<![\d.])\d{3}[.\s]?\d{3}[.\s]?\d{3}[-.\s]?\d{2}(?![\d])")
_RG_ROTULO = re.compile(r"(\bRG\b\.?\s*(?:n[º°o.]*\s*)?[:\-]?\s*)([\dxX][\d.\-xX]{4,13}[\dxX])", re.IGNORECASE)
_RG_PONTOS = re.compile(r"(?<![\d.])\d{1,2}\.\d{3}\.\d{3}-?[\dxX](?![\d])")
_CELULAR = re.compile(r"(?<![\d/])(?:\+?55[\s-]?)?(?:\(?0?\d{2}\)?[\s-]?)?9\s?\d{4}[\s.-]?\d{4}(?![\d/])")
_FIXO_DDD = re.compile(r"(?<![\d/])(?:\+?55[\s-]?)?\(?0?\d{2}\)?[\s-]?[2-5]\d{3}[\s.-]?\d{4}(?![\d/])")
_FIXO = re.compile(r"(?<![\d/.-])[2-5]\d{3}-\d{4}(?![\d/-])")
_PLACA = re.compile(r"\b[A-Z]{3}-?\d[A-Z0-9]\d{2}\b", re.IGNORECASE)
_CEP = re.compile(r"(?:\bCEP\s*:?\s*)?(?<!\d)\d{5}-\d{3}(?!\d)|\bCEP\s*:?\s*\d{8}\b", re.IGNORECASE)
_ENDERECO = re.compile(
    r"\b(?:rua|r\.|avenida|av\.?|travessa|tv\.|alameda|al\.|rodovia|estrada|pra[cç]a|largo|servid[aã]o|vila)\s+"
    r"[^\n,;]{2,60}?,?\s*(?:n[º°o.]*\s*)?\d{1,5}[A-Za-z]?\b"
    r"(?:\s*[,-]?\s*(?:ap(?:to|artamento)?\.?|bloco|bl\.?|casa|sala|conj(?:unto)?\.?)\s*\d+[A-Za-z]?)*",
    re.IGNORECASE)
_NASCIMENTO = re.compile(r"(\b(?:nascid[oa]\s+(?:em|no\s+dia)\s+|data\s+de\s+nascimento\s*:?\s*|nasci\s+em\s+))"
                         r"(\d{1,2}/\d{1,2}/\d{2,4})", re.IGNORECASE)
_ANO_ANO = re.compile(r"(?:19|20)\d{2}-(?:19|20)\d{2}")
_SUFIXOS_PJ = re.compile(r"[\s,]+(?:ltda\.?|s\.?\s?/?a\.?|me|epp|eireli|cia\.?|companhia|s/s)\s*$", re.IGNORECASE)
_TITULO = r"(?:Sr|Sra|Srta|Dr|Dra|Dona|Seu|senhor|senhora|doutor|doutora)\.?\s+"
_VARIANTES = {"a": "aáàâãä", "e": "eéèêë", "i": "iíìîï", "o": "oóòôõö", "u": "uúùûü", "c": "cç", "n": "nñ"}
_MAIUSCULAS_INICIO = "A-ZÀ-ÖØ-Þ"


@dataclass(frozen=True)
class Envolvido:
    nome: str
    tipo: str = "pessoa"          # 'pessoa' | 'empresa'


@dataclass
class Pseudonimizado:
    texto: str
    mapa: dict[str, tuple[str, str]]          # marcador → (tipo, valor original)
    nao_achados: tuple[str, ...] = ()         # nomes listados pelo cliente que não aparecem no relato

    def contagem(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for tipo, _ in self.mapa.values():
            out[tipo] = out.get(tipo, 0) + 1
        return out


def _classe(ch: str, so_maiuscula: bool = False) -> str:
    """Uma letra que casa com ou sem acento (e maiúscula/minúscula, salvo `so_maiuscula`)."""
    base = sem_acento(ch).lower()
    if base in _VARIANTES:
        letras = _VARIANTES[base].upper() if so_maiuscula else _VARIANTES[base] + _VARIANTES[base].upper()
        return f"[{letras}]"
    if base.isalpha():
        return f"[{base.upper()}]" if so_maiuscula else f"[{base}{base.upper()}]"
    return re.escape(ch)


def _palavra(p: str, inicial_maiuscula: bool = False) -> str:
    return "".join(_classe(ch, so_maiuscula=inicial_maiuscula and i == 0) for i, ch in enumerate(p))


def _padrao(palavras: list[str], inicial_maiuscula: bool = False, isolado: bool = False) -> re.Pattern | None:
    """As palavras em sequência, inteiras, sem depender de acento. `inicial_maiuscula`: só com a 1ª letra maiúscula
    (forma curta: "clara" na frase "ficou clara" não é a "Clara"). `isolado`: a forma curta não pode ser o começo de
    OUTRO nome ("Maria" de "Maria Pereira", que não é a cliente "Maria Souza")."""
    partes = [p for p in palavras if p]
    if not partes or len("".join(partes)) < 2:
        return None
    corpo = r"\s+".join(_palavra(p, inicial_maiuscula) for p in partes)
    depois = rf"(?!\s+[{_MAIUSCULAS_INICIO}])" if isolado else ""
    return re.compile(rf"(?<![\w]){corpo}(?![\w]){depois}")


def _formas(nome: str, tipo: str, primeiros: list[str], ultimos: list[str]) -> list[tuple[re.Pattern, bool, int]]:
    """As formas do nome a procurar, da mais longa para a mais curta: (padrão, com_titulo). Pessoa: o nome completo, o
    1º + o último e, sozinhos, o 1º nome (isolado) e o sobrenome depois de "Sr./Dona/Dr."; empresa: o nome completo e
    o nome sem "Ltda/S.A./ME" — com uma palavra só, exige a inicial maiúscula ("é claro que" não é a "Claro S.A.").
    O 3º valor é a ordem de aplicação: 0 nome completo, 1 forma reduzida, 2 forma curta."""
    partes = nome.split()
    formas: list[tuple[re.Pattern, bool, int]] = []

    def por(padrao, ordem, titulo=False):
        if padrao is not None:
            formas.append((padrao, titulo, ordem))

    por(_padrao(partes), 0)
    if tipo == "empresa":
        base = _SUFIXOS_PJ.sub("", nome).split()
        if base and base != partes:
            por(_padrao(base, inicial_maiuscula=len(base) == 1), 1)
        return formas
    if len(partes) >= 3:
        por(_padrao([partes[0], partes[-1]]), 1)
    primeiro, ultimo = partes[0], partes[-1]
    if len(partes) > 1 and len(primeiro) >= 3 and primeiros.count(sem_acento(primeiro).lower()) == 1:
        por(_padrao([primeiro], inicial_maiuscula=True, isolado=True), 2)
    if len(partes) > 1 and len(ultimo) >= 4 and ultimos.count(sem_acento(ultimo).lower()) == 1:
        corpo = _palavra(ultimo, inicial_maiuscula=True)
        por(re.compile(rf"(\b{_TITULO}){corpo}(?![\w])"), 2, titulo=True)
    return formas


def pseudonimizar(texto: str, envolvidos: list[Envolvido] | tuple = (), nome_cliente: str | None = None,
                  cliente_empresa: bool = False) -> Pseudonimizado:
    """Troca os identificadores por marcadores numerados por tipo. O MESMO valor vira o MESMO marcador (número: pelos
    dígitos — "529.982.247-25" e "52998224725" são o mesmo CPF). Nomes: o do cliente vira [CLIENTE] (empresa, se o
    cliente é PJ); os listados viram [PESSOA_n]/[EMPRESA_n], numerados na ordem em que o cliente listou, e só os que
    aparecem no texto."""
    mapa: dict[str, tuple[str, str]] = {}
    por_valor: dict[tuple[str, str], str] = {}
    cont: dict[str, int] = {}

    def marcador(tipo: str, prefixo: str, valor: str, fixo: str | None = None, chave: str | None = None) -> str:
        k = (tipo, chave if chave is not None else valor.casefold())
        if k in por_valor:
            return por_valor[k]
        if fixo:
            m = f"[{fixo}]"
        else:
            cont[prefixo] = cont.get(prefixo, 0) + 1
            m = f"[{prefixo}_{cont[prefixo]}]"
        por_valor[k] = m
        mapa[m] = (tipo, valor)
        return m

    def numero(tipo: str, prefixo: str):
        return lambda mt: marcador(tipo, prefixo, mt.group(0), chave=_so_digitos(mt.group(0)))

    def cpf_ou_celular(mt):
        d = _so_digitos(mt.group(0))
        if not cpf_valido(d) and d[2] == "9":        # 11 dígitos que não são CPF e parecem DDD + celular
            return mt.group(0)                       # fica para o padrão de telefone
        return marcador("cpf", "CPF", mt.group(0), chave=d)

    def fixo_sem_ddd(mt):
        if _ANO_ANO.fullmatch(mt.group(0)):          # "2021-2023" é período, não telefone
            return mt.group(0)
        return marcador("telefone", "TELEFONE", mt.group(0), chave=_so_digitos(mt.group(0)))

    s = texto or ""
    s = _EMAIL.sub(lambda mt: marcador("email", "EMAIL", mt.group(0)), s)
    s = _PROCESSO.sub(numero("processo", "PROCESSO"), s)
    s = _CNPJ.sub(numero("cnpj", "CNPJ"), s)
    s = _CPF.sub(cpf_ou_celular, s)
    s = _RG_ROTULO.sub(lambda mt: mt.group(1) + marcador("outro", "RG", mt.group(2), chave=_so_digitos(mt.group(2))), s)
    s = _RG_PONTOS.sub(numero("outro", "RG"), s)
    s = _CELULAR.sub(numero("telefone", "TELEFONE"), s)
    s = _FIXO_DDD.sub(numero("telefone", "TELEFONE"), s)
    s = _FIXO.sub(fixo_sem_ddd, s)
    s = _PLACA.sub(lambda mt: marcador("placa", "PLACA", mt.group(0), chave=re.sub(r"\W", "", mt.group(0)).upper()), s)
    s = _CEP.sub(lambda mt: marcador("endereco", "CEP", mt.group(0), chave=_so_digitos(mt.group(0))), s)
    s = _ENDERECO.sub(lambda mt: marcador("endereco", "ENDERECO", mt.group(0)), s)
    s = _NASCIMENTO.sub(lambda mt: mt.group(1) + marcador("outro", "NASCIMENTO", mt.group(2)), s)

    # ---- nomes: troca primeiro por um sinal provisório (o nome mais longo antes), numera depois, na ordem da lista
    nomes: list[tuple[str, str, str | None, str]] = []      # (nome, tipo, marcador fixo, prefixo)
    if nome_cliente and nome_cliente.strip():
        nomes.append((" ".join(nome_cliente.split()), "empresa" if cliente_empresa else "pessoa", "CLIENTE", "CLIENTE"))
    for e in envolvidos:
        if e.nome and e.nome.strip():
            nomes.append((" ".join(e.nome.split()), e.tipo, None, "EMPRESA" if e.tipo == "empresa" else "PESSOA"))
    primeiros = [sem_acento(n[0].split()[0]).lower() for n in nomes if n[1] == "pessoa"]
    ultimos = [sem_acento(n[0].split()[-1]).lower() for n in nomes if n[1] == "pessoa"]
    todas = []                                     # (ordem da forma, -tamanho do nome, índice, padrão, com_titulo)
    for i, (nome, tipo, _fixo, _prefixo) in enumerate(nomes):
        for padrao, titulo, ordem in _formas(nome, tipo, primeiros, ultimos):
            todas.append((ordem, -len(nome), i, padrao, titulo))
    todas.sort(key=lambda x: (x[0], x[1]))         # completos antes; entre eles, o nome mais longo antes
    achados: set[int] = set()
    for _, _, i, padrao, titulo in todas:
        sinal = f"\x00{i}\x00"
        if titulo:
            novo = padrao.sub(lambda mt, sinal=sinal: mt.group(1) + sinal, s)
        else:
            novo = padrao.sub(sinal, s)
        if novo != s:
            achados.add(i)
            s = novo
    for i, (nome, tipo, fixo, prefixo) in enumerate(nomes):
        if i in achados:
            s = s.replace(f"\x00{i}\x00", marcador(tipo, prefixo, nome, fixo))
    nao_achados = tuple(n[0] for i, n in enumerate(nomes) if i not in achados and n[2] is None)
    return Pseudonimizado(s, mapa, nao_achados)
