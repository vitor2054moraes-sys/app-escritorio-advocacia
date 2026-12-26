"""A agenda no formato iCalendar (RFC 5545), que o Google Agenda, o Outlook e o celular importam — puro, sem rede.

O arquivo sai do escritório e vai parar na conta de e-mail de alguém. Por isso cada compromisso leva só "Prazo", o número
interno do caso e a área: nem cliente, nem número do processo, nem a descrição que a equipe escreveu.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta


@dataclass(frozen=True)
class Compromisso:
    id: str                 # estável: importar de novo atualiza, em vez de duplicar
    dia: date
    titulo: str
    detalhe: str
    avisar_dias: tuple[int, ...] = (3, 1)


def _texto(s: str) -> str:
    s = "".join(c for c in s if c == "\n" or ord(c) >= 32)
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _dobrar(linha: str) -> str:
    """No máximo 75 bytes por linha; a continuação começa com um espaço. Não corta um caractere ao meio."""
    partes, atual, tamanho = [], "", 0
    for c in linha:
        n = len(c.encode("utf-8"))
        if tamanho + n > (75 if not partes else 74):
            partes.append(atual)
            atual, tamanho = "", 0
        atual += c
        tamanho += n
    partes.append(atual)
    return "\r\n ".join(partes)


def gerar(compromissos: list[Compromisso], agora: datetime, nome: str = "Prazos do escritório") -> str:
    linhas = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Juridico multiarea//Agenda//PT", "CALSCALE:GREGORIAN",
              "METHOD:PUBLISH", f"X-WR-CALNAME:{_texto(nome)}"]
    for c in compromissos:
        linhas += ["BEGIN:VEVENT", f"UID:{c.id}@app-advocacia.invalid", f"DTSTAMP:{agora:%Y%m%dT%H%M%SZ}",
                   f"DTSTART;VALUE=DATE:{c.dia:%Y%m%d}", f"DTEND;VALUE=DATE:{c.dia + timedelta(days=1):%Y%m%d}",
                   f"SUMMARY:{_texto(c.titulo)}", f"DESCRIPTION:{_texto(c.detalhe)}", "TRANSP:TRANSPARENT", "CLASS:PRIVATE"]
        for d in c.avisar_dias:                     # dia inteiro começa à 0h: −15 h = às 9 h do dia anterior
            linhas += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_texto(c.titulo)}",
                       f"TRIGGER:-PT{d * 24 - 9}H", "END:VALARM"]
        linhas.append("END:VEVENT")
    linhas.append("END:VCALENDAR")
    return "\r\n".join(_dobrar(x) for x in linhas) + "\r\n"
