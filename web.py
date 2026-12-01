"""Interface web do Alfred (só biblioteca padrão do Python).

  python web.py          -> abre no PC (http://localhost:8765)
  python web.py --rede   -> também acessível pelo celular na mesma rede Wi-Fi

O acesso exige uma senha (token) criada na primeira execução e guardada em token.txt.
"""
import argparse
import hmac
import ipaddress
import json
import secrets
import socket
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import agentes
import aprovacao
import biblioteca
import brain
import config
import conversas
import internet
import menu
import modulos
import provedores
import turnos
import tools
from biblioteca import BibliotecaErro, lib

INDEX = config.BASE_DIR / "static" / "index.html"
SW = config.BASE_DIR / "static" / "sw.js"
STATIC = config.BASE_DIR / "static"
# Só estes tipos saem de static/ (CSS e JS da interface); o resto é recusado.
TIPOS_STATIC = {".css": "text/css; charset=utf-8", ".js": "application/javascript; charset=utf-8"}
MAX_BODY = 100_000

historico = brain.carregar_memoria()
_ocupado = threading.Lock()  # uma pergunta por vez (PCs modestos)
_avisos: list[str] = []
_avisos_lock = threading.Lock()


def _carregar_token() -> str:
    if config.TOKEN_FILE.exists():
        t = config.TOKEN_FILE.read_text(encoding="utf-8").strip()
        if t:
            return t
    t = secrets.token_urlsafe(16)
    config.TOKEN_FILE.write_text(t, encoding="utf-8")
    return t


TOKEN = _carregar_token()


def _ip_local() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # não envia nada; só descobre a interface
            return s.getsockname()[0]
    except OSError:
        return None


def _host_ok(header: str) -> bool:
    """Aceita só localhost ou IP literal (bloqueia DNS rebinding por nomes de domínio)."""
    h = (header or "").strip()
    if h.startswith("["):
        h = h[1 : h.find("]")]
    else:
        h = h.split(":")[0]
    if h == "localhost":
        return True
    try:
        ipaddress.ip_address(h)
        return True
    except ValueError:
        return False


def _arquivo_static(relativo: str):
    """Caminho seguro dentro de static/ (só .css e .js, sem traversal, sem links para fora) ou None."""
    try:
        nome = urllib.parse.unquote(relativo, errors="strict")
    except UnicodeError:
        return None
    if not nome or "\x00" in nome or "\\" in nome or nome.startswith("/") or nome.endswith("/") or ".." in nome.split("/"):
        return None
    alvo = STATIC / nome
    if alvo.suffix.lower() not in TIPOS_STATIC:
        return None
    try:
        real = alvo.resolve(strict=True)
        real.relative_to(STATIC.resolve())
    except (OSError, ValueError):
        return None
    return real if real.is_file() else None


