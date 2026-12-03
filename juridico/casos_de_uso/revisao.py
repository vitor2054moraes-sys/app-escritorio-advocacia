"""Módulo 4 (sessão 11): a revisão do advogado — conferir as fontes, editar, aprovar, pedir correção, recusar, enviar.

Decisões do usuário (perguntadas antes de construir):
- **Só o advogado da área** confere uma fonte. A conferência fica assinada: quem, quando e o link oficial.
- **O advogado edita** o resumo e o "o que fazer" antes de aprovar. Vale o texto editado; o original da IA fica
  guardado, e a auditoria registra QUAIS campos mudaram, nunca o conteúdo.
- **O cliente recebe uma mensagem do advogado**, nunca a análise:
  - o sistema monta um rascunho em linguagem simples (a recomendação, os documentos que faltam e as perguntas), com os
    marcadores trocados de volta pelos nomes;
  - o advogado edita e envia;
  - riscos, fundamentos e afirmações internas não vão;
  - a IA nunca fala com o cliente (regra 1).

Regras do domínio que continuam valendo (fluxo de `db/schema.sql`):
- aprovar só sem afirmação pendente ou divergente e com o formato válido;
- enviar só com revisão aprovada (regra 2).

A rota genérica de status NÃO faz aprovar, pedir correção, recusar nem enviar: esses passos registram a revisão e só
acontecem aqui (`Casos.PELA_REVISAO`).

Sigilo:
- as notas, o JSON editado e a mensagem ao cliente vão CIFRADOS para o banco;
- as notas de correção voltam para a IA pseudonimizadas (os nomes do caso viram os mesmos marcadores; CPF, e-mail,
  telefone… viram [DADO_REMOVIDO]).
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import uuid

from sqlalchemy import func, insert, select, update

from .. import config
from ..dominio import triagem as dom
from ..infra import cofre, relogio
from ..infra.auditoria import Auditoria
from ..infra.banco import Banco
from .casos import Ator, CasoNaoEncontrado, Casos
from .contas import Contas, ErroConta, Proibido, Usuario

EDITAVEIS = ("resumo_dos_fatos", "o_que_fazer")
DECISOES_FONTE = ("verificada", "divergente", "pendente")
MAX_TEXTO = 8000
FALTANDO = {"faltando_obrigatorio": "obrigatório", "faltando_recomendado": "recomendado", "ilegivel": "ilegível: mande de novo"}


class Revisao:
    def __init__(self, banco: Banco, auditoria: Auditoria, casos: Casos, contas: Contas, catalogo: dict,
                 schema: dict, fontes: dict):
        self.banco, self.auditoria, self.casos, self.contas = banco, auditoria, casos, contas
        self.docs = catalogo.get("documentos", {})
        self.schema, self.fontes = schema, fontes

    # ---------------------------------------------------------------- comum
    def _caso(self, c, usuario: Usuario, caso_id: str, status: tuple[str, ...]):
        if usuario.papel != "advogado":
            raise Proibido("a revisão é ato do advogado da área")
        t = self.banco.t("casos")
        caso = c.execute(select(t).where(t.c.id == caso_id)).first()
        if not Casos._permitido(usuario, caso):
            raise CasoNaoEncontrado("caso não encontrado")
        if caso.status not in status:
            raise ErroConta(f"o caso está em '{caso.status}': este passo da revisão não vale agora")
        return caso

    def _ultima(self, c, caso_id: str):
        an = self.banco.t("analises")
        ultima = c.execute(select(an).where(an.c.caso_id == caso_id).order_by(an.c.versao.desc()).limit(1)).first()
        if ultima is None or not ultima.resposta_json:
            raise ErroConta("não há análise concluída para revisar")
        return ultima

    def _resposta_vigente(self, c, ultima) -> dict:
        """A análise como vale: a editada pelo advogado na aprovação, se houver; senão a da IA."""
        rv = self.banco.t("revisoes")
        editada = c.execute(select(rv.c.json_editado).where(
            (rv.c.analise_id == ultima.id) & (rv.c.decisao == "aprovar") & rv.c.json_editado.is_not(None))
            .order_by(rv.c.em.desc()).limit(1)).scalar()
        return json.loads(cofre.abrir_texto(editada)) if editada else json.loads(ultima.resposta_json)

    @staticmethod
    def _texto(valor: str | None, nome: str, obrigatorio: bool = True) -> str | None:
        v = (valor or "").strip()
        if obrigatorio and not v:
            raise ErroConta(f"escreva {nome}")
        if len(v) > MAX_TEXTO:
            raise ErroConta(f"{nome}: no máximo {MAX_TEXTO} caracteres")
        return v or None

    # ---------------------------------------------------------------- conferir a fonte de uma afirmação
    def conferir_fonte(self, usuario: Usuario, caso_id: str, codigo: str, decisao: str, url: str | None = None,
                       nota: str | None = None) -> dict:
        if decisao not in DECISOES_FONTE:
            raise ErroConta(f"decisão deve ser uma de {', '.join(DECISOES_FONTE)}")
        af, an = self.banco.t("afirmacoes"), self.banco.t("analises")
        agora = relogio.iso(relogio.agora())
        with self.banco.transacao() as c:
            self._caso(c, usuario, caso_id, ("em_revisao",))
            ultima = self._ultima(c, caso_id)
            a = c.execute(select(af).where((af.c.analise_id == ultima.id) & (af.c.codigo == codigo))).first()
            if a is None:
                raise ErroConta("afirmação não encontrada nesta análise")
            valores = {"conferida_por_usuario_id": usuario.id, "verificada_em": agora}
            if decisao == "verificada":
                if not a.fonte_id or not a.artigo:
                    raise ErroConta("sem fonte e artigo não há o que conferir: peça correção à IA")
                link = (url or (self.fontes.get(a.fonte_id) or {}).get("url_oficial") or "").strip()
                if not re.match(r"^https://\S+$", link):
                    raise ErroConta("informe o link oficial (https) onde o artigo foi conferido")
                valores.update(verificacao="verificada", verificada_por="advogado", url_oficial=link[:500],
                               motivo_pendencia=None)
            elif decisao == "divergente":
                valores.update(verificacao="divergente", verificada_por="advogado", url_oficial=(url or None),
                               motivo_pendencia=(self._texto(nota, "o que diverge", obrigatorio=False)
                                                 or "o advogado achou divergência na fonte"))
            else:
                valores.update(verificacao="pendente", verificada_por=None, conferida_por_usuario_id=None,
                               verificada_em=None, motivo_pendencia="voltou para pendente na revisão")
            c.execute(update(af).where(af.c.id == a.id).values(**valores))
            pend = c.execute(select(func.count()).select_from(af).where(
                (af.c.analise_id == ultima.id) & (af.c.verificacao != "verificada"))).scalar()
            c.execute(update(an).where(an.c.id == ultima.id).values(afirmacoes_pendentes=pend))
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="revisao.fonte_conferida",
                                     caso_id=caso_id, detalhe={"afirmacao": codigo, "decisao": decisao,
                                                               "pendentes": pend})
        return self.casos.ver(usuario, caso_id)

    # ---------------------------------------------------------------- aprovar, pedir correção, recusar
    def aprovar(self, usuario: Usuario, caso_id: str, edicoes: dict | None = None, comentario: str | None = None) -> dict:
        edicoes = {k: v for k, v in (edicoes or {}).items() if v is not None}
        estranhos = set(edicoes) - set(EDITAVEIS)
        if estranhos:
            raise ErroConta(f"só dá para editar: {', '.join(EDITAVEIS)}")
        rv = self.banco.t("revisoes")
        with self.banco.transacao() as c:
            caso = self._caso(c, usuario, caso_id, ("em_revisao",))
            ultima = self._ultima(c, caso_id)
            original = json.loads(ultima.resposta_json)
            mudaram = [k for k in EDITAVEIS if k in edicoes and self._texto(edicoes[k], k) != original.get(k)]
            editada = None
            if mudaram:
                editada = {**original, **{k: self._texto(edicoes[k], k) for k in mudaram}}
                sys.path.insert(0, str(config.RAIZ / "tools"))
                from validar_rascunhos import validar
                erros = validar(editada, self.schema, self.schema)
                if erros:
                    raise ErroConta("a análise editada ficou fora do formato: " + "; ".join(erros[:3]))
            com = self._texto(comentario, "o comentário", obrigatorio=False)
            c.execute(insert(rv).values(
                id=str(uuid.uuid4()), caso_id=caso_id, analise_id=ultima.id, advogado_id=usuario.id, decisao="aprovar",
                comentario=cofre.proteger_texto(com) if com else None,
                json_editado=cofre.proteger_texto(json.dumps(editada, ensure_ascii=False)) if editada else None,
                em=relogio.iso(relogio.agora())))
            self.casos.transicionar(c, Ator.de_usuario(usuario), caso, "aprovado")   # confere fontes e formato
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="revisao.aprovada",
                                     caso_id=caso_id, detalhe={"versao": ultima.versao, "campos_editados": mudaram,
                                                               "com_comentario": bool(com)})
        return self.casos.ver(usuario, caso_id)

    def _decidir(self, usuario: Usuario, caso_id: str, decisao: str, para: str, texto: str, motivo_historico: str) -> dict:
        rv = self.banco.t("revisoes")
        with self.banco.transacao() as c:
            caso = self._caso(c, usuario, caso_id, ("em_revisao",))
            ultima = self._ultima(c, caso_id)
            c.execute(insert(rv).values(id=str(uuid.uuid4()), caso_id=caso_id, analise_id=ultima.id,
                                        advogado_id=usuario.id, decisao=decisao, comentario=cofre.proteger_texto(texto),
                                        em=relogio.iso(relogio.agora())))
            # o histórico guarda só um motivo genérico: o texto do advogado fica cifrado na revisão
            self.casos.transicionar(c, Ator.de_usuario(usuario), caso, para, motivo_historico)
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao=f"revisao.{decisao}",
                                     caso_id=caso_id, detalhe={"versao": ultima.versao})
        return self.casos.ver(usuario, caso_id)

    def pedir_correcao(self, usuario: Usuario, caso_id: str, notas: str) -> dict:
        return self._decidir(usuario, caso_id, "corrigir", "correcao_solicitada", self._texto(notas, "as notas para a IA"),
                             "correção pedida à IA (notas na revisão)")

    def recusar(self, usuario: Usuario, caso_id: str, motivo: str) -> dict:
        return self._decidir(usuario, caso_id, "recusar", "recusado", self._texto(motivo, "o motivo da recusa"),
                             "o escritório não vai atuar (motivo na revisão)")

    # ---------------------------------------------------------------- a mensagem ao cliente
    def rascunho_mensagem(self, usuario: Usuario, caso_id: str) -> dict:
        cl, ps, u = self.banco.t("clientes"), self.banco.t("pseudonimos"), self.banco.t("usuarios")
        with self.banco.leitura() as c:
            caso = self._caso(c, usuario, caso_id, ("aprovado",))
            r = self._resposta_vigente(c, self._ultima(c, caso_id))
            guardado = c.execute(select(cl.c.nome_cifrado).where(cl.c.id == caso.cliente_id)).scalar()
            nome = cofre.abrir_texto(guardado) if cofre.protegido(guardado) else None
            mapa = {x.marcador: cofre.abrir_texto(x.valor_cifrado)
                    for x in c.execute(select(ps.c.marcador, ps.c.valor_cifrado).where(ps.c.caso_id == caso_id))}
            adv = c.execute(select(u.c.nome, u.c.oab_numero, u.c.oab_uf).where(u.c.id == usuario.id)).first()
        primeiro = (nome or "").split()[0] if nome and not nome.startswith("(") else ""
        faltam = [f"- {self.docs.get(d['codigo'], {}).get('nome', d['codigo'])} ({FALTANDO[d['situacao']]}): {d['por_que']}"
                  for d in r.get("documentos_cliente") or [] if d.get("situacao") in FALTANDO]
        perguntas = [f"- {p}" for p in r.get("perguntas_ao_cliente") or []]
        partes = [f"Olá{', ' + primeiro if primeiro else ''}.",
                  f"Concluímos a análise inicial do seu caso {caso.numero_interno}.",
                  "O que recomendamos:\n" + (r.get("o_que_fazer") or "")]
        if faltam:
            partes.append("Documentos que ainda precisamos:\n" + "\n".join(faltam))
        if perguntas:
            partes.append("Perguntas para você (responda pelo portal):\n" + "\n".join(perguntas))
        assinatura = adv.nome + (f" — OAB/{adv.oab_uf} {adv.oab_numero}" if adv.oab_numero else "")
        partes.append(f"Qualquer dúvida, fale com o escritório pelo portal.\n\n{assinatura}")
        texto = "\n\n".join(partes)
        for marcador in sorted(mapa, key=len, reverse=True):      # o cliente lê os próprios nomes, não os marcadores
            texto = texto.replace(marcador, mapa[marcador] or marcador)
        return {"mensagem": texto, "aviso": "Rascunho: o 'o que recomendamos' veio da análise, escrita para o advogado. "
                                            "Ajuste a linguagem e não prometa resultado antes de enviar."}

    def enviar(self, usuario: Usuario, caso_id: str, mensagem: str) -> dict:
        texto = self._texto(mensagem, "a mensagem ao cliente")
        rv, ev = self.banco.t("revisoes"), self.banco.t("envios_cliente")
        with self.banco.transacao() as c:
            caso = self._caso(c, usuario, caso_id, ("aprovado",))
            ultima = self._ultima(c, caso_id)
            aprovada = c.execute(select(rv.c.id).where((rv.c.analise_id == ultima.id) & (rv.c.decisao == "aprovar"))
                                 .order_by(rv.c.em.desc()).limit(1)).scalar()
            if aprovada is None:
                raise ErroConta("sem revisão aprovada, nada vai ao cliente")
            c.execute(insert(ev).values(id=str(uuid.uuid4()), caso_id=caso_id, revisao_id=aprovada, canal="portal",
                                        conteudo_sha256=hashlib.sha256(texto.encode("utf-8")).hexdigest(),
                                        enviado_por=usuario.id, enviado_em=relogio.iso(relogio.agora()),
                                        mensagem_cifrada=cofre.proteger_texto(texto)))
            self.casos.transicionar(c, Ator.de_usuario(usuario), caso, "enviado_cliente")
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="revisao.enviada",
                                     caso_id=caso_id, detalhe={"canal": "portal", "caracteres": len(texto)})
            cliente_id, numero = caso.cliente_id, caso.numero_interno
        # o e-mail só AVISA que há resposta no portal: o conteúdo jurídico não vai por e-mail
        self.contas.enviar(self.contas.email_do_titular("cliente", cliente_id), "Há uma resposta do escritório",
                           f"O escritório respondeu sobre o caso {numero}. Entre no portal para ler a mensagem.")
        return self.casos.ver(usuario, caso_id)


# ------------------------------------------------------------------ usados também pela análise e pela tela do cliente
def notas_para_ia(banco: Banco, c, caso_id: str) -> str | None:
    """As notas da última correção pedida, com os nomes do caso trocados pelos MESMOS marcadores e qualquer outro
    identificador (CPF, e-mail, telefone…) trocado por [DADO_REMOVIDO]. A IA só lê texto pseudonimizado (regra 12)."""
    rv, ps = banco.t("revisoes"), banco.t("pseudonimos")
    r = c.execute(select(rv.c.comentario).where((rv.c.caso_id == caso_id) & (rv.c.decisao == "corrigir"))
                  .order_by(rv.c.em.desc()).limit(1)).scalar()
    if not r:
        return None
    texto = cofre.abrir_texto(r)
    mapa = {cofre.abrir_texto(x.valor_cifrado): x.marcador
            for x in c.execute(select(ps.c.marcador, ps.c.valor_cifrado).where(ps.c.caso_id == caso_id))}
    for valor in sorted(mapa, key=len, reverse=True):
        if valor:
            texto = re.sub(re.escape(valor), mapa[valor], texto, flags=re.I)
    novos = dom.pseudonimizar(texto)
    saida = novos.texto
    for marcador in novos.mapa:
        saida = saida.replace(marcador, "[DADO_REMOVIDO]")
    return saida


def resposta_ao_cliente(banco: Banco, c, caso_id: str) -> dict | None:
    """Para a tela do CLIENTE: a última mensagem enviada (decifrada), quando e por quem."""
    ev, u = banco.t("envios_cliente"), banco.t("usuarios")
    r = c.execute(select(ev.c.mensagem_cifrada, ev.c.enviado_em, u.c.nome).select_from(
        ev.join(u, u.c.id == ev.c.enviado_por)).where(ev.c.caso_id == caso_id)
        .order_by(ev.c.enviado_em.desc()).limit(1)).first()
    if r is None or not r.mensagem_cifrada:
        return None
    return {"mensagem": cofre.abrir_texto(r.mensagem_cifrada), "enviada_em": r.enviado_em, "advogado": r.nome}
