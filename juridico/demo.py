r"""Demonstração com dados FICTÍCIOS: os 12 advogados-agentes por área e os casos de `casos_ficticios/`.

    python -m juridico demo        # monta em %LOCALAPPDATA%\AppAdvocacia-demo e sobe em http://127.0.0.1:8791

- Pasta e porta PRÓPRIAS: o banco real (`AppAdvocacia`, porta 8790) nunca é tocado. A pasta da demonstração é
  apagada e montada de novo a cada vez — e só se o nome terminar em "-demo" (proteção contra apagar a pasta real).
- Contas: o administrador (você, com acesso total) e um advogado fictício por área. As senhas são geradas na hora e
  ficam em `acesso-demo.txt` dentro da pasta da demonstração (fora do git).
- Segundo fator: SÓ NA DEMONSTRAÇÃO, as contas da equipe já vêm com ele cadastrado e usam a MESMA chave (uma entrada
  no aplicativo autenticador serve para todas); sem celular, `python -m juridico codigo-demo` mostra o código de agora.
  O cliente fictício (`cliente@demo.invalid`) vem SEM o fator, para ver o cadastro com o QR code no 1º login.
- Cada caso passa pelo fluxo de verdade (as mesmas regras e transições do sistema): triagem → documentos → análise →
  pendente (as respostas gravadas entram sem passar pelo MCP "leis") → revisão. A análise é a resposta do advogado-agente da
  área (`casos_ficticios/respostas/<área>.json`), conferida contra o `docs/modelo_resposta.json`.
- Sessão 15 (módulo 7): o caso de consumidor acompanha dois processos de número FICTÍCIO pelo DataJud GRAVADO
  (`infra/datajud.DataJudGravado`): nenhum pedido sai do computador. Um tem andamento novo (o alerta aparece) e o outro
  não é encontrado.
"""
from __future__ import annotations

import json
import re
import secrets
import shutil
import sys
import uuid
from datetime import timedelta
from pathlib import Path

from sqlalchemy import insert, select, update

from . import config, locais
from .api.app import Servicos, montar_servicos
from .infra.ia import IaGravada
from .casos_de_uso import monitoramento
from .casos_de_uso.casos import Ator
from .dominio import triagem as tr
from .casos_de_uso.contas import Usuario
from .dominio import documentos
from .dominio import processos as dp
from .infra import cofre, relogio, senhas, totp
from .infra.datajud import DataJudGravado
from .infra.djen import DjenGravado

CASOS = config.RAIZ / "casos_ficticios"
PORTA_DEMO = 8791
# sessão 15: números FICTÍCIOS (só o DataJud gravado os vê; o sequencial com 9 = "não encontrado")
PROCESSOS_DEMO = (dp.com_digitos(4321, 2026, 8, 16, 1), dp.com_digitos(9876543, 2026, 8, 16, 1))
DATAJUD = DataJudGravado()   # o mesmo na montagem e no servidor da demonstração (os andamentos novos continuam)
DJEN = DjenGravado(PROCESSOS_DEMO)      # sessão 27: publicações fictícias dos mesmos dois processos
AREA_PROCESSOS = "consumidor"
AREA_PRONTA_PARA_IA = "consumidor"     # sessão 10: o caso desta área espera o advogado pedir a análise da IA
# sessão 11: os valores (FICTÍCIOS) por trás dos marcadores do caso pronto, para a mensagem ao cliente sair com nomes
PSEUDONIMOS_DEMO = {"[EMPRESA_1]": ("empresa", "Loja Exemplo Eletro Ltda"), "[PROTOCOLO_1]": ("outro", "2026-1112-0457")}
NOMES = {
    "consumidor": "Dra. Ana Exemplo", "civel": "Dr. Bruno Exemplo", "familia_sucessoes": "Dra. Carla Exemplo",
    "trabalhista": "Dr. Diego Exemplo", "previdenciario": "Dra. Elisa Exemplo", "tributario": "Dr. Fábio Exemplo",
    "penal": "Dra. Gabriela Exemplo", "empresarial": "Dr. Heitor Exemplo", "imobiliario": "Dra. Íris Exemplo",
    "administrativo": "Dr. João Exemplo", "protecao_patrimonial": "Dra. Karina Exemplo",
    "defesa_processual": "Dr. Lucas Exemplo",
}