class Handler(BaseHTTPRequestHandler):
    server_version = "Alfred"

    def log_message(self, *args):
        pass

    # ---- respostas ----
    def _json(self, codigo: int, obj) -> None:
        corpo = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corpo)

    def _linha(self, obj) -> None:
        self.wfile.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
        self.wfile.flush()

    def _autorizado(self) -> bool:
        if not _host_ok(self.headers.get("Host", "")):
            self._json(403, {"erro": "Acesse pelo IP ou localhost."})
            return False
        enviado = self.headers.get("Authorization", "").encode("utf-8", "ignore")
        if not hmac.compare_digest(enviado, f"Bearer {TOKEN}".encode("utf-8")):
            self._json(401, {"erro": "Senha inválida."})
            return False
        return True

    def _corpo(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            return {}
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except (ValueError, OSError):
            return {}

    # ---- rotas ----
    def do_GET(self):
        rota = self.path.split("?")[0]
        if rota in ("/", "/index.html"):
            if not _host_ok(self.headers.get("Host", "")):
                return self._json(403, {"erro": "Acesse pelo IP ou localhost."})
            html = INDEX.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; script-src 'self'; style-src 'self'; "
                "connect-src 'self'; worker-src 'self'; img-src data:; base-uri 'none'; form-action 'none'",
            )
            self.end_headers()
            return self.wfile.write(html)

        if rota.startswith("/static/"):
            # CSS e JS da interface: o navegador os busca sem o token (só o Host é checado); nada aqui tem segredo.
            if not _host_ok(self.headers.get("Host", "")):
                return self._json(403, {"erro": "Acesse pelo IP ou localhost."})
            arq = _arquivo_static(rota[len("/static/"):])
            if not arq:
                return self._json(404, {"erro": "Não encontrado."})
            dados = arq.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", TIPOS_STATIC[arq.suffix.lower()])
            self.send_header("Content-Length", str(len(dados)))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            return self.wfile.write(dados)

        if rota == "/sw.js":
            # O navegador busca o Service Worker sem o token; o arquivo é estático e não tem segredo (só o Host é checado).
            if not _host_ok(self.headers.get("Host", "")):
                return self._json(403, {"erro": "Acesse pelo IP ou localhost."})
            js = SW.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(js)))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Service-Worker-Allowed", "/")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'")
            self.end_headers()
            return self.wfile.write(js)
        if not self._autorizado():
            return
        if rota == "/api/status":
            return self._json(200, {"modelo": config.MODELO_LEVE, "pesado": config.MODELO_PESADO,
                                    "nome": config.NOME_USUARIO, "ferramentas": brain.usar_ferramentas,
                                    "provedor": provedores.descricao_ativa()})
        if rota == "/api/biblioteca":
            return self._json(200, {"documentos": lib.listar(), "resumo": lib.resumo(),
                                    "pdf": biblioteca.suporta_pdf(), "max_mb": config.MAX_UPLOAD_MB})
        if rota == "/api/internet":
            return self._json(200, internet.estado_publico())
        if rota == "/api/agentes":
            return self._json(200, agentes.publico())
        if rota == "/api/menu":
            return self._json(200, {"itens": menu.itens()})
        if rota == "/api/provedores":
            return self._json(200, provedores.estado())
        if rota == "/api/modulos":
            return self._json(200, {"modulos": modulos.listar_modulos()})
        if rota == "/api/workspace":
            return self._json(200, {"arquivos": _arquivos_ws()})
        if rota.startswith("/api/workspace/arquivo"):
            return self._ws_arquivo()
        if rota == "/api/eventos":
            return self._eventos()
        if rota == "/api/turno/ativo":
            t = turnos.ativo()
            return self._json(200, {"turno": t.id if t else None, "mensagem": t.mensagem if t else ""})
        if rota == "/api/historico":
            c = conversas.atual()
            return self._json(200, {"mensagens": historico[-60:], "id": c["id"], "titulo": c["titulo"],
                                    "modo": c["modo"]})
        if rota == "/api/modos":
            return self._json(200, {"atual": conversas.atual()["modo"], "modos": [
                {"id": k, "nome": m["nome"], "descricao": m["descricao"]} for k, m in config.MODOS.items()]})
        if rota == "/api/conversas":
            return self._json(200, {"conversas": conversas.listar(), "atual": conversas.atual()["id"]})
        if rota == "/api/avisos":
            with _avisos_lock:
                pend = list(_avisos)
                _avisos.clear()
            return self._json(200, {"avisos": pend})
        self._json(404, {"erro": "Rota não encontrada."})

    def do_POST(self):
        if not self._autorizado():
            return
        rota = self.path.split("?")[0]
        if rota == "/api/biblioteca/arquivo":
            return self._upload()
        dados = self._corpo()
        if rota == "/api/biblioteca/texto":
            return self._lib_acao(lambda: lib.adicionar_texto(dados.get("titulo") or "", dados.get("texto") or ""))
        if rota == "/api/biblioteca/remover":
            ok = lib.remover(str(dados.get("id") or ""))
            return self._json(200 if ok else 404, {"ok": ok})
        if rota == "/api/internet/decidir":
            ok = internet.decidir(str(dados.get("id") or ""), str(dados.get("decisao") or ""))
            return self._json(200 if ok else 404, {"ok": ok})
        if rota == "/api/internet/ligar":
            internet.ligar(bool(dados.get("ligada")))
            return self._json(200, {"ok": True})
        if rota == "/api/internet/permitir":
            ok, msg = internet.permitir_manual(str(dados.get("host") or ""))
            return self._json(200 if ok else 400, {"ok": ok, "mensagem": msg})
        if rota == "/api/internet/bloquear":
            host = internet.normalizar_host(str(dados.get("host") or ""))
            if not host:
                return self._json(400, {"ok": False, "mensagem": "Endereço inválido."})
            internet._adicionar("bloqueados", host, motivo="bloqueado pelo usuario")
            internet.remover("permitidos", host)
            return self._json(200, {"ok": True, "mensagem": f"Bloqueado: {host}"})
        if rota == "/api/internet/remover":
            ok = internet.remover(str(dados.get("lista") or ""), str(dados.get("host") or ""))
            return self._json(200 if ok else 404, {"ok": ok})
        if rota.startswith("/api/conversas/") or rota == "/api/modo":
            return self._conversas(rota, dados)
        if rota == "/api/cancelar":
            t = turnos.obter(str(dados.get("turno") or "")) or turnos.ativo()
            if t:
                turnos.cancelar(t)
            return self._json(200, {"ok": bool(t)})
        if rota == "/api/aprovacao/decidir":
            ok = aprovacao.decidir(str(dados.get("id") or ""), bool(dados.get("aprovado")))
            return self._json(200 if ok else 404, {"ok": ok})
        if rota == "/api/provedores":
            if not _ocupado.acquire(timeout=2):  # trocar no meio de uma resposta misturaria os dois modelos
                return self._json(429, {"erro": "O Alfred está respondendo; tente de novo."})
            try:
                modelo = dados.get("modelo")
                r = provedores.definir_provedor(str(dados.get("provedor") or ""), modelo if isinstance(modelo, str) else None)
            except ValueError as e:
                return self._json(400, {"erro": str(e)})
            finally:
                _ocupado.release()
            return self._json(200, {**provedores.estado(), "aviso": r["aviso"]})
        if rota.startswith("/api/modulos/") and rota.endswith("/toggle"):
            nome = urllib.parse.unquote(rota[len("/api/modulos/"):-len("/toggle")])
            m = modulos.alternar_modulo(nome, dados["ativo"] if isinstance(dados.get("ativo"), bool) else None)
            return self._json(200 if m else 404, {"ok": bool(m), "modulo": m})
        if rota == "/api/agentes/ativo":
            ok = agentes.definir_ativo(str(dados.get("id") or ""), bool(dados.get("ativo")))
            return self._json(200 if ok else 404, {"ok": ok})
        if rota == "/api/agentes/auto":
            agentes.definir_auto(bool(dados.get("auto")))
            return self._json(200, {"ok": True})
        if rota == "/api/agentes/criar":
            ok, msg = agentes.criar(*[str(dados.get(k) or "") for k in (
                "departamento", "id", "nome", "descricao", "palavras", "ferramentas", "prompt")])
            return self._json(200 if ok else 400, {"ok": ok, "mensagem": msg})
        if rota == "/api/workspace/remover":
            ok = _remover_ws(str(dados.get("nome") or ""))
            return self._json(200 if ok else 404, {"ok": ok})
        if rota == "/api/chat":
            return self._chat((dados.get("mensagem") or "").strip())
        if rota == "/api/comando":
            return self._comando((dados.get("comando") or "").strip())
        self._json(404, {"erro": "Rota não encontrada."})

    def _conversas(self, rota: str, d: dict) -> None:
        """Trocar de conversa ou de modo só é possível com o Alfred parado (senão a resposta iria para a conversa errada)."""
        cid = str(d.get("id") or "")
        if rota == "/api/conversas/marcar":
            ok = conversas.marcar(cid, bool(d.get("pendente")))
            return self._json(200 if ok else 404, {"ok": ok})
        if rota == "/api/conversas/renomear":
            ok = conversas.renomear(cid, str(d.get("titulo") or ""))
            return self._json(200 if ok else 400, {"ok": ok})
        if not _ocupado.acquire(timeout=2):
            return self._json(429, {"erro": "O Alfred está respondendo; espere ele terminar ou pare a resposta."})
        try:
            if rota == "/api/modo":
                ok = conversas.definir_modo(str(d.get("modo") or ""))
                return self._json(200 if ok else 400, {"ok": ok})
            if rota == "/api/conversas/nova":
                c = conversas.nova(str(d.get("modo") or "geral"))
            elif rota == "/api/conversas/abrir":
                c = conversas.abrir(cid)
                if not c:
                    return self._json(404, {"erro": "Conversa não encontrada."})
            elif rota == "/api/conversas/apagar":
                if not conversas.apagar(cid):
                    return self._json(404, {"ok": False})
                c = conversas.atual()
            else:
                return self._json(404, {"erro": "Rota não encontrada."})
            historico[:] = c["mensagens"]
            self._json(200, {"ok": True, "id": c["id"], "titulo": c["titulo"], "modo": c["modo"],
                             "mensagens": historico[-60:]})
        finally:
            _ocupado.release()

    def _ws_arquivo(self) -> None:
        """Entrega um arquivo do workspace como texto puro (nunca como página: o navegador não executa nada)."""
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        try:
            p = tools._no_workspace((q.get("nome") or [""])[0])
            if not p.is_file():
                raise FileNotFoundError
            dados = p.read_bytes()[:2_000_000]
        except (PermissionError, OSError):
            return self._json(404, {"erro": "Arquivo não encontrado."})
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
        self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + urllib.parse.quote(p.name)
                         if (q.get("baixar") or [""])[0] == "1" else "inline")
        self.send_header("Content-Length", str(len(dados)))
        self.end_headers()
        self.wfile.write(dados)

    def _lib_acao(self, fn) -> None:
        try:
            meta, novo = fn()
        except BibliotecaErro as e:
            return self._json(400, {"erro": str(e)})
        except Exception as e:
            return self._json(500, {"erro": f"Falha ao processar ({type(e).__name__})."})
        self._json(200, {"documento": meta, "novo": novo})

    def _upload(self) -> None:
        """Recebe um arquivo cru (corpo = bytes; nome vai no cabeçalho X-Nome, codificado)."""
        limite = config.MAX_UPLOAD_MB * 1024 * 1024
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return self._json(400, {"erro": "Arquivo vazio."})
        if n > limite:
            self.close_connection = True
            return self._json(413, {"erro": f"Arquivo maior que {config.MAX_UPLOAD_MB} MB."})
        nome = urllib.parse.unquote(self.headers.get("X-Nome", "arquivo"))
        try:
            dados = self.rfile.read(n)
        except OSError:
            return
        self._lib_acao(lambda: lib.adicionar_arquivo(nome, dados))

    def _chat(self, mensagem: str) -> None:
        """Inicia a pergunta em segundo plano e devolve o id do turno; os eventos vêm por SSE (/api/eventos)."""
        if not mensagem:
            return self._json(400, {"erro": "Mensagem vazia."})
        if not _ocupado.acquire(blocking=False):
            return self._json(429, {"erro": "O Alfred ainda está respondendo outra pergunta."})
        try:
            t = turnos.iniciar(lambda: brain.turno(historico, mensagem), mensagem, _ocupado.release)
        except BaseException:
            _ocupado.release()
            raise
        self._json(202, {"turno": t.id})

    def _eventos(self) -> None:
        """Server-Sent Events: GET /api/eventos?turno=ID&desde=N (ou cabeçalho Last-Event-ID, usado ao reconectar)."""
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        t = turnos.obter((q.get("turno") or [""])[0])
        if not t:
            return self._json(404, {"erro": "Pergunta não encontrada (talvez já tenha expirado)."})
        try:
            desde = int(self.headers.get("Last-Event-ID") or (q.get("desde") or ["0"])[0])
        except ValueError:
            desde = 0
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            for quadro in turnos.fluxo(t, desde):
                self.wfile.write(quadro)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass  # a tela saiu: a pergunta continua em segundo plano e dá para reconectar

    def _comando(self, cmd: str) -> None:
        if not cmd.startswith("/"):
            return self._json(400, {"erro": "Comando inválido."})
        if cmd == "/limpar":
            if not _ocupado.acquire(timeout=2):
                return self._json(429, {"erro": "O Alfred está respondendo; tente de novo."})
            try:
                historico.clear()
                conversas.limpar_atual()
            finally:
                _ocupado.release()
            return self._json(200, {"saida": "Memória limpa."})
        if not _ocupado.acquire(timeout=2):
            return self._json(429, {"erro": "O Alfred está respondendo; tente de novo."})
        try:
            saida = brain.atalho(cmd)
            historico[:] = brain.carregar_memoria()
        finally:
            _ocupado.release()
        self._json(200, {"saida": saida if saida is not None else "Comando desconhecido. Use /ajuda."})


