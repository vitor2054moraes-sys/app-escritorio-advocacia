"""Cofre: cifra segredos (texto) e arquivos com uma implementação TROCÁVEL (sessão 10).

Implementações:
- **`dpapi`** (padrão no Windows): o DPAPI do Windows (CryptProtectData), sem dependência. A chave deriva da conta do
  usuário do Windows: o arquivo copiado para outro computador ou aberto por outra conta não decifra. NÃO protege contra
  um programa malicioso rodando como o próprio usuário (esse consegue pedir a decifragem): é a mesma fronteira do
  navegador e do Gerenciador de Credenciais.
- **`aesgcm`** (padrão fora do Windows, para Linux e nuvem): AES-256-GCM (cifra autenticada: alterar 1 bit faz a
  abertura falhar) com uma CHAVE MESTRA de 32 bytes que nunca fica no banco. Ela vem de `JURIDICO_CHAVE_MESTRA` (base64)
  ou de um arquivo em `JURIDICO_CHAVE_MESTRA_ARQUIVO` (o "secret" montado pelo Docker/Kubernetes). Na nuvem quem guarda
  essa chave é o gerenciador de segredos/KMS. Para ter o KMS no caminho de cada dado, a mesma interface recebe uma
  implementação de "envelope": uma chave de dados por registro, cifrada pelo KMS e guardada junto. Usa a biblioteca
  `cryptography`, só onde é usada (o computador com Windows não precisa dela).

Escolha: `JURIDICO_COFRE=dpapi|aesgcm`; sem ela, `dpapi` no Windows e `aesgcm` nos outros sistemas. Sem a implementação
disponível o cofre RECUSA (`CofreIndisponivel`): nada é gravado sem cifra.

Formatos (cada valor diz quem o cifrou, então trocar o padrão não impede abrir o que já existe):
- texto: `"<nome>:<base64>"`, por exemplo `dpapi:…` ou `aesgcm:…`;
- bytes (arquivos e chaves): `b"JCF1" + nome + b":" + dados`. Sem esse cabeçalho é DPAPI puro (o formato de antes da
  sessão 10).
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import os
import secrets
import sys
from pathlib import Path
from typing import Protocol

ENTROPIA = b"app-advocacia/cofre/v1"  # amarra o dado a este app (DPAPI: entropia; AES-GCM: dado associado)
CABECALHO = b"JCF1"


class CofreIndisponivel(RuntimeError):
    """A implementação escolhida não funciona aqui (sem Windows para o DPAPI, sem chave mestra para o AES-GCM)."""


class Cofre(Protocol):
    nome: str

    def proteger(self, dados: bytes) -> bytes: ...

    def abrir(self, dados: bytes) -> bytes: ...


# ------------------------------------------------------------------ DPAPI (Windows)
class CofreDpapi:
    nome = "dpapi"

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise CofreIndisponivel("o DPAPI só existe no Windows: use JURIDICO_COFRE=aesgcm com JURIDICO_CHAVE_MESTRA")
        from ctypes import wintypes

        class _Blob(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

        self._Blob = _Blob
        self._crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        for f in (self._crypt32.CryptProtectData, self._crypt32.CryptUnprotectData):
            f.restype = wintypes.BOOL
        self._crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_Blob), wintypes.LPCWSTR, ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p,
            wintypes.DWORD, ctypes.POINTER(_Blob)]
        self._crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p,
            wintypes.DWORD, ctypes.POINTER(_Blob)]
        self._kernel32.LocalFree.argtypes = [ctypes.c_void_p]

    def _blob(self, dados: bytes):
        buf = (ctypes.c_ubyte * max(1, len(dados))).from_buffer_copy(dados or b"\0")
        return self._Blob(len(dados), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))), buf

    def _chamar(self, cifrar: bool, dados: bytes) -> bytes:
        entrada, _b1 = self._blob(dados)
        entropia, _b2 = self._blob(ENTROPIA)
        saida = self._Blob()
        sem_interface = 0x01  # CRYPTPROTECT_UI_FORBIDDEN
        if cifrar:
            ok = self._crypt32.CryptProtectData(ctypes.byref(entrada), "juridico", ctypes.byref(entropia), None, None,
                                                sem_interface, ctypes.byref(saida))
        else:
            ok = self._crypt32.CryptUnprotectData(ctypes.byref(entrada), None, ctypes.byref(entropia), None, None,
                                                  sem_interface, ctypes.byref(saida))
        if not ok:
            raise OSError(ctypes.get_last_error(), "DPAPI recusou (outro usuário/computador ou dado corrompido)")
        try:
            return ctypes.string_at(saida.pbData, saida.cbData)
        finally:
            self._kernel32.LocalFree(ctypes.cast(saida.pbData, ctypes.c_void_p))

    def proteger(self, dados: bytes) -> bytes:
        return self._chamar(True, dados)

    def abrir(self, dados: bytes) -> bytes:
        return self._chamar(False, dados)


# ------------------------------------------------------------------ AES-256-GCM (Linux, nuvem)
class CofreAesGcm:
    """Formato: versão (1 byte) + impressão da chave (4 bytes) + nonce aleatório (12 bytes) + texto cifrado com a tag.
    A impressão (SHA-256 da chave) só serve para dizer "chave mestra errada" em vez de um erro genérico."""
    nome = "aesgcm"
    VERSAO = b"\x01"

    def __init__(self, chave: bytes | None = None) -> None:
        chave = chave if chave is not None else _chave_mestra()
        if len(chave) != 32:
            raise CofreIndisponivel("a chave mestra do AES-GCM precisa ter 32 bytes (base64 de 32 bytes aleatórios)")
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        except ImportError as e:  # pragma: no cover - depende do ambiente
            raise CofreIndisponivel("o cofre aesgcm precisa da biblioteca 'cryptography' (requirements-linux.txt)") from e
        self._aes = AESGCM(chave)
        self._impressao = hashlib.sha256(chave).digest()[:4]

    def proteger(self, dados: bytes) -> bytes:
        nonce = secrets.token_bytes(12)          # 96 bits aleatórios por mensagem: nunca repete a mesma chave+nonce
        return self.VERSAO + self._impressao + nonce + self._aes.encrypt(nonce, dados, ENTROPIA)

    def abrir(self, dados: bytes) -> bytes:
        if dados[:1] != self.VERSAO or len(dados) < 1 + 4 + 12 + 16:
            raise ValueError("dado do cofre aesgcm em formato desconhecido")
        if dados[1:5] != self._impressao:
            raise ValueError("este dado foi cifrado com OUTRA chave mestra")
        from cryptography.exceptions import InvalidTag
        try:
            return self._aes.decrypt(dados[5:17], dados[17:], ENTROPIA)
        except InvalidTag as e:
            raise ValueError("dado do cofre alterado ou corrompido (a autenticação do AES-GCM falhou)") from e


def _chave_mestra() -> bytes:
    texto = os.environ.get("JURIDICO_CHAVE_MESTRA")
    arquivo = os.environ.get("JURIDICO_CHAVE_MESTRA_ARQUIVO")
    if not texto and arquivo:
        texto = Path(arquivo).read_text(encoding="ascii").strip()
    if not texto:
        raise CofreIndisponivel("defina JURIDICO_CHAVE_MESTRA (base64 de 32 bytes) ou JURIDICO_CHAVE_MESTRA_ARQUIVO; "
                                "gere uma com: python -m juridico chave-mestra")
    try:
        return base64.b64decode(texto, validate=True)
    except ValueError as e:                     # binascii.Error e texto não ASCII (ambos ValueError)
        raise CofreIndisponivel("JURIDICO_CHAVE_MESTRA não é base64 válido") from e


def nova_chave_mestra() -> str:
    return base64.b64encode(secrets.token_bytes(32)).decode("ascii")


# ------------------------------------------------------------------ escolha e roteamento
_IMPLEMENTACOES = {"dpapi": CofreDpapi, "aesgcm": CofreAesGcm}
_instancias: dict[str, Cofre] = {}


def nome_padrao() -> str:
    escolhido = os.environ.get("JURIDICO_COFRE", "").strip().lower()
    if escolhido and escolhido not in _IMPLEMENTACOES:
        raise CofreIndisponivel(f"JURIDICO_COFRE desconhecido: {escolhido!r} (use dpapi ou aesgcm)")
    return escolhido or ("dpapi" if sys.platform == "win32" else "aesgcm")


def obter(nome: str | None = None) -> Cofre:
    nome = nome or nome_padrao()
    if nome not in _instancias:
        if nome not in _IMPLEMENTACOES:
            raise ValueError(f"cofre desconhecido: {nome}")
        _instancias[nome] = _IMPLEMENTACOES[nome]()
    return _instancias[nome]


def esquecer() -> None:
    """Recarrega a escolha e a chave mestra (testes; troca de chave com o app parado)."""
    _instancias.clear()


def disponivel() -> bool:
    try:
        obter()
        return True
    except CofreIndisponivel:
        return False


def proteger(dados: bytes) -> bytes:
    c = obter()
    return CABECALHO + c.nome.encode("ascii") + b":" + c.proteger(dados)


def abrir(dados: bytes) -> bytes:
    if dados.startswith(CABECALHO):
        nome, _, resto = dados[len(CABECALHO):].partition(b":")
        return obter(nome.decode("ascii")).abrir(resto)
    return obter("dpapi").abrir(dados)          # arquivos e chaves gravados antes da sessão 10


def proteger_texto(texto: str) -> str:
    c = obter()
    return f"{c.nome}:" + base64.b64encode(c.proteger(texto.encode("utf-8"))).decode("ascii")


def abrir_texto(guardado: str | None) -> str | None:
    if guardado is None:
        return None
    nome, sep, corpo = guardado.partition(":")
    if not sep or nome not in _IMPLEMENTACOES:
        raise ValueError("valor do cofre em formato desconhecido")
    return obter(nome).abrir(base64.b64decode(corpo)).decode("utf-8")


def protegido(guardado: str | None) -> bool:
    return bool(guardado) and guardado.split(":", 1)[0] in _IMPLEMENTACOES and ":" in guardado
