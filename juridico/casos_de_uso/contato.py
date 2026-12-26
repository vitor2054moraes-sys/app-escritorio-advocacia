"""Falar com o cliente pelo WhatsApp com a mensagem pronta (sessão 30): sem robô, sem mensalidade e sem envio automático.

O sistema monta o texto e abre o link oficial (`https://wa.me/<número>?text=…`); quem confere e aperta "enviar" é a pessoa.

- **O nome e o telefone do cliente continuam fora da tela do caso.** Só aparecem quando alguém da equipe que vê o caso pede, e o pedido
  fica registrado em `acessos`, como abrir o caso.
- **O texto pronto não fala do assunto do caso:** a mensagem passa pelo WhatsApp e fica no celular do cliente. Leva o primeiro nome, o
  número interno e quem está falando.
- Nada é guardado sobre a conversa: nem o texto, nem se foi enviada (o link não conta para nós).
"""
from __future__ import annotations

import uuid

from sqlalchemy import and_, func, insert, select

from ..dominio.telefone import para_whatsapp
from ..infra import cofre, relogio
from ..infra.banco import Banco
from .casos import Casos
from .contas import ErroConta, Usuario


class Contato:
    def __init__(self, banco: Banco, casos: Casos):
        self.banco, self.casos = banco, casos

    def abrir(self, usuario: Usuario, caso_id: str) -> dict:
        t, cl, de = self.banco.t("casos"), self.banco.t("clientes"), self.banco.t("documentos_exigidos")
        with self.banco.transacao() as c:
            caso = c.execute(select(t).where(t.c.id == caso_id)).first()
            permitido = usuario.papel != "cliente" and Casos._permitido(usuario, caso)
            if permitido:
                r = c.execute(select(cl.c.nome_cifrado, cl.c.telefone_cifrado, cl.c.anonimizado_em).where(cl.c.id == caso.cliente_id)).first()
                faltam = c.execute(select(func.count()).select_from(de).where(and_(
                    de.c.caso_id == caso_id, de.c.obrigatorio == 1, de.c.status.in_(("pendente", "recusado"))))).scalar()
                c.execute(insert(self.banco.t("acessos")).values(
                    id=str(uuid.uuid4()), usuario_tipo="usuario", usuario_id=usuario.id, caso_id=caso_id, recurso="contato",
                    acao="ver", em=relogio.iso(relogio.agora())))
        if not permitido:
            raise self.casos._negar(usuario, caso_id, caso is not None)
        if r.anonimizado_em:
            raise ErroConta("a conta deste cliente foi anonimizada a pedido dele: não há mais contato guardado")
        nome, telefone = cofre.abrir_texto(r.nome_cifrado), cofre.abrir_texto(r.telefone_cifrado)
        return {"nome": nome, "telefone": telefone, "whatsapp": para_whatsapp(telefone),
                "mensagens": mensagens(nome, usuario.nome, caso.numero_interno, faltam)}


def mensagens(cliente: str, quem: str, numero: str, faltam: int) -> list[dict]:
    primeiro = (cliente.split() or [""])[0]
    oi = f"Olá, {primeiro}. Aqui é {quem}, do escritório de advocacia."
    prontas = [("conversa", "Marcar uma conversa", f"{oi} Queria conversar sobre o seu atendimento {numero}. Qual dia e horário são melhores para você?"),
               ("retorno", "Avisar que há resposta", f"{oi} Já temos um retorno sobre o seu atendimento {numero}. Quando podemos conversar?")]
    if faltam:
        quantos = "1 documento" if faltam == 1 else f"{faltam} documentos"
        prontas.insert(0, ("documentos", "Pedir os documentos que faltam",
                           f"{oi} Para seguir com o seu atendimento {numero}, ainda {'falta' if faltam == 1 else 'faltam'} {quantos}. "
                           "Pode me dizer quando consegue trazer?"))
    return [{"codigo": c, "titulo": t, "texto": x} for c, t, x in prontas]