def _arquivos_ws() -> list:
    ws = tools._workspace()
    out = []
    for f in sorted(ws.rglob("*"), key=lambda x: -x.stat().st_mtime if x.is_file() else 0):
        if f.is_file() and len(out) < 100:
            out.append({"nome": f.relative_to(ws).as_posix(), "tamanho": f.stat().st_size,
                        "em": int(f.stat().st_mtime)})
    return out


def _remover_ws(nome: str) -> bool:
    try:
        p = tools._no_workspace(nome)
        if p.is_file():
            p.unlink()
            return True
    except (PermissionError, OSError):
        pass
    return False


def _novo_aviso(texto: str) -> None:
    with _avisos_lock:
        _avisos.append(texto)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Interface web do Alfred")
    ap.add_argument("--rede", action="store_true", help="permite acesso por outros aparelhos da rede")
    ap.add_argument("--porta", type=int, default=config.WEB_PORTA)
    ap.add_argument("--sem-navegador", action="store_true")
    a = ap.parse_args(argv)

    host = "0.0.0.0" if a.rede else "127.0.0.1"
    try:
        servidor = ThreadingHTTPServer((host, a.porta), Handler)
    except OSError as e:
        raise SystemExit(f"Não consegui abrir a porta {a.porta}: {e}")
    servidor.daemon_threads = True
    tools.iniciar_vigia(_novo_aviso)

    url_local = f"http://localhost:{a.porta}/#t={TOKEN}"
    print("Alfred web no ar.")
    print(f"  Neste PC:   {url_local}")
    if a.rede:
        ip = _ip_local()
        if ip:
            print(f"  No celular: http://{ip}:{a.porta}/#t={TOKEN}   (mesma rede Wi-Fi)")
        print("  Atenção: quem tiver esse link controla o Alfred. Use só em rede de confiança.")
    else:
        print("  Para usar no celular: python web.py --rede")
    print("  Ctrl+C para encerrar.\n")

    if not a.rede and not a.sem_navegador:
        threading.Timer(0.8, lambda: webbrowser.open(url_local)).start()
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\nAlfred encerrado.")


if __name__ == "__main__":
    main()
