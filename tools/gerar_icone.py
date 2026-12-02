"""Gera o ícone do atalho (`juridico/recursos/juridico.ico`): uma balança branca num quadrado azul de cantos redondos.

Só a biblioteca padrão (zlib + struct): PNG feito à mão, dentro de um ICO (o Windows aceita PNG no ICO desde o Vista).
Antisserrilhado por supersampling 4×4.

    py -3.12 tools/gerar_icone.py
"""
from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
SAIDA = RAIZ / "juridico" / "recursos" / "juridico.ico"
FUNDO = (31, 58, 95)        # azul escuro
TINTA = (255, 255, 255)


def _dentro_retangulo_redondo(x, y, x0, y0, x1, y1, r) -> bool:
    if not (x0 <= x <= x1 and y0 <= y <= y1):
        return False
    cx = min(max(x, x0 + r), x1 - r)
    cy = min(max(y, y0 + r), y1 - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def _segmento(x, y, ax, ay, bx, by, largura) -> bool:
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(x - (ax + t * dx), y - (ay + t * dy)) <= largura / 2


def _prato(x, y, cx, topo, raio) -> bool:
    """Meia-lua (o prato da balança): metade de baixo de um círculo, com o "fio" em V até o braço."""
    base = topo + raio * 0.9
    meia_lua = y >= base and (x - cx) ** 2 + (y - base) ** 2 <= raio ** 2 and y <= base + raio * 0.55
    fio = _segmento(x, y, cx, topo, cx - raio * 0.85, base, 0.022) or _segmento(x, y, cx, topo, cx + raio * 0.85, base, 0.022)
    return meia_lua or fio


def _tinta(x: float, y: float) -> bool:
    """Coordenadas de 0 a 1. A balança: coluna, braço, dois pratos e a base."""
    return (_segmento(x, y, 0.5, 0.22, 0.5, 0.78, 0.06)              # coluna
            or _segmento(x, y, 0.2, 0.30, 0.8, 0.30, 0.05)           # braço
            or (x - 0.5) ** 2 + (y - 0.21) ** 2 <= 0.045 ** 2         # pino no topo
            or _segmento(x, y, 0.32, 0.80, 0.68, 0.80, 0.07)          # base
            or _prato(x, y, 0.22, 0.30, 0.15)
            or _prato(x, y, 0.78, 0.30, 0.15))


def _pixels(n: int, amostras: int = 4) -> bytes:
    linhas = []
    for py in range(n):
        linha = bytearray([0])               # filtro "nenhum" do PNG
        for px in range(n):
            fundo = tinta = 0
            for sy in range(amostras):
                for sx in range(amostras):
                    x = (px + (sx + 0.5) / amostras) / n
                    y = (py + (sy + 0.5) / amostras) / n
                    if _dentro_retangulo_redondo(x, y, 0.02, 0.02, 0.98, 0.98, 0.18):
                        fundo += 1
                        tinta += _tinta(x, y)
            total = amostras * amostras
            if not fundo:
                linha += bytes((0, 0, 0, 0))
                continue
            f = tinta / fundo
            cor = tuple(round(FUNDO[i] * (1 - f) + TINTA[i] * f) for i in range(3))
            linha += bytes((*cor, round(255 * fundo / total)))
        linhas.append(bytes(linha))
    return b"".join(linhas)


def _png(n: int) -> bytes:
    def bloco(tipo: bytes, dados: bytes) -> bytes:
        return struct.pack(">I", len(dados)) + tipo + dados + struct.pack(">I", zlib.crc32(tipo + dados) & 0xFFFFFFFF)
    cab = struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0)       # 8 bits, RGBA
    return b"\x89PNG\r\n\x1a\n" + bloco(b"IHDR", cab) + bloco(b"IDAT", zlib.compress(_pixels(n), 9)) + bloco(b"IEND", b"")


def gerar(destino: Path = SAIDA, tamanhos=(16, 32, 48, 256)) -> Path:
    imagens = [_png(n) for n in tamanhos]
    cab = struct.pack("<HHH", 0, 1, len(imagens))
    deslocamento = 6 + 16 * len(imagens)
    dirs, dados = b"", b""
    for n, img in zip(tamanhos, imagens):
        dirs += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(img), deslocamento + len(dados))
        dados += img
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(cab + dirs + dados)
    return destino


if __name__ == "__main__":
    print(gerar())