def _fator_pronto(s: Servicos, tid: str, segredo: str) -> None:
    t = s.banco.t("segundos_fatores")
    agora = relogio.iso(relogio.agora())
    with s.banco.transacao() as c:
        c.execute(insert(t).values(titular_tipo="usuario", titular_id=tid, segredo_cifrado=cofre.proteger_texto(segredo),
                                   ultimo_passo=None, criado_em=agora, confirmado_em=agora))


def _cpf_ficticio() -> str:
    """CPF bem formado e aleatório (só para a demonstração; fica cifrado na pasta da demo)."""
    base = "".join(str(secrets.randbelow(10)) for _ in range(9))
    d1 = documentos._dv(base, list(range(10, 1, -1)))
    d2 = documentos._dv(base + str(d1), list(range(11, 1, -1)))
    return f"{base}{d1}{d2}"


def segredo_demo(local: locais.Local | None = None) -> str:
    texto = ((local or pasta_demo()).raiz / "acesso-demo.txt").read_text(encoding="utf-8")
    for ln in texto.splitlines():
        if ln.strip().startswith("chave do aplicativo:"):
            return ln.split(":", 1)[1].strip()
    raise RuntimeError("acesso-demo.txt sem a chave do segundo fator: monte a demonstração de novo")


def codigo_agora(local: locais.Local | None = None) -> str:
    return totp.codigo(segredo_demo(local), totp.passo_de(relogio.agora().timestamp()))


def pasta_demo() -> locais.Local:
    real = locais.padrao()
    return locais.Local(real.raiz.with_name(real.raiz.name + "-demo"))


def _validar(resposta: dict) -> bool:
    sys.path.insert(0, str(config.RAIZ / "tools"))
    from validar_rascunhos import validar   # o mesmo validador dos rascunhos (biblioteca padrão)
    modelo = json.loads((config.RAIZ / "docs" / "modelo_resposta.json").read_text(encoding="utf-8"))
    return not validar(resposta, modelo, modelo)


def _usuario(s: Servicos, nome: str, email: str, papel: str, areas: list[str] | None = None) -> tuple[str, str]:
    """Conta já com a senha definitiva (demonstração), sem o fluxo de senha provisória."""
    senha = "-".join(secrets.token_hex(3) for _ in range(4))
    uid = s.contas._inserir_usuario(nome, email, papel, senhas.gerar_hash(senha), trocar_senha=False, ator=None,
                                    oab_numero="000000" if papel == "advogado" else None,
                                    oab_uf="SP" if papel == "advogado" else None, areas=areas)
    return uid, senha


