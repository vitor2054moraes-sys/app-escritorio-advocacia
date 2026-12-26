"""Linha de comando.

    python -m juridico app [--porta 8790] [--sem-navegador]
    python -m juridico auditoria          # confere a cadeia da auditoria
    python -m juridico demo [--porta 8791] [--sem-navegador]   # demonstração com dados FICTÍCIOS, em pasta própria
    python -m juridico codigo-demo        # o código do segundo fator de agora, para as contas da equipe da demonstração
    python -m juridico zerar-segundo-fator --email X   # perdeu o celular e os códigos (só neste computador)
    python -m juridico chave-mestra       # gera uma chave para o cofre AES-GCM (Linux/nuvem: JURIDICO_CHAVE_MESTRA)
    python -m juridico piloto [--demo] [--exemplos incluir|excluir|so] [--desde AAAA-MM-DD] [--area X]
                              [--preco-entrada US$ --preco-saida US$] [--saida arquivo.md]   # medidas do piloto
"""
from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import sys
import threading
import urllib.request
import webbrowser

from . import config, locais


# aberto pelo atalho (pythonw): não há terminal para escrever. Medido UMA vez, ao carregar — depois o _log troca a
# saída por um arquivo e a pergunta passaria a dar outra resposta
SEM_JANELA = sys.stdout is None or sys.stderr is None


