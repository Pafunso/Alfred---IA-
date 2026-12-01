"""Pedidos de aprovação: o Alfred para e espera você decidir antes de fazer algo sensível (ex.: rodar código)."""
import threading
import time
import uuid

import config
import internet

_lock = threading.Lock()
_pendentes = {}


def pedir(titulo: str, detalhe: str) -> bool:
    """Mostra um cartão de aprovação na interface e espera. Sem interface ou sem resposta: nega."""
    emitir = getattr(internet.contexto, "emitir", None)
    if not emitir:
        return False
    pid = uuid.uuid4().hex[:8]
    item = {"ev": threading.Event(), "ok": False, "decidido": False}
    with _lock:
        _pendentes[pid] = item
    emitir(("aprovacao", {"id": pid, "titulo": titulo, "detalhe": detalhe[:6000], "tempo": config.APROVACAO_TEMPO,
          "ate": time.time() + config.APROVACAO_TEMPO}))
    item["ev"].wait(config.APROVACAO_TEMPO)
    with _lock:
        _pendentes.pop(pid, None)
    emitir(("decisao", {"id": pid, "resultado": ("aprovado" if item["ok"] else "negado") if item["decidido"] else "expirou"}))
    return item["ok"]


def decidir(pid: str, aprovado: bool) -> bool:
    with _lock:
        item = _pendentes.get(pid)
    if not item:
        return False
    item["ok"] = bool(aprovado)
    item["decidido"] = True
    item["ev"].set()
    return True


def cancelar_pendentes() -> None:
    with _lock:
        for item in _pendentes.values():
            item["ev"].set()
