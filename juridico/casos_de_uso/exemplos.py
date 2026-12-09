r"""Exemplos de demonstração NO SITE REAL — e que se apagam depois (pedido do usuário, 02/12/2026: "gostaria de ver a
demonstração na minha conta de ADM, mas que possa ser apagada depois").

`carregar` monta, com as MESMAS regras do sistema:
- 2 advogados de exemplo, SEM áreas: veem só os casos atribuídos a eles (e, como todo advogado, os casos ainda sem área)
  — assim não enxergam os casos reais das áreas;
- 1 cliente de exemplo com login no portal e 3 casos que ELE abriu pelos serviços do painel; num deles, fotos de
  documentos lidas pelo OCR do Windows e conferidas (validado, recusado com motivo, aguardando);
- os outros casos fictícios de `casos_ficticios/`, com clientes fictícios sem login, em etapas diferentes (triagem sem
  área, aguardando documentos, em revisão com a análise do advogado-agente da área);
- números "EXEMPLO-01"…: não gastam a numeração real (AAAA-000123);
- contas com o segundo fator já cadastrado, todas com a MESMA chave (como na demonstração); logins e a chave em
  `%LOCALAPPDATA%\AppAdvocacia\exemplos-acesso.txt` (fora do git e do OneDrive); `python -m juridico codigo-exemplos`
  mostra o código de agora.
Tudo o que nasce fica anotado em `dados_exemplo` (contas, clientes, casos).

`apagar` parte dessa lista e segue as chaves estrangeiras do banco (o que aponta para um caso, um cliente ou uma conta de
exemplo, e assim por diante), numa transação só, e apaga os arquivos cifrados dos documentos. A AUDITORIA FICA: é
encadeada e não se apaga — ela registra, sem dado pessoal, que os exemplos existiram e foram apagados. Se uma conta de
exemplo mexeu num caso REAL, nada é apagado e o motivo é dito (proteção contra apagar dado real).
"""
from __future__ import annotations

import base64
import json
import secrets
import subprocess
import sys
import uuid
from datetime import date
from pathlib import Path

from sqlalchemy import and_, delete, insert, select, text, update

from .. import config
from ..dominio import documentos as dom_docs
from ..dominio import triagem as tr
from ..infra import chaves, cofre, ocr_windows, relogio, senhas, totp
from .casos import Ator
from .contas import VERSAO_TERMO, ErroConta, Usuario

CASOS = config.RAIZ / "casos_ficticios"
PREFIXO = "EXEMPLO-"
ARQUIVO = "exemplos-acesso.txt"
ADVOGADOS = (("Dra. Ana Exemplo (conta de exemplo)", "ana.advogada@exemplo.invalid"),
             ("Dr. Bruno Exemplo (conta de exemplo)", "bruno.advogado@exemplo.invalid"))
CLIENTE = ("Cliente Exemplo da Silva", "cliente@exemplo.invalid")
DO_CLIENTE = {"consumidor": "compra_ou_servico", "trabalhista": "trabalho", "previdenciario": "inss"}
FICAM_NA_COLETA = ("familia_sucessoes", "empresarial")        # sem análise ainda: a coleta em andamento
VAGO = ("Preciso de ajuda com uma situação complicada que aconteceu comigo e com a minha família no mês passado, "
        "não sei por onde começar.")


class ErroExemplos(ErroConta):
    status_http = 409


def _sem_acento(s: str) -> str:
    return tr.sem_acento(s).upper()


def _cpf() -> str:
    base = "".join(str(secrets.randbelow(10)) for _ in range(9))
    d1 = dom_docs._dv(base, list(range(10, 1, -1)))
    return base + str(d1) + str(dom_docs._dv(base + str(d1), list(range(11, 1, -1))))


