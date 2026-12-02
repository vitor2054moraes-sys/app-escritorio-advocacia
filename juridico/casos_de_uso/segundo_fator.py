"""Segundo fator (TOTP) e códigos de recuperação — OBRIGATÓRIO para toda conta, da equipe e do cliente.

Por que para todos: o site guarda dados sob sigilo profissional (EAOAB) e dados pessoais (LGPD art. 46: medidas de
segurança aptas a proteger os dados); só a senha não basta (OWASP ASVS 5.0, 6.3.3). Fluxo:

1. **Cadastro** (logo depois da 1ª entrada com senha): `iniciar` gera a semente e o QR; `confirmar` exige um código
   certo do aplicativo — só então o fator vale — e devolve os 10 códigos de recuperação (mostrados UMA vez).
   Enquanto não confirma, a sessão só serve para isso (`Usuario.cadastrar_segundo_fator`, conferido na política).
2. **Login:** senha certa → desafio (5 min, uso único, 5 tentativas) → código do aplicativo OU de recuperação → sessão.
   Redefinir a senha NÃO desliga o segundo fator (ASVS 6.4.3).
3. **Perdeu o celular:** um código de recuperação entra uma vez; ou o administrador ZERA o fator (depois de conferir
   a identidade pessoalmente — ASVS 6.4.4); ou, no próprio computador, `python -m juridico zerar-segundo-fator`.

Tudo aqui roda DENTRO de uma transação de quem chama (BEGIN IMMEDIATE): dois pedidos com o mesmo código não passam.
"""
from __future__ import annotations

from sqlalchemy import and_, delete, insert, select, update

from ..infra import chaves, cofre, relogio, totp
from ..infra.banco import Banco

BLOQUEIO_TOTP = 10     # códigos errados SEGUIDOS (contador só zera com acerto): o TOTP para; recuperação continua


