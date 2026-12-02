"""Cofre local: protege segredos com o DPAPI do Windows (CryptProtectData), sem dependência nova.

O DPAPI cifra com uma chave derivada da conta do usuário do Windows: o arquivo copiado para outro
computador ou aberto por outro usuário não decifra. NÃO protege contra um programa malicioso rodando
como o próprio usuário (esse consegue pedir a decifragem) — é a mesma fronteira do navegador e do
Gerenciador de Credenciais do Windows. Usado para as chaves do app: a que assina a auditoria e a dos HMAC de
identificadores (e-mail nas tentativas de login, CPF/CNPJ do cliente).

Formato texto: "dpapi:<base64>". Fora do Windows (não é o caso deste app) cai em "semdpapi:<base64>",
sem cifra, e `disponivel()` avisa.
"""
from __future__ import annotations

import base64
import ctypes
import sys

ENTROPIA = b"app-advocacia/cofre/v1"  # amarra o blob a este app (outro programa com DPAPI precisa saber)
_DPAPI = sys.platform == "win32"

if _DPAPI:
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _crypt32.CryptProtectData.argtypes = [ctypes.POINTER(_Blob), wintypes.LPCWSTR, ctypes.POINTER(_Blob),
                                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    _crypt32.CryptProtectData.restype = wintypes.BOOL
    _crypt32.CryptUnprotectData.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob),
                                            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _SEM_INTERFACE = 0x01  # CRYPTPROTECT_UI_FORBIDDEN

    def _blob(dados: bytes):
        buf = (ctypes.c_ubyte * max(1, len(dados))).from_buffer_copy(dados or b"\0")
        return _Blob(len(dados), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))), buf

    def _chamar(funcao, dados: bytes) -> bytes:
        entrada, _b1 = _blob(dados)
        entropia, _b2 = _blob(ENTROPIA)
        saida = _Blob()
        if funcao is _crypt32.CryptProtectData:
            ok = funcao(ctypes.byref(entrada), "juridico", ctypes.byref(entropia), None, None, _SEM_INTERFACE,
                        ctypes.byref(saida))
        else:
            ok = funcao(ctypes.byref(entrada), None, ctypes.byref(entropia), None, None, _SEM_INTERFACE,
                        ctypes.byref(saida))
        if not ok:
            raise OSError(ctypes.get_last_error(), "DPAPI recusou (outro usuário/computador ou dado corrompido)")
        try:
            return ctypes.string_at(saida.pbData, saida.cbData)
        finally:
            _kernel32.LocalFree(ctypes.cast(saida.pbData, ctypes.c_void_p))


def disponivel() -> bool:
    return _DPAPI


def proteger(dados: bytes) -> bytes:
    return _chamar(_crypt32.CryptProtectData, dados) if _DPAPI else dados


def abrir(dados: bytes) -> bytes:
    return _chamar(_crypt32.CryptUnprotectData, dados) if _DPAPI else dados


def proteger_texto(texto: str) -> str:
    prefixo = "dpapi:" if _DPAPI else "semdpapi:"
    return prefixo + base64.b64encode(proteger(texto.encode("utf-8"))).decode("ascii")


def abrir_texto(guardado: str | None) -> str | None:
    if guardado is None:
        return None
    if guardado.startswith("dpapi:"):
        return abrir(base64.b64decode(guardado[6:])).decode("utf-8")
    if guardado.startswith("semdpapi:"):
        return base64.b64decode(guardado[9:]).decode("utf-8")
    raise ValueError("valor do cofre em formato desconhecido")


def protegido(guardado: str | None) -> bool:
    return bool(guardado) and guardado.startswith(("dpapi:", "semdpapi:"))
