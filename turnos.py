"""Perguntas em segundo plano, com os eventos transmitidos por Server-Sent Events (SSE).

O navegador inicia a pergunta (POST /api/chat) e acompanha por GET /api/eventos. Os eventos ficam guardados em memória:
se a conexão cair (celular que trocou de rede, aba recarregada), ele reconecta e continua de onde parou, sem perder
a resposta nem o pedido de aprovação pendente. Para parar de verdade, use cancelar()."""
import json
import threading
import time
import uuid

import aprovacao
import internet

MAX_EVENTOS = 60000
GUARDAR_SEGUNDOS = 900
GUARDAR_QTD = 12


class Turno:
    def __init__(self, mensagem: str):
        self.id = uuid.uuid4().hex[:12]
        self.mensagem = mensagem
        self.eventos = []          # [(tipo, dado)]; o id SSE de cada um é a posição + 1
        self.cond = threading.Condition()
        self.fim = False
        self.cancelado = False
        self.decisoes = {}         # id do pedido -> resultado
        self.inicio = time.time()
        self.terminou = None

    def publicar(self, tipo: str, dado=None) -> None:
        with self.cond:
            if len(self.eventos) >= MAX_EVENTOS and tipo not in ("fim", "erro", "decisao"):
                return
            if tipo == "decisao" and isinstance(dado, dict):
                self.decisoes[dado.get("id")] = dado.get("resultado")
            self.eventos.append((tipo, dado))
            if tipo == "fim":
                self.fim = True
                self.terminou = time.time()
            self.cond.notify_all()


_turnos = {}
_ativo = None
_lock = threading.Lock()


def _limpar_antigos() -> None:
    agora = time.time()
    fins = sorted((t for t in _turnos.values() if t.fim), key=lambda t: t.terminou or 0)
    for t in fins:
        if agora - (t.terminou or agora) > GUARDAR_SEGUNDOS or len(fins) > GUARDAR_QTD:
            _turnos.pop(t.id, None)
            fins = [x for x in fins if x is not t]


def iniciar(fabrica, mensagem: str, liberar) -> Turno:
    """fabrica() devolve o gerador de eventos (brain.turno). liberar() é chamado quando o turno termina."""
    global _ativo
    t = Turno(mensagem)
    with _lock:
        _limpar_antigos()
        _turnos[t.id] = t
        _ativo = t
    threading.Thread(target=_rodar, args=(t, fabrica, liberar), daemon=True).start()
    return t


def _rodar(t: Turno, fabrica, liberar) -> None:
    global _ativo
    gen = None
    try:
        gen = fabrica()
        for tipo, dado in gen:
            if t.cancelado:
                break
            if tipo != "ping":  # o ping só existia para manter a conexão antiga; o SSE tem o seu próprio
                t.publicar(tipo, dado)
    except Exception as e:
        t.publicar("erro", f"Não consegui falar com o Ollama ({e}). Confira se ele está rodando e se o modelo foi baixado.")
    finally:
        if gen is not None:
            try:
                gen.close()  # desfaz a pergunta pendente quando foi cancelada
            except Exception:
                pass
        t.publicar("fim", None)
        with _lock:
            if _ativo is t:
                _ativo = None
        liberar()


def obter(tid: str):
    with _lock:
        return _turnos.get(tid or "")


def ativo():
    with _lock:
        t = _ativo
    return t if t and not t.fim else None


def cancelar(t: Turno) -> None:
    """Para o turno: nega pedidos pendentes e avisa a tela na hora (a geração termina no próximo trecho)."""
    if t.fim or t.cancelado:
        return
    t.cancelado = True
    aprovacao.cancelar_pendentes()
    internet.cancelar_pendentes()
    t.publicar("cancelado", None)


def _dado_para_enviar(t: Turno, tipo: str, dado):
    """Pedidos de aprovação/permissão: manda o tempo restante real e o resultado, se já decidido (vale para reconexões)."""
    if tipo in ("aprovacao", "permissao") and isinstance(dado, dict):
        d = {k: v for k, v in dado.items() if k != "ate"}
        d["tempo"] = max(0, int(round(dado.get("ate", 0) - time.time())))
        if d["id"] in t.decisoes:
            d["decidido"] = t.decisoes[d["id"]]
        elif d["tempo"] <= 0 or t.cancelado or t.fim:  # acabou sem resposta: o pedido não vale mais
            d["decidido"] = "expirou"
        return d
    return dado


def quadro(t: Turno, n: int) -> bytes:
    tipo, dado = t.eventos[n]
    corpo = json.dumps(_dado_para_enviar(t, tipo, dado), ensure_ascii=False)
    return f"id: {n + 1}\nevent: {tipo}\ndata: {corpo}\n\n".encode("utf-8")


def fluxo(t: Turno, desde: int = 0, intervalo: float = 10.0):
    """Gera os quadros SSE a partir do evento 'desde' (quantos o cliente já recebeu). Termina depois do 'fim'."""
    yield b"retry: 2000\n\n"
    n = max(0, desde)
    while True:
        with t.cond:
            if len(t.eventos) <= n and not t.fim:
                t.cond.wait(intervalo)
            total = len(t.eventos)
        if n >= total:
            if t.fim:
                return
            yield b": ping\n\n"  # mantém a conexão viva em redes de celular
            continue
        while n < total:
            yield quadro(t, n)
            if t.eventos[n][0] == "fim":
                return
            n += 1