class SegundoFator:
    def __init__(self, banco: Banco, chave_dados: bytes):
        self.banco = banco
        self._chave_dados = chave_dados

    def _hmac_rec(self, normalizado: str) -> str:
        return chaves.hmac_hex(self._chave_dados, "recuperacao:" + normalizado)

    @staticmethod
    def _onde(t, tipo: str, tid: str):
        return and_(t.c.titular_tipo == tipo, t.c.titular_id == tid)

    # ---------------------------------------------------------------- estado
    def confirmado(self, c, tipo: str, tid: str) -> bool:
        t = self.banco.t("segundos_fatores")
        return c.execute(select(t.c.confirmado_em).where(self._onde(t, tipo, tid))).scalar() is not None

    def codigos_restantes(self, c, tipo: str, tid: str) -> int:
        t = self.banco.t("codigos_recuperacao")
        return len(c.execute(select(t.c.codigo_hmac).where(and_(self._onde(t, tipo, tid), t.c.usado_em.is_(None)))).all())

    # ---------------------------------------------------------------- cadastro
    def iniciar(self, c, tipo: str, tid: str, rotulo: str) -> dict:
        """Semente nova (substitui um cadastro não confirmado). Já confirmado: ValueError (trocar = zerar antes)."""
        if self.confirmado(c, tipo, tid):
            raise ValueError("o segundo fator já está ativo nesta conta")
        t = self.banco.t("segundos_fatores")
        segredo = totp.novo_segredo()
        c.execute(delete(t).where(self._onde(t, tipo, tid)))
        c.execute(insert(t).values(titular_tipo=tipo, titular_id=tid, segredo_cifrado=cofre.proteger_texto(segredo),
                                   ultimo_passo=None, criado_em=relogio.iso(relogio.agora()), confirmado_em=None))
        link = totp.uri(segredo, rotulo)
        return {"segredo": segredo, "uri": link, "qr": totp.qr_svg_data_uri(link)}

    def confirmar(self, c, tipo: str, tid: str, codigo: str) -> list[str] | None:
        """Código certo do aplicativo → o fator passa a valer e saem os códigos de recuperação. Errado → None."""
        t = self.banco.t("segundos_fatores")
        r = c.execute(select(t).where(self._onde(t, tipo, tid))).first()
        if r is None or r.confirmado_em is not None:
            return None
        passo = totp.verificar(cofre.abrir_texto(r.segredo_cifrado), codigo, relogio.agora().timestamp(), r.ultimo_passo)
        if passo is None:
            return None
        c.execute(update(t).where(self._onde(t, tipo, tid)).values(ultimo_passo=passo,
                                                                    confirmado_em=relogio.iso(relogio.agora())))
        return self.novos_codigos(c, tipo, tid)

    def novos_codigos(self, c, tipo: str, tid: str) -> list[str]:
        """Troca TODOS os códigos de recuperação (os antigos deixam de valer). Em claro só aqui."""
        t = self.banco.t("codigos_recuperacao")
        c.execute(delete(t).where(self._onde(t, tipo, tid)))
        novos = [totp.novo_codigo_recuperacao() for _ in range(totp.CODIGOS_RECUPERACAO)]
        agora = relogio.iso(relogio.agora())
        for cod in novos:
            c.execute(insert(t).values(codigo_hmac=self._hmac_rec(totp.normalizar_recuperacao(cod)), titular_tipo=tipo,
                                       titular_id=tid, criado_em=agora, usado_em=None))
        return novos

    # ---------------------------------------------------------------- conferir no login
    def falhas(self, c, tipo: str, tid: str) -> int:
        t = self.banco.t("segundos_fatores")
        return c.execute(select(t.c.falhas).where(self._onde(t, tipo, tid))).scalar() or 0

    def conferir(self, c, tipo: str, tid: str, codigo: str) -> str | None:
        """'totp' | 'recuperacao' | None. Aceito, já fica gravado (passo do TOTP ou código usado): não vale de novo.
        Errou: soma uma falha. Com BLOQUEIO_TOTP falhas seguidas, o código do aplicativo deixa de valer (adivinhar
        aos poucos, 5 por janela, não funciona) e só o de recuperação entra; acertar zera o contador."""
        t = self.banco.t("segundos_fatores")
        r = c.execute(select(t).where(self._onde(t, tipo, tid))).first()
        if r is None or r.confirmado_em is None:
            return None
        aceito = None
        if totp.parece_totp(codigo):
            if r.falhas < BLOQUEIO_TOTP:
                passo = totp.verificar(cofre.abrir_texto(r.segredo_cifrado), codigo, relogio.agora().timestamp(),
                                       r.ultimo_passo)
                if passo is not None:
                    c.execute(update(t).where(self._onde(t, tipo, tid)).values(ultimo_passo=passo))
                    aceito = "totp"
        else:
            normal = totp.normalizar_recuperacao(codigo)
            if normal is not None:
                tr = self.banco.t("codigos_recuperacao")
                feito = c.execute(update(tr).where(and_(tr.c.codigo_hmac == self._hmac_rec(normal),
                                                        self._onde(tr, tipo, tid), tr.c.usado_em.is_(None)))
                                  .values(usado_em=relogio.iso(relogio.agora()))).rowcount
                aceito = "recuperacao" if feito == 1 else None
        c.execute(update(t).where(self._onde(t, tipo, tid)).values(falhas=0 if aceito else t.c.falhas + 1))
        return aceito

    def zerar(self, c, tipo: str, tid: str) -> bool:
        """Apaga o fator e os códigos: no próximo login a pessoa cadastra de novo. True = havia fator."""
        t, tr = self.banco.t("segundos_fatores"), self.banco.t("codigos_recuperacao")
        havia = c.execute(delete(t).where(self._onde(t, tipo, tid))).rowcount > 0
        c.execute(delete(tr).where(self._onde(tr, tipo, tid)))
        return havia
