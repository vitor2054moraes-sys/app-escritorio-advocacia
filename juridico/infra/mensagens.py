r"""Mensagens para as pessoas (link de "esqueci a senha", aviso de cadastro repetido).

- **Caixa de saída local** (padrão, enquanto o e-mail não está configurado): cada mensagem vira um arquivo em
  `%LOCALAPPDATA%\AppAdvocacia\caixa-de-saida` — fora do OneDrive e do git, só quem usa este computador vê.
- **E-mail (SMTP)**, quando o `.env` da pasta local tem SMTP_HOST, SMTP_PORTA, SMTP_USUARIO, SMTP_SENHA e
  SMTP_REMETENTE: TLS OBRIGATÓRIO (STARTTLS; sem TLS, não envia). Quem grava o `.env` é o usuário.
O conteúdo da mensagem nunca vai para o log nem para a auditoria (pode ter um link de uso único).
"""
from __future__ import annotations

import itertools
import secrets
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path

from . import relogio


@dataclass(frozen=True)
class Mensagem:
    para: str
    assunto: str
    corpo: str


_ORDEM = itertools.count()   # desempate: duas mensagens no mesmo instante ficam na ordem em que foram enviadas


class CaixaLocal:
    """Texto claro de propósito (é para a pessoa ler e clicar), mas só por RETENCAO_DIAS: a cada envio, o que for
    mais velho sai. `esquecer` apaga as cópias para um e-mail (anonimização LGPD)."""
    nome = "caixa de saída local"
    RETENCAO_DIAS = 7

    def __init__(self, pasta: Path):
        self.pasta = pasta

    def _limpar_velhas(self) -> None:
        limite = relogio.agora().timestamp() - self.RETENCAO_DIAS * 86400
        for a in self.pasta.glob("*.txt"):
            try:
                if a.stat().st_mtime < limite:
                    a.unlink()
            except OSError:
                pass

    def esquecer(self, email: str) -> None:
        if not self.pasta.exists():
            return
        alvo = f"Para: {email}"
        for a in self.pasta.glob("*.txt"):
            try:
                if a.read_text(encoding="utf-8").splitlines()[:1] == [alvo]:
                    a.unlink()
            except (OSError, UnicodeDecodeError):
                pass

    def enviar(self, m: Mensagem) -> None:
        self.pasta.mkdir(parents=True, exist_ok=True)
        self._limpar_velhas()
        carimbo = relogio.agora().strftime("%Y%m%d-%H%M%S-%f")
        arq = self.pasta / f"{carimbo}-{next(_ORDEM):06d}-{secrets.token_hex(3)}.txt"
        arq.write_text(f"Para: {m.para}\nAssunto: {m.assunto}\n\n{m.corpo}\n", encoding="utf-8")


class Smtp:
    nome = "e-mail"

    def __init__(self, host: str, porta: int, usuario: str, senha: str, remetente: str):
        self.host, self.porta, self.usuario, self._senha, self.remetente = host, porta, usuario, senha, remetente

    def enviar(self, m: Mensagem) -> None:
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = self.remetente, m.para, m.assunto
        msg.set_content(m.corpo)
        with smtplib.SMTP(self.host, self.porta, timeout=20) as s:
            s.starttls(context=ssl.create_default_context())     # sem TLS, levanta erro e não envia
            s.login(self.usuario, self._senha)
            s.send_message(msg)


def _ler_env(arq: Path) -> dict:
    if not arq.exists():
        return {}
    valores = {}
    for linha in arq.read_text(encoding="utf-8").splitlines():
        if "=" in linha and not linha.strip().startswith("#"):
            k, v = linha.split("=", 1)
            valores[k.strip()] = v.strip().strip("'\"")
    return valores


def entregador(raiz_local: Path):
    env = _ler_env(raiz_local / ".env")
    if env.get("SMTP_HOST"):
        return Smtp(env["SMTP_HOST"], int(env.get("SMTP_PORTA", "587")), env.get("SMTP_USUARIO", ""),
                    env.get("SMTP_SENHA", ""), env.get("SMTP_REMETENTE", env.get("SMTP_USUARIO", "")))
    return CaixaLocal(raiz_local / "caixa-de-saida")
