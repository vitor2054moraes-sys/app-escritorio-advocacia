"""O atalho da área de trabalho: clicar com o site aberto só abre o navegador; porta com outro programa não é usada."""
import socket

from juridico import __main__ as cli


def _porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_porta_livre_ocupada_por_outro_programa():
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    assert cli._ja_no_ar(_porta_livre()) is False

    class Outro(BaseHTTPRequestHandler):       # outro programa na porta: não é o nosso /api/saude
        def do_GET(self):
            self.send_error(404)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Outro)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert cli._ja_no_ar(srv.server_address[1]) is None
    finally:
        srv.shutdown()


def test_segundo_clique_com_o_site_no_ar_so_abre_o_navegador(monkeypatch):
    abertos = []
    monkeypatch.setattr(cli, "_ja_no_ar", lambda porta: True)
    monkeypatch.setattr(cli.webbrowser, "open", abertos.append)
    monkeypatch.setattr(cli, "_log", lambda local: (_ for _ in ()).throw(AssertionError("não devia abrir o banco")))
    assert cli.main(["app", "--porta", "8790"]) == 0 and abertos == ["http://127.0.0.1:8790"]


def test_resposta_estranha_na_porta_conta_como_outro_programa():
    """Redirecionamento ou JSON que não é objeto: a porta está com outro programa (o app não confunde nem cai)."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Estranho(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.server.modo == "redireciona":
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:1/")
                self.end_headers()
                return
            corpo = json.dumps([]).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)

        def log_message(self, *a):
            pass

    for modo in ("redireciona", "lista"):
        srv = HTTPServer(("127.0.0.1", 0), Estranho)
        srv.modo = modo
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            assert cli._ja_no_ar(srv.server_address[1]) is None, modo
        finally:
            srv.shutdown()