def _log(local: locais.Local) -> None:
    local.logs.mkdir(parents=True, exist_ok=True)
    arq = logging.handlers.RotatingFileHandler(local.logs / "app.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    if SEM_JANELA:   # a saída do servidor (uvicorn) vai para um arquivo, fora do OneDrive, girado ao abrir o app
        saida = local.logs / "servidor.log"
        if saida.exists() and saida.stat().st_size > 1_000_000:
            for i in (2, 1):                     # servidor.log.2 → .3, .1 → .2 (o .3 antigo sai)
                velho = local.logs / f"servidor.log.{i}"
                if velho.exists():
                    velho.replace(local.logs / f"servidor.log.{i + 1}")
            saida.replace(local.logs / "servidor.log.1")
        sys.stdout = sys.stderr = open(saida, "a", encoding="utf-8", buffering=1)  # noqa: SIM115 — vive com o processo
    # sem janela, o StreamHandler escreveria no servidor.log tudo o que já vai para o app.log (revisão, sessão 05)
    logging.basicConfig(level=logging.INFO, handlers=[arq] if SEM_JANELA else [arq, logging.StreamHandler()],
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


class _SemRedirecionar(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None            # quem responde na porta não manda o atalho para outro lugar


def _ja_no_ar(porta: int) -> bool | None:
    """True = este app já responde na porta; None = a porta está com OUTRO programa; False = livre.
    Sem proxy do sistema (a pergunta é ao próprio computador), sem seguir redirecionamento e lendo no máximo 4 KB."""
    abridor = urllib.request.build_opener(urllib.request.ProxyHandler({}), _SemRedirecionar)
    try:   # endereço fixo (127.0.0.1): só o próprio computador
        with abridor.open(f"http://{config.HOST}:{porta}/api/saude", timeout=1.5) as r:  # nosemgrep
            corpo = json.loads(r.read(4096).decode("utf-8"))
        return True if isinstance(corpo, dict) and corpo.get("nome") == config.NOME else None
    except Exception:  # noqa: BLE001 — qualquer resposta estranha: confere só se a porta está ocupada
        import socket
        with socket.socket() as s:
            s.settimeout(0.5)
            return None if s.connect_ex((config.HOST, porta)) == 0 else False


def _piloto(args) -> int:
    """Só LÊ o banco (sessão 25): não migra, não cria pasta, chave nem código de primeiro acesso."""
    from .casos_de_uso.piloto import Piloto, relatorio
    from .infra.banco import Banco
    if (args.preco_entrada is None) != (args.preco_saida is None):
        print("Informe os dois preços (--preco-entrada e --preco-saida) ou nenhum.", file=sys.stderr)
        return 2
    if args.demo:
        from . import demo
        local = demo.pasta_demo()
    else:
        local = locais.padrao()
    url = config.banco_url()
    if not url and not local.banco.exists():
        print(f"Não há banco em {local.banco}: abra o site (ou a demonstração) uma vez antes.", file=sys.stderr)
        return 1
    banco = Banco(url or f"sqlite:///{local.banco.as_posix()}")
    try:
        banco.meta.reflect(bind=banco.engine)
        medidas = Piloto(banco).medir(args.exemplos, args.desde, args.area, args.preco_entrada, args.preco_saida)
    except ValueError as e:
        print(f"Filtro inválido: {e}", file=sys.stderr)
        return 2
    finally:
        banco.fechar()
    texto = relatorio(medidas)
    if args.saida:
        from pathlib import Path
        Path(args.saida).write_text(texto, encoding="utf-8")
    print(texto, end="")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="juridico")
    sub = p.add_subparsers(dest="comando", required=True)
    a = sub.add_parser("app", help="sobe o site local")
    a.add_argument("--porta", type=int, default=config.PORTA)
    a.add_argument("--sem-navegador", action="store_true")
    sub.add_parser("auditoria", help="confere a cadeia da auditoria")
    d = sub.add_parser("demo", help="demonstração com dados fictícios (pasta e porta próprias)")
    d.add_argument("--porta", type=int, default=8791)
    d.add_argument("--sem-navegador", action="store_true")
    sub.add_parser("codigo-demo", help="código do segundo fator de agora (só a demonstração)")
    e = sub.add_parser("exemplos", help="carrega (ou --apagar) os exemplos de demonstração no site real")
    e.add_argument("--apagar", action="store_true")
    sub.add_parser("codigo-exemplos", help="código do segundo fator de agora das contas de exemplo do site real")
    sub.add_parser("copia", help="faz agora uma cópia de segurança do site real (banco, arquivos e chaves)")
    z = sub.add_parser("zerar-segundo-fator", help="zera o segundo fator de uma conta (perdeu o celular e os códigos)")
    z.add_argument("--email", required=True)
    sub.add_parser("chave-mestra", help="gera uma chave mestra para o cofre AES-GCM (Linux/nuvem)")
    pl = sub.add_parser("piloto", help="medidas do piloto: tempo por etapa, afirmações, revisões e tokens (sem dado "
                                       "pessoal; docs/piloto.md)")
    pl.add_argument("--demo", action="store_true", help="mede a demonstração (a pasta -demo), não o site real")
    pl.add_argument("--exemplos", choices=("incluir", "excluir", "so"), default="incluir",
                    help="os exemplos apagáveis do site real: incluir (padrão), excluir ou só eles")
    pl.add_argument("--desde", help="só os casos criados a partir de AAAA-MM-DD")
    pl.add_argument("--area", help="só uma área (o código de docs/areas.json)")
    pl.add_argument("--preco-entrada", type=float, help="US$ por milhão de tokens de entrada (sem os dois, sem custo)")
    pl.add_argument("--preco-saida", type=float, help="US$ por milhão de tokens de saída")
    pl.add_argument("--saida", help="grava o relatório neste arquivo (UTF-8) além de mostrar")
    args = p.parse_args(argv)

    if args.comando == "chave-mestra":
        from .infra import cofre
        print("Guarde no gerenciador de segredos e entregue ao app como JURIDICO_CHAVE_MESTRA (nunca no git):")
        print(cofre.nova_chave_mestra())
        return 0

    if args.comando == "codigo-demo":
        from . import demo
        try:
            print(f"Código de agora (vale ~30 s): {demo.codigo_agora()}")
        except (FileNotFoundError, RuntimeError):
            print("A demonstração ainda não foi montada: rode .\\demo.ps1 (ou python -m juridico demo) primeiro.")
            return 1
        return 0

    if args.comando == "piloto":
        return _piloto(args)

    from .api.app import criar_app, montar_servicos

    if args.comando in ("app", "demo") and _ja_no_ar(args.porta):
        # clicou no atalho (ou rodou de novo) com o site já aberto: só abre o navegador, sem mexer no banco
        if not args.sem_navegador:
            webbrowser.open(f"http://{config.HOST}:{args.porta}")
        return 0
    if args.comando == "demo":
        from . import demo
        r = demo.carregar()
        local = demo.pasta_demo()
        _log(local)
        print(f"Demonstração montada em {r['pasta']} — logins em {r['acesso']}")
        from .infra.ia import IaGravada
        servicos = montar_servicos(local, modelo_ia=IaGravada(),   # a análise da IA usa as respostas gravadas (sem custo)
                                   consulta_datajud=demo.DATAJUD, consulta_djen=demo.DJEN)  # e o DataJud, andamentos fictícios (nada sai)
        return _servir(criar_app(servicos, url_publica=f"http://{config.HOST}:{args.porta}"), args.porta,
                       args.sem_navegador)
    local = locais.padrao().criar()
    _log(local)
    servicos = montar_servicos(local)
    if args.comando == "auditoria":
        print(json.dumps(servicos.auditoria.verificar(), ensure_ascii=False))
        return 0
    if args.comando == "exemplos":
        r = servicos.exemplos.apagar() if args.apagar else servicos.exemplos.carregar()
        print(json.dumps(r, ensure_ascii=False))
        return 0
    if args.comando == "copia":
        from .infra import copia_seguranca
        print(f"Cópia feita: {copia_seguranca.fazer(local)}")
        return 0
    if args.comando == "codigo-exemplos":
        print(f"Código de agora (vale ~30 s): {servicos.exemplos.codigo_agora()}")
        return 0
    if args.comando == "zerar-segundo-fator":
        havia = servicos.contas.zerar_segundo_fator_local(args.email)
        print("Feito: no próximo login a conta cadastra o aplicativo de novo." if havia else
              "Nada a zerar (sem conta com esse e-mail ou sem segundo fator).")
        return 0
    if servicos.contas.primeiro_acesso_pendente():
        logging.getLogger("juridico").info("primeiro acesso pendente: o código está em %s", local.primeiro_acesso)
    from .infra import copia_seguranca
    # sessão 08: cópia ao subir e a cada 24 h (só o site real); sessão 30: e uma prova por mês
    copia_seguranca.Agendador(local, servicos.contas.prova_da_copia).iniciar()
    return _servir(criar_app(servicos, url_publica=f"http://{config.HOST}:{args.porta}"), args.porta,
                   args.sem_navegador)


def _servir(app, porta: int, sem_navegador: bool) -> int:
    import uvicorn

    url = f"http://{config.HOST}:{porta}"
    if _ja_no_ar(porta) is None:
        logging.getLogger("juridico").error("a porta %s está com outro programa; feche-o ou use --porta", porta)
        return 1
    if not sem_navegador:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    fila = app.state.servicos.fila      # sessão 13: o trabalhador da fila (a análise da IA) só roda no servidor
    fila.iniciar()
    try:
        uvicorn.run(app, host=config.HOST, port=porta, log_level="warning" if SEM_JANELA else "info", server_header=False)
    finally:
        fila.parar()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