def carregar(local: locais.Local | None = None) -> dict:
    local = local or pasta_demo()
    if not local.raiz.name.endswith("-demo"):
        raise RuntimeError(f"a demonstração só monta numa pasta '-demo' (recebeu {local.raiz})")
    if local.raiz.exists():
        shutil.rmtree(local.raiz)
    s = montar_servicos(local, modelo_ia=IaGravada(),   # demonstração: a análise usa as respostas gravadas
                        consulta_datajud=DATAJUD,          # e o DataJud, andamentos fictícios
                        consulta_djen=DJEN)
    acessos = []
    segredo = totp.novo_segredo()
    admin_id, senha_admin = _usuario(s, "Administrador (você)", "admin@demo.invalid", "admin")
    _fator_pronto(s, admin_id, segredo)
    acessos.append(("Administrador — acesso total", "admin@demo.invalid", senha_admin))
    advogados: dict[str, Usuario] = {}
    for area, nome in NOMES.items():
        uid, senha = _usuario(s, nome, f"{area}@demo.invalid", "advogado", [area])
        _fator_pronto(s, uid, segredo)
        advogados[area] = s.contas.usuario(uid)
        acessos.append((f"{nome} — advogado(a) de {area}", f"{area}@demo.invalid", senha))
    senha_cliente = "-".join(secrets.token_hex(3) for _ in range(4))
    s.contas.cadastrar_cliente("pf", "Cliente Fictício da Silva", "cliente@demo.invalid", _cpf_ficticio(), senha_cliente,
                               aceite_atendimento=True, aceite_ia=False, url_base=f"http://{config.HOST}:{PORTA_DEMO}")
    s.contas.aguardar_mensagens()      # o cadastro de verdade: confirma pelo link que foi para a caixa de saída
    texto = "\n".join(a.read_text(encoding="utf-8") for a in sorted((local.raiz / "caixa-de-saida").glob("*.txt")))
    s.contas.confirmar_cadastro(re.findall(r"#/confirmar-cadastro/([A-Za-z0-9_-]+)", texto)[-1])

    admin = s.contas.usuario(admin_id)
    t_cl, t_rel, t_doc = s.banco.t("clientes"), s.banco.t("relatos"), s.banco.t("documentos_exigidos")
    t_an, t_af = s.banco.t("analises"), s.banco.t("afirmacoes")
    cat_completo = json.loads((config.RAIZ / "docs" / "areas.json").read_text(encoding="utf-8"))
    catalogo = {a["codigo"]: a for a in cat_completo["areas"]}
    resumo = []
    caso_com_processos = None
    for arq in sorted(CASOS.glob("*.json")):
        caso = json.loads(arq.read_text(encoding="utf-8"))
        area = caso["area_esperada"]
        resp_arq = CASOS / "respostas" / arq.name
        resposta = json.loads(resp_arq.read_text(encoding="utf-8")) if resp_arq.exists() else None
        urg = (resposta or {}).get("urgencia", {})
        agora = relogio.iso(relogio.agora())
        if area == AREA_PRONTA_PARA_IA:
            # sessão 11: este caso é do CLIENTE DE DEMONSTRAÇÃO — ele lê no portal a resposta que o advogado enviar
            with s.banco.leitura() as c:
                cli = c.execute(select(t_cl.c.id).where(t_cl.c.email_hmac == s.contas._email_hmac("cliente@demo.invalid"))
                                ).scalar()
        else:
            cli = str(uuid.uuid4())
            with s.banco.transacao() as c:
                c.execute(insert(t_cl).values(id=cli, tipo="pf", nome_cifrado=cofre.proteger_texto("(cliente fictício)"),
                                              documento_hmac=uuid.uuid4().hex,
                                              documento_cifrado=cofre.proteger_texto("(fictício)"),
                                              documento_final="00", criado_em=agora))
        cid = s.casos.criar(Ator.sistema(), cli, area, urg.get("nivel", "nenhuma"), urg.get("motivos", []))
        if area == AREA_PROCESSOS:
            caso_com_processos = cid
        with s.banco.transacao() as c:
            c.execute(insert(t_rel).values(id=str(uuid.uuid4()), caso_id=cid, texto_cifrado=cofre.proteger_texto(caso["relato"]),
                                           texto_pseudonimizado=cofre.proteger_texto(caso["relato"]), criado_em=agora))
            # a triagem automática (módulo 1) sobre o relato fictício, para a equipe ver na tela do caso
            from datetime import date
            cl = tr.classificar_area(caso["relato"], cat_completo)
            u = tr.detectar_urgencia(caso["relato"], cat_completo, date.fromisoformat(caso["data_relato"]))
            c.execute(insert(s.banco.t("triagens")).values(
                caso_id=cid, versao_catalogo=cat_completo["versao"], area_sugerida_cliente=None, confianca_motivo=cl.motivo,
                ranking_json=cofre.proteger_texto(json.dumps([{"area": x.area, "palavras": list(x.palavras)}
                                                              for x in cl.ranking], ensure_ascii=False)),
                urgencia_json=cofre.proteger_texto(json.dumps({"nivel": u.nivel, "motivos": list(u.motivos),
                                                               "conferir_data": u.conferir_data,
                                                               "explicacao": list(u.explicacao)}, ensure_ascii=False)),
                envolvidos_json=json.dumps({"pessoa": 0, "empresa": 0}), criado_em=agora))
        s.casos.mudar_status(Ator.de_usuario(admin), cid, "triagem", usuario=admin)
        s.casos.mudar_status(Ator.sistema(), cid, "aguardando_documentos")
        a = catalogo[area]
        entregues = set(caso["documentos_entregues"])
        recusa = bool((resposta or {}).get("recusa"))
        with s.banco.transacao() as c:
            for cod in dict.fromkeys(a["documentos_obrigatorios"] + a["documentos_recomendados"]):
                obrig = cod in a["documentos_obrigatorios"]
                status, motivo = ("validado", None) if cod in entregues else ("pendente", None)
                if obrig and status == "pendente" and recusa:
                    status, motivo = "dispensado", "pedido recusado por ilícito: a análise trata só da recusa (demonstração)"
                c.execute(insert(t_doc).values(id=str(uuid.uuid4()), caso_id=cid, codigo=cod, obrigatorio=int(obrig),
                                               origem="area", status=status, motivo=motivo, atualizado_em=agora))
        etapa = "aguardando_documentos"
        if resposta is not None and area == AREA_PRONTA_PARA_IA:
            # sessão 10 (módulo 3): este fica PRONTO para o advogado pedir a análise na tela (resposta gravada, sem custo)
            s.casos.mudar_status(Ator.sistema(), cid, "documentos_completos")
            adv = advogados[area]
            t_caso = s.banco.t("casos")
            with s.banco.transacao() as c:
                c.execute(update(t_caso).where(t_caso.c.id == cid).values(
                    advogado_id=adv.id, pseudonimizacao_conferida_em=agora, pseudonimizacao_conferida_por=adv.id))
                c.execute(insert(s.banco.t("consentimentos")).values(
                    id=str(uuid.uuid4()), cliente_id=cli, finalidade="analise_por_ia", versao_termo="demonstracao",
                    aceito_em=agora))
                for marcador, (tipo, valor) in PSEUDONIMOS_DEMO.items():   # o mapa dos marcadores (valores fictícios)
                    if marcador in caso["relato"]:
                        c.execute(insert(s.banco.t("pseudonimos")).values(
                            caso_id=cid, marcador=marcador, tipo=tipo, valor_cifrado=cofre.proteger_texto(valor)))
            etapa = "documentos_completos"
        elif resposta is not None:
            s.casos.mudar_status(Ator.sistema(), cid, "documentos_completos")
            s.casos.mudar_status(Ator.sistema(), cid, "em_analise")
            valido = _validar(resposta)
            aid = str(uuid.uuid4())
            with s.banco.transacao() as c:
                c.execute(insert(t_an).values(id=aid, caso_id=cid, versao=1, modelo=f"agente advogado-{area} (Claude Code)",
                                              modelo_resposta=resposta.get("versao_modelo", "?"), resposta_json=json.dumps(resposta, ensure_ascii=False),
                                              schema_valido=int(valido),
                                              afirmacoes_pendentes=sum(1 for x in resposta.get("afirmacoes", []) if x.get("verificacao") != "verificada"),
                                              iniciada_em=agora, concluida_em=agora))
                for x in resposta.get("afirmacoes", []):
                    c.execute(insert(t_af).values(id=str(uuid.uuid4()), analise_id=aid, codigo=x["id"], texto=x["texto"],
                                                  fonte_id=x.get("fonte_id"), artigo=x.get("artigo"),
                                                  trecho_citado=x.get("trecho_citado"), verificacao="pendente"))
            adv = advogados[area]
            if recusa and valido:
                s.casos.mudar_status(Ator.sistema(), cid, "analise_concluida")
            else:
                s.casos.mudar_status(Ator.sistema(), cid, "pendente")
                s.casos.mudar_status(Ator.de_usuario(adv), cid, "em_revisao",
                                     "o advogado confere as fontes na revisão (demonstração: a resposta gravada entra sem a conferência no MCP 'leis')",
                                     usuario=adv)
                etapa = "em_revisao"
            if recusa and valido:
                s.casos.mudar_status(Ator.sistema(), cid, "em_revisao")
                etapa = "em_revisao"
            with s.banco.transacao() as c:
                c.execute(update(s.banco.t("casos")).where(s.banco.t("casos").c.id == cid).values(advogado_id=adv.id))
        resumo.append({"area": area, "status": etapa, "analise": resposta is not None and etapa != "documentos_completos"})
    # sessão 15 (módulo 7): os processos fictícios do caso de consumidor, a primeira consulta e a "do dia seguinte"
    if caso_com_processos is not None:
        for numero in PROCESSOS_DEMO:
            s.processos.cadastrar(advogados[AREA_PROCESSOS], caso_com_processos, dp.formatar(numero))
        s.fila.rodar_pendentes()
        t_mon = s.banco.t("monitoramentos")
        with s.banco.transacao() as c:
            c.execute(update(t_mon).where(t_mon.c.caso_id == caso_com_processos)
                      .values(proxima_em=relogio.iso(relogio.agora())))
        s.processos.agendar_vencidos()
        s.fila.rodar_pendentes()
        # sessão 19 (módulo 7 parte 2): duas certidões fictícias, uma perto de vencer (já com o alerta) e uma válida
        hoje = monitoramento.hoje()
        adv = advogados[AREA_PROCESSOS]
        s.certidoes.registrar(adv, caso_com_processos, "cert_protesto", "negativa", str(hoje - timedelta(days=20)),
                              str(hoje + timedelta(days=10)), sobre="empresa fornecedora (fictícia)")
        s.certidoes.registrar(adv, caso_com_processos, "cert_cndt", "negativa", str(hoje - timedelta(days=5)),
                              str(hoje + timedelta(days=175)))
        s.certidoes.alertar_vencendo()
        # sessão 27: a advogada acompanha a própria OAB (fictícia) e recebe três publicações; as do caso já chegam ligadas
        s.intimacoes.acompanhar(adv, True)
        s.fila.rodar_pendentes()
        s.contas.aguardar_mensagens()
    linhas = ["Demonstração do App de Advocacia — dados FICTÍCIOS", f"Abra: http://{config.HOST}:{PORTA_DEMO}", "",
              "Segundo fator das contas da EQUIPE (só na demonstração todas usam a mesma chave):",
              f"  chave do aplicativo: {segredo}",
              "  No Google/Microsoft Authenticator: adicionar conta > inserir chave manualmente (baseada em tempo).",
              "  Sem celular: .\\demo.ps1 codigo   (mostra o código de agora)", ""]
    linhas += [f"{quem}\n  e-mail: {email}\n  senha:  {senha}" for quem, email, senha in acessos]
    linhas += ["", "Cliente fictício — portal do cliente (no 1º login cadastra o segundo fator com o QR code)",
               "  e-mail: cliente@demo.invalid", f"  senha:  {senha_cliente}"]
    (local.raiz / "acesso-demo.txt").write_text("\n".join(linhas) + "\n", encoding="utf-8")
    s.banco.fechar()
    return {"pasta": str(local.raiz), "casos": resumo, "acesso": str(local.raiz / "acesso-demo.txt")}
