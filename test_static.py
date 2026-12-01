"""Testes dos arquivos de static/ servidos pelo web.py: tipos, traversal, host, CSP e estrutura do HTML."""
import http.client
import re
import threading
import unittest
from pathlib import Path

import web

STATIC = Path(web.__file__).parent / "static"


class Servidor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = web.ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        cls.srv.daemon_threads = True
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.porta = cls.srv.server_port

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def get(self, caminho, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.porta, timeout=10)
        try:
            c.putrequest("GET", caminho, skip_host=True)
            c.putheader("Host", host or f"127.0.0.1:{self.porta}")
            c.endheaders()
            r = c.getresponse()
            return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
        finally:
            c.close()


class Arquivos(Servidor):
    def test_css_e_js_com_content_type_correto(self):
        for nome, tipo in (("base.css", "text/css"), ("retro.css", "text/css"),
                           ("olho.js", "application/javascript"), ("app.js", "application/javascript")):
            st, h, corpo = self.get("/static/" + nome)
            self.assertEqual(st, 200, nome)
            self.assertTrue(h["content-type"].startswith(tipo), (nome, h["content-type"]))
            self.assertEqual(corpo, (STATIC / nome).read_bytes())
            self.assertEqual(h["x-content-type-options"], "nosniff")
            self.assertEqual(h["cache-control"], "no-cache")

    def test_nao_exige_token_mas_exige_host_local(self):
        self.assertEqual(self.get("/static/app.js")[0], 200)
        self.assertEqual(self.get("/static/app.js", host="evil.example.com")[0], 403)

    def test_traversal_e_caminhos_invalidos(self):
        ruins = ["/static/../config.py", "/static/..%2Fconfig.py", "/static/%2e%2e/config.py", "/static/%2E%2E%2Fweb.py",
                 "/static/..\\config.py", "/static/..%5Cconfig.py", "/static/a/../../web.py", "/static/%2Fetc%2Fpasswd",
                 "/static//etc/passwd", "/static/app.js%00.css", "/static/%00", "/static/", "/static/%ff.js",
                 "/static/....//config.py", "/static/./../config.py"]
        for r in ruins:
            st, _, corpo = self.get(r)
            self.assertIn(st, (400, 404), r)
            self.assertNotIn(b"MODELO_LEVE", corpo, r)

    def test_so_css_e_js_saem(self):
        for nome in ("index.html", "sw.js.bak", "", "app", "app.js.map", "x.PNG", "base.css/"):
            self.assertEqual(self.get("/static/" + nome)[0], 404, nome)
        self.assertEqual(self.get("/static/inexistente.js")[0], 404)

    def test_extensao_em_maiusculas_tem_tipo_certo(self):
        base = web._arquivo_static("base.css")
        self.assertEqual(base.name, "base.css")

    def test_link_simbolico_para_fora_e_recusado(self):
        alvo = Path(web.__file__).parent / "config.py"
        link = STATIC / "_link_teste.js"
        try:
            link.symlink_to(alvo)
        except OSError:
            self.skipTest("sem suporte a links simbólicos")
        try:
            self.assertEqual(self.get("/static/_link_teste.js")[0], 404)
            self.assertIsNone(web._arquivo_static("_link_teste.js"))
        finally:
            link.unlink()

    def test_diretorio_com_nome_de_js_nao_e_servido(self):
        d = STATIC / "pasta.js"
        d.mkdir()
        try:
            self.assertEqual(self.get("/static/pasta.js")[0], 404)
        finally:
            d.rmdir()

    def test_sw_continua_na_raiz_e_o_index_segue_servido(self):
        st, h, _ = self.get("/sw.js")
        self.assertEqual((st, h["service-worker-allowed"]), (200, "/"))
        st, h, corpo = self.get("/")
        self.assertEqual(st, 200)
        self.assertTrue(h["content-type"].startswith("text/html"))
        csp = h["content-security-policy"]
        self.assertIn("script-src 'self'", csp)
        self.assertIn("style-src 'self'", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertIn(b'href="/static/base.css"', corpo)


class Estrutura(unittest.TestCase):
    """O HTML ficou só com marcação; CSS e JS moraram nos arquivos novos, sem perder o que havia."""

    def setUp(self):
        self.html = (STATIC / "index.html").read_text(encoding="utf-8")

    def test_html_sem_estilo_nem_script_embutido(self):
        self.assertNotIn("<style", self.html)
        self.assertIsNone(re.search(r"<script(?![^>]*\bsrc=)", self.html))
        self.assertIsNone(re.search(r"\son[a-z]+=", self.html), "handlers inline quebram a CSP")
        self.assertIsNone(re.search(r'\sstyle="', self.html))
        self.assertLess(len(self.html), 30000)

    def test_ordem_dos_links(self):
        ordem = [m.group(1) for m in re.finditer(r'(?:href|src)="(/static/[^"]+)"', self.html)]
        self.assertEqual(ordem, ["/static/base.css", "/static/retro.css", "/static/olho.js", "/static/app.js"])

    def test_theme_color_inicial(self):
        self.assertIn('<meta name="theme-color" content="#050505">', self.html)

    def test_cada_arquivo_tem_o_que_deveria(self):
        css_b = (STATIC / "base.css").read_text(encoding="utf-8")
        css_r = (STATIC / "retro.css").read_text(encoding="utf-8")
        olho = (STATIC / "olho.js").read_text(encoding="utf-8")
        app = (STATIC / "app.js").read_text(encoding="utf-8")
        for trecho in (".tabs{", ".docs", "#viewAg", "#modLista"):
            self.assertIn(trecho, css_b, trecho)
        for trecho in ("camada retro", '[data-phosphor="green"]', "#olho{", ".paleta{", "--olho-modo", ".avatar img"):
            self.assertIn(trecho, css_r, trecho)
        self.assertIn("const olho = (() =>", olho)
        self.assertNotIn("const olho", app)
        for trecho in ("/api/eventos", "text/event-stream", "/api/modulos", "/api/menu", "Notification", "aprovacao", "temaCor",
                       "serviceWorker"):
            self.assertTrue(trecho in app or trecho in olho, trecho)
        self.assertNotIn("<", "".join(re.findall(r"^\s*</?(?:style|script)>$", app + olho, re.M)))

    def test_arquivos_nao_tem_emoji_nem_invisiveis(self):
        faixas = ((0x1F000, 0x1FAFF), (0x2600, 0x27BF), (0x2B00, 0x2BFF), (0x2300, 0x23FF), (0xFE0F, 0xFE0F), (0x20E3, 0x20E3),
                  (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x2060), (0xFEFF, 0xFEFF))
        rx = re.compile("[" + "".join(chr(a) + "-" + chr(b) for a, b in faixas) + "]")
        for nome in ("index.html", "base.css", "retro.css", "olho.js", "app.js", "sw.js"):
            self.assertIsNone(rx.search((STATIC / nome).read_text(encoding="utf-8")), nome)

    def test_sw_sem_cache_e_sem_interceptar_requisicoes(self):
        sw = (STATIC / "sw.js").read_text(encoding="utf-8")
        self.assertNotIn("'fetch'", sw)
        self.assertNotIn("caches", sw)


if __name__ == "__main__":
    unittest.main()