def imagem(linhas: list[str]) -> bytes | None:
    """Uma "foto" de documento FICTÍCIO (PNG com o texto), desenhada pelo .NET do próprio Windows. None se não der."""
    if not ocr_windows.disponivel():
        return None
    seguras = [ln.replace("'", "") for ln in linhas]
    script = ("Add-Type -AssemblyName System.Drawing; $b = New-Object System.Drawing.Bitmap 1300, 760; "
              "$g = [System.Drawing.Graphics]::FromImage($b); $g.Clear([System.Drawing.Color]::FromArgb(246, 243, 233)); "
              "$f = New-Object System.Drawing.Font('Arial', 30); $y = 40; "
              + "".join(f"$g.DrawString('{x}', $f, [System.Drawing.Brushes]::Black, 50, $y); $y += 88; " for x in seguras)
              + "$m = New-Object System.IO.MemoryStream; $b.Save($m, [System.Drawing.Imaging.ImageFormat]::Png); "
              "[Console]::Out.Write([Convert]::ToBase64String($m.ToArray()))")
    try:
        r = subprocess.run([str(ocr_windows.POWERSHELL), "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, timeout=60, check=False,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        dados = base64.b64decode(r.stdout or b"")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    return dados if dados.startswith(b"\x89PNG") else None


def _validar_resposta(resposta: dict) -> bool:
    sys.path.insert(0, str(config.RAIZ / "tools"))
    from validar_rascunhos import validar     # o mesmo validador dos rascunhos (biblioteca padrão)
    modelo = json.loads((config.RAIZ / "docs" / "modelo_resposta.json").read_text(encoding="utf-8"))
    return not validar(resposta, modelo, modelo)


class Exemplos:
    def __init__(self, banco, auditoria, contas, casos, triagem, coleta, local):
        self.banco, self.auditoria, self.contas, self.casos = banco, auditoria, contas, casos
        self.triagem, self.coleta, self.local = triagem, coleta, local

    @property
    def arquivo(self) -> Path:
        return self.local.raiz / ARQUIVO

    # ---------------------------------------------------------------- estado
    def _ids(self, c) -> dict[str, list[str]]:
        t = self.banco.t("dados_exemplo")
        out: dict[str, list[str]] = {"usuarios": [], "clientes": [], "casos": []}
        for r in c.execute(select(t.c.tabela, t.c.id)):
            out[r.tabela].append(r.id)
        return out

    def estado(self) -> dict:
        with self.banco.leitura() as c:
            ids = self._ids(c)
        return {"carregados": bool(ids["casos"] or ids["usuarios"] or ids["clientes"]), "casos": len(ids["casos"]),
                "contas": len(ids["usuarios"]) + 1 if ids["usuarios"] else 0,
                "acesso": f"%LOCALAPPDATA%\\{self.local.raiz.name}\\{ARQUIVO}" if self.arquivo.exists() else None}

    def codigo_agora(self) -> str:
        if not self.arquivo.exists():
            raise ErroExemplos("os exemplos não estão carregados")
        for ln in self.arquivo.read_text(encoding="utf-8").splitlines():
            if ln.strip().startswith("chave do aplicativo:"):
                return totp.codigo(ln.split(":", 1)[1].strip(), totp.passo_de(relogio.agora().timestamp()))
        raise ErroExemplos("o arquivo dos exemplos está sem a chave do segundo fator")

    # ---------------------------------------------------------------- peças
    def _anotar(self, c, tabela: str, rid: str) -> None:
        c.execute(insert(self.banco.t("dados_exemplo")).values(tabela=tabela, id=rid, criado_em=relogio.iso(relogio.agora())))

    def _fator(self, tipo: str, tid: str, segredo: str) -> None:
        agora = relogio.iso(relogio.agora())
        with self.banco.transacao() as c:
            c.execute(insert(self.banco.t("segundos_fatores")).values(
                titular_tipo=tipo, titular_id=tid, segredo_cifrado=cofre.proteger_texto(segredo), ultimo_passo=None,
                criado_em=agora, confirmado_em=agora))

    def _advogado(self, nome: str, email: str, segredo: str) -> tuple[Usuario, str]:
        senha = "-".join(secrets.token_hex(3) for _ in range(4))
        uid = self.contas._inserir_usuario(nome, email, "advogado", senhas.gerar_hash(senha), trocar_senha=False,
                                           ator=None, oab_numero="000000", oab_uf="SP", areas=[])
        with self.banco.transacao() as c:
            self._anotar(c, "usuarios", uid)
        self._fator("usuario", uid, segredo)
        return self.contas.usuario(uid), senha

    def _cliente(self, segredo: str) -> tuple[Usuario, str, str]:
        """O cliente de exemplo, como sairia de um cadastro confirmado (termo aceito para o atendimento; IA não)."""
        nome, email = CLIENTE
        cpf, senha = _cpf(), "-".join(secrets.token_hex(3) for _ in range(4))
        cid, agora = str(uuid.uuid4()), relogio.iso(relogio.agora())
        with self.banco.transacao() as c:
            c.execute(insert(self.banco.t("clientes")).values(
                id=cid, tipo="pf", nome_cifrado=cofre.proteger_texto(nome),
                documento_hmac=chaves.hmac_hex(self.contas._chave_dados, f"doc:pf:{cpf}"),
                documento_cifrado=cofre.proteger_texto(cpf), documento_final=cpf[-2:],
                email_hmac=self.contas._email_hmac(email), email_cifrado=cofre.proteger_texto(email),
                senha_hash=senhas.gerar_hash(senha), criado_em=agora))
            c.execute(insert(self.banco.t("consentimentos")).values(
                id=str(uuid.uuid4()), cliente_id=cid, finalidade="atendimento_juridico", versao_termo=VERSAO_TERMO,
                aceito_em=agora))
            self._anotar(c, "clientes", cid)
        self._fator("cliente", cid, segredo)
        return Usuario(cid, nome, "cliente", False, frozenset(), False), senha, cpf

    def _numerar(self, cid: str, i: int, adv: Usuario | None) -> str:
        numero = f"{PREFIXO}{i:02d}"
        t = self.banco.t("casos")
        with self.banco.transacao() as c:
            c.execute(update(t).where(t.c.id == cid).values(numero_interno=numero,
                                                             advogado_id=adv.id if adv else None))
            self._anotar(c, "casos", cid)
        return numero

    def _caso_ficticio(self, ficha: dict, i: int, adv: Usuario | None, area: str | None, quem: Usuario | None = None) -> str:
        """Um caso de cliente fictício SEM login (a equipe vê; ninguém entra no portal por ele)."""
        cat = self.triagem.catalogo
        cli, agora = str(uuid.uuid4()), relogio.iso(relogio.agora())
        with self.banco.transacao() as c:
            c.execute(insert(self.banco.t("clientes")).values(
                id=cli, tipo="pf", nome_cifrado=cofre.proteger_texto(f"(exemplo) cliente fictício {i:02d}"),
                documento_hmac=f"exemplo:{uuid.uuid4()}", documento_cifrado=cofre.proteger_texto("(fictício)"),
                documento_final="--", criado_em=agora))
            self._anotar(c, "clientes", cli)
        urg = tr.detectar_urgencia(ficha["relato"], cat, date.fromisoformat(ficha.get("data_relato", "2026-12-01")))
        cid = self.casos.criar(Ator.sistema(), cli, area, urg.nivel, list(urg.motivos))
        self._numerar(cid, i, adv)
        cl = tr.classificar_area(ficha["relato"], cat)
        with self.banco.transacao() as c:
            c.execute(insert(self.banco.t("relatos")).values(
                id=str(uuid.uuid4()), caso_id=cid, texto_cifrado=cofre.proteger_texto(ficha["relato"]),
                texto_pseudonimizado=cofre.proteger_texto(ficha["relato"]), criado_em=agora))
            c.execute(insert(self.banco.t("triagens")).values(
                caso_id=cid, versao_catalogo=cat["versao"], area_sugerida_cliente=None, confianca_motivo=cl.motivo,
                ranking_json=cofre.proteger_texto(json.dumps([{"area": x.area, "palavras": list(x.palavras)} for x in cl.ranking],
                                                             ensure_ascii=False)),
                urgencia_json=cofre.proteger_texto(json.dumps({"nivel": urg.nivel, "motivos": list(urg.motivos),
                                                               "conferir_data": urg.conferir_data,
                                                               "explicacao": list(urg.explicacao)}, ensure_ascii=False)),
                envolvidos_json=json.dumps({"pessoa": 0, "empresa": 0}), area_classificada=cl.area,
                area_classificada_confianca=cl.confianca if cl.area else None, criado_em=agora))
        ator = Ator("usuario", (adv or quem).id, "advogado")     # quem manda para a triagem é uma pessoa (o fluxo)
        self.casos.mudar_status(ator, cid, "triagem")
        return cid

    def _checklist(self, cid: str, area: str, entregues: set[str], recusa: bool) -> None:
        a = self.triagem._areas[area]
        agora = relogio.iso(relogio.agora())
        d = self.banco.t("documentos_exigidos")
        with self.banco.transacao() as c:
            for cod in dict.fromkeys(a.get("documentos_obrigatorios", []) + a.get("documentos_recomendados", [])):
                obrig = cod in a.get("documentos_obrigatorios", [])
                status, motivo = ("validado", None) if cod in entregues else ("pendente", None)
                if obrig and status == "pendente" and recusa:
                    status, motivo = "dispensado", "pedido recusado por ilícito: a análise trata só da recusa (exemplo)"
                c.execute(insert(d).values(id=str(uuid.uuid4()), caso_id=cid, codigo=cod, obrigatorio=int(obrig),
                                           origem="area", status=status, motivo=motivo, atualizado_em=agora))

    def _analise(self, cid: str, area: str, resposta: dict, adv: Usuario) -> None:
        """documentos completos → em análise → a análise do advogado-agente → pendente (fontes a conferir) → revisão."""
        self.casos.mudar_status(Ator.sistema(), cid, "documentos_completos")
        self.casos.mudar_status(Ator.sistema(), cid, "em_analise")
        valido = _validar_resposta(resposta)
        aid, agora = str(uuid.uuid4()), relogio.iso(relogio.agora())
        with self.banco.transacao() as c:
            c.execute(insert(self.banco.t("analises")).values(
                id=aid, caso_id=cid, versao=1, modelo=f"agente advogado-{area} (exemplo)",
                modelo_resposta=resposta.get("versao_modelo", "?"), resposta_json=json.dumps(resposta, ensure_ascii=False),
                schema_valido=int(valido),
                afirmacoes_pendentes=sum(1 for x in resposta.get("afirmacoes", []) if x.get("verificacao") != "verificada"),
                iniciada_em=agora, concluida_em=agora))
            for x in resposta.get("afirmacoes", []):
                c.execute(insert(self.banco.t("afirmacoes")).values(
                    id=str(uuid.uuid4()), analise_id=aid, codigo=x["id"], texto=x["texto"], fonte_id=x.get("fonte_id"),
                    artigo=x.get("artigo"), trecho_citado=x.get("trecho_citado"), verificacao="pendente"))
        if resposta.get("recusa") and valido:
            self.casos.mudar_status(Ator.sistema(), cid, "analise_concluida")
            self.casos.mudar_status(Ator.sistema(), cid, "em_revisao")
        else:
            self.casos.mudar_status(Ator.sistema(), cid, "pendente")
            self.casos.mudar_status(Ator("usuario", adv.id, "advogado"), cid, "em_revisao",
                                    "o advogado confere as fontes na revisão (exemplo: a resposta gravada entra sem a conferência no MCP 'leis')",
                                    usuario=adv)

    def _foto(self, cliente: Usuario, cid: str, linhas: list[str], nome: str) -> dict | None:
        dados = imagem(linhas)
        if dados is None:
            return None
        return self.coleta.enviar(cliente, cid, dados, nome)

    # ---------------------------------------------------------------- carregar
    def carregar(self, ator: Usuario | None = None) -> dict:
        if self.estado()["carregados"]:
            raise ErroExemplos("os exemplos já estão carregados — apague antes de carregar de novo")
        segredo = totp.novo_segredo()
        (ana, s_ana), (bruno, s_bruno) = (self._advogado(n, e, segredo) for n, e in ADVOGADOS)
        cliente, s_cli, cpf = self._cliente(segredo)
        fichas = {json.loads(a.read_text(encoding="utf-8"))["area_esperada"]: json.loads(a.read_text(encoding="utf-8"))
                  for a in sorted(CASOS.glob("*.json"))}
        respostas = {a.stem: json.loads(a.read_text(encoding="utf-8")) for a in sorted((CASOS / "respostas").glob("*.json"))}
        i, fotos = 0, 0
        # 1) os 3 casos do cliente de exemplo, abertos pelos SERVIÇOS do painel (o fluxo de verdade)
        abertos = {}
        for area, servico in DO_CLIENTE.items():
            i += 1
            r = self.triagem.enviar_relato(cliente, fichas[area]["relato"], (), servico=servico)
            self._numerar(r["id"], i, ana if area != "previdenciario" else bruno)
            abertos[area] = r["id"]
        nome_doc = _sem_acento(CLIENTE[0])
        cpf_fmt = f"{cpf[:3]}.{cpf[3:6]}.{cpf[6:9]}-{cpf[9:]}"
        consumo = abertos["consumidor"]
        enviados = [
            self._foto(cliente, consumo, ["REPUBLICA FEDERATIVA DO BRASIL", "CARTEIRA DE IDENTIDADE", "REGISTRO GERAL 12.345.678-9",
                                          f"NOME: {nome_doc}", "FILIACAO: PESSOA FICTICIA", "NATURALIDADE: CURITIBA-PR",
                                          f"CPF {cpf_fmt}"], "rg-frente.png"),
            self._foto(cliente, consumo, ["COPEL DISTRIBUICAO S.A.", "CONTA DE ENERGIA ELETRICA", "UNIDADE CONSUMIDORA 98765432",
                                          "ENDERECO DE INSTALACAO: RUA FICTICIA, 100", "CONSUMO 230 KWH",
                                          "VENCIMENTO 10/12/2026"], "conta-de-luz.png"),
            self._foto(cliente, consumo, ["DANFE - DOCUMENTO AUXILIAR DA NOTA FISCAL ELETRONICA", "EMITENTE: LOJA FICTICIA LTDA",
                                          "GELADEIRA FROST FREE 400 LITROS", "VALOR TOTAL R$ 3.499,00",
                                          "CHAVE DE ACESSO 4126 1111 2222 3333 4444"], "nota-fiscal.png"),
            self._foto(cliente, consumo, ["COMPROVANTE DE PAGAMENTO PIX", "VALOR PAGO R$ 3.499,00",
                                          "FAVORECIDO: LOJA FICTICIA LTDA", "ID DA TRANSACAO E00000000202610201234"],
                       "pix.png"),
            self._foto(cliente, abertos["trabalhista"], ["CARTEIRA DE TRABALHO E PREVIDENCIA SOCIAL", "CTPS DIGITAL",
                                                         "CONTRATO DE TRABALHO", "EMPREGADOR: TRANSPORTADORA FICTICIA LTDA",
                                                         "DATA DE ADMISSAO 01/02/2023", "CARGO: MOTORISTA"], "ctps.png"),
            self._foto(cliente, abertos["trabalhista"], ["RECIBO DE PAGAMENTO DE SALARIO", "SALARIO BASE 3.200,00",
                                                         "HORAS EXTRAS 50% 640,00", "TOTAL DE VENCIMENTOS 3.840,00",
                                                         "LIQUIDO A RECEBER 3.312,40"], "holerite.png"),
        ]
        fotos = sum(1 for x in enviados if x)
        itens = {x["item"] for x in enviados[:4] if x and x.get("item")}
        for item, decisao, motivo in (("identidade", "validar", None), ("comprovante_residencia", "validar", None),
                                      ("comprovantes_pagamento", "recusar",
                                       "a foto saiu cortada: envie o comprovante inteiro, com a data (exemplo)")):
            if item in itens:
                self.coleta.conferir(ana, consumo, item, decisao, motivo)
        # o caso do INSS já com a análise, em revisão (o cliente vê "em análise pelo escritório")
        prev = abertos["previdenciario"]
        a = self.triagem._areas["previdenciario"]
        d = self.banco.t("documentos_exigidos")
        with self.banco.transacao() as c:
            c.execute(update(d).where(and_(d.c.caso_id == prev, d.c.codigo.in_(a.get("documentos_obrigatorios", []))))
                      .values(status="validado", conferido_por=bruno.id, conferido_em=relogio.iso(relogio.agora())))
        if "previdenciario" in respostas:
            self._analise(prev, "previdenciario", respostas["previdenciario"], bruno)
        # 2) os outros casos fictícios (clientes sem login) em etapas diferentes
        for n, area in enumerate(x for x in fichas if x not in DO_CLIENTE):
            i += 1
            adv = (ana, bruno)[n % 2]
            ficha = fichas[area]
            cid = self._caso_ficticio(ficha, i, adv, area)
            self.casos.mudar_status(Ator.sistema(), cid, "aguardando_documentos")
            resposta = respostas.get(area)
            self._checklist(cid, area, set(ficha.get("documentos_entregues", [])), bool((resposta or {}).get("recusa")))
            if resposta is not None and area not in FICAM_NA_COLETA:
                self._analise(cid, area, resposta, adv)
        # 3) um relato vago: fica na triagem SEM área (para ver "Definir a área")
        i += 1
        self._caso_ficticio({"relato": VAGO}, i, None, None, quem=ana)
        linhas = ["Exemplos de demonstração no site real — dados FICTÍCIOS (apague em Casos → Exemplos de demonstração)",
                  f"Abra: http://{config.HOST}:{config.PORTA}", "",
                  "Segundo fator das contas de exemplo (todas usam a MESMA chave):", f"  chave do aplicativo: {segredo}",
                  "  No aplicativo autenticador: adicionar conta > inserir chave manualmente (baseada em tempo).",
                  "  Sem celular: python -m juridico codigo-exemplos   (mostra o código de agora)", "",
                  f"{ana.nome} — advogada; vê só os casos atribuídos a ela e os sem área", f"  e-mail: {ADVOGADOS[0][1]}",
                  f"  senha:  {s_ana}",
                  f"{bruno.nome} — advogado; vê só os casos atribuídos a ele e os sem área", f"  e-mail: {ADVOGADOS[1][1]}",
                  f"  senha:  {s_bruno}",
                  f"{CLIENTE[0]} — cliente (portal: 3 casos abertos pelos serviços, com fotos de documentos)",
                  f"  e-mail: {CLIENTE[1]}", f"  senha:  {s_cli}"]
        self.arquivo.write_text("\n".join(linhas) + "\n", encoding="utf-8")
        with self.banco.transacao() as c:
            self.auditoria.registrar(c, ator_tipo="usuario" if ator else "sistema", ator_id=ator.id if ator else None,
                                     acao="exemplos.carregados", detalhe={"casos": i, "contas": 3, "fotos": fotos})
        return {**self.estado(), "fotos": fotos}

    # ---------------------------------------------------------------- apagar
    def _fecho(self, c, ids: dict[str, list[str]]) -> dict[str, set]:
        """Tudo o que depende (pelas chaves estrangeiras) dos casos, clientes e contas de exemplo."""
        md = self.banco.meta
        alvo: dict[str, set] = {k: set(v) for k, v in ids.items()}
        mudou = True
        while mudou:
            mudou = False
            for t in md.sorted_tables:
                if t.name in ("auditoria", "dados_exemplo"):
                    continue
                pk = list(t.primary_key.columns)
                for fk in t.foreign_keys:
                    ref = fk.column.table.name
                    if ref not in alvo or not alvo[ref] or fk.column.name != "id":
                        continue
                    if len(pk) == 1 and pk[0].name == "id":
                        novos = {r[0] for r in c.execute(select(t.c.id).where(fk.parent.in_(alvo[ref])))}
                        novos -= alvo.setdefault(t.name, set())
                        if novos:
                            alvo[t.name] |= novos
                            mudou = True
        return alvo

    def _mexeu_em_dado_real(self, c, ids: dict[str, list[str]]) -> list[str]:
        """Conta de exemplo com registro em caso que NÃO é de exemplo: apagar a conta levaria junto dado real."""
        md, problemas = self.banco.meta, []
        casos = set(ids["casos"])
        for t in md.sorted_tables:
            if "caso_id" not in t.c or t.name in ("auditoria", "dados_exemplo"):
                continue
            for fk in t.foreign_keys:
                if fk.column.table.name != "usuarios" or not ids["usuarios"]:
                    continue
                n = c.execute(select(t.c.caso_id).where(and_(fk.parent.in_(ids["usuarios"]),
                                                              t.c.caso_id.notin_(casos) if casos else True))).first()
                if n is not None:
                    problemas.append(t.name)
        return sorted(set(problemas))

    def apagar(self, ator: Usuario | None = None) -> dict:
        with self.banco.leitura() as c:
            ids = self._ids(c)
        if not any(ids.values()):
            raise ErroExemplos("não há exemplos carregados")
        emails = [e for _, e in ADVOGADOS] + [CLIENTE[1]]
        md = self.banco.meta
        chaves_arquivo: list[str] = []
        with self.banco.transacao() as c:
            problemas = self._mexeu_em_dado_real(c, ids)
            if problemas:
                raise ErroExemplos("uma conta de exemplo mexeu em caso real (" + ", ".join(problemas) + "): nada foi "
                                   "apagado — fale com o suporte técnico para separar à mão")
            if c.dialect.name == "sqlite":
                c.execute(text("PRAGMA defer_foreign_keys = ON"))     # as chaves estrangeiras conferidas no fim
            # no PostgreSQL a chave estrangeira é conferida a cada DELETE; a ordem abaixo (filhos antes dos pais) basta
            alvo = self._fecho(c, ids)
            docs = self.banco.t("documentos")
            if alvo.get("documentos"):
                chaves_arquivo = [r[0] for r in c.execute(select(docs.c.chave_armazenamento)
                                                          .where(docs.c.id.in_(alvo["documentos"])))]
            contagem = {}
            for t in reversed(md.sorted_tables):
                if t.name in ("auditoria", "dados_exemplo"):
                    continue
                apagados = 0
                if t.name in alvo and alvo[t.name] and "id" in t.c:
                    apagados += c.execute(delete(t).where(t.c.id.in_(alvo[t.name]))).rowcount
                for fk in t.foreign_keys:          # tabelas sem "id" próprio (triagens, pseudônimos, áreas do advogado…)
                    ref = fk.column.table.name
                    if ref in alvo and alvo[ref] and fk.column.name == "id":
                        apagados += c.execute(delete(t).where(fk.parent.in_(alvo[ref]))).rowcount
                if "titular_tipo" in t.c and "titular_id" in t.c:   # sessões, segundo fator, códigos, redefinições…
                    for tipo, chave in (("usuario", "usuarios"), ("cliente", "clientes")):
                        if ids[chave]:
                            apagados += c.execute(delete(t).where(and_(t.c.titular_tipo == tipo,
                                                                       t.c.titular_id.in_(ids[chave])))).rowcount
                if apagados:
                    contagem[t.name] = apagados
            c.execute(delete(self.banco.t("dados_exemplo")))
            self.auditoria.registrar(c, ator_tipo="usuario" if ator else "sistema", ator_id=ator.id if ator else None,
                                     acao="exemplos.apagados", detalhe={"casos": len(ids["casos"]),
                                                                        "contas": len(ids["usuarios"]) + 1})
        for chave in chaves_arquivo:
            self.coleta._apagar_arquivo(chave)
        for e in emails:
            self.contas.esquecer_mensagens(e)
        self.arquivo.unlink(missing_ok=True)
        return {"apagado": True, "casos": len(ids["casos"]), "registros": contagem}
