"""Conversas salvas do Alfred: cada conversa é um arquivo em conversas/, com título, modo e mensagens.
Dá para deixar uma conversa 'para depois' e retomar de onde parou, em qualquer aparelho que acesse o Alfred."""
import json
import os
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path

import config

_lock = threading.RLock()
_atual_id = None
ID = re.compile(r"^[0-9a-f]{10}$")
MAX_MENSAGENS = 400
MAX_CONVERSAS = 300


def _pasta() -> Path:
    p = Path(config.CONVERSAS_DIR)
    p.mkdir(exist_ok=True)
    return p


def _arq(cid: str) -> Path:
    if not ID.match(cid or ""):
        raise ValueError("id de conversa inválido")
    return _pasta() / f"{cid}.json"


def _agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _ler(cid: str):
    try:
        d = json.loads(_arq(cid).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or not isinstance(d.get("mensagens"), list):
        return None
    d["id"] = cid
    d["modo"] = d.get("modo") if d.get("modo") in config.MODOS else "geral"
    d["titulo"] = str(d.get("titulo") or "")[:80]
    d["pendente"] = bool(d.get("pendente"))
    d["resumo"] = str(d.get("resumo") or "")[: config.MAX_RESUMO_CHARS]
    n = d.get("resumo_n")
    d["resumo_n"] = n if isinstance(n, int) and 0 <= n <= len(d["mensagens"]) else 0
    if not d["resumo_n"]:
        d["resumo"] = ""
    return d


def _gravar(d: dict) -> None:
    arq = _arq(d["id"])
    tmp = arq.with_suffix(".tmp")
    tmp.write_text(json.dumps({k: d[k] for k in ("titulo", "modo", "criada", "atualizada", "pendente",
                                                           "resumo", "resumo_n", "mensagens")},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, arq)


def _ids() -> list:
    return [p.stem for p in _pasta().glob("*.json") if ID.match(p.stem)]


def _nova(modo: str = "geral", mensagens=None, titulo: str = "") -> dict:
    d = {"id": uuid.uuid4().hex[:10], "titulo": titulo, "modo": modo if modo in config.MODOS else "geral",
         "criada": _agora(), "atualizada": _agora(), "pendente": False, "resumo": "", "resumo_n": 0,
         "mensagens": mensagens or []}
    _gravar(d)
    return d


def _limpar_vazia(cid) -> None:
    """Conversa aberta e abandonada sem nenhuma mensagem não vira lixo na lista."""
    if not cid:
        return
    d = _ler(cid)
    if d and not d["mensagens"]:
        try:
            _arq(cid).unlink()
        except OSError:
            pass


def atual() -> dict:
    """Conversa em uso. Sem nenhuma, importa a memória antiga (memoria.json) ou cria uma nova."""
    global _atual_id
    with _lock:
        if _atual_id:
            d = _ler(_atual_id)
            if d:
                return d
        todas = [d for d in (_ler(i) for i in _ids()) if d]
        if todas:
            d = max(todas, key=lambda x: x.get("atualizada", ""))
        else:
            antigas = []
            try:
                antigas = json.loads(Path(config.MEMORIA_FILE).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            d = _nova(mensagens=antigas if isinstance(antigas, list) and antigas else [],
                      titulo="Conversa anterior" if antigas else "")
        _atual_id = d["id"]
        return d


def nova(modo: str = "geral") -> dict:
    global _atual_id
    with _lock:
        cur = atual()
        if not cur["mensagens"]:  # já está numa conversa em branco: só troca o modo
            cur["modo"] = modo if modo in config.MODOS else cur["modo"]
            _gravar(cur)
            return cur
        d = _nova(modo)
        _atual_id = d["id"]
        return d


def abrir(cid: str):
    global _atual_id
    with _lock:
        d = _ler(cid) if ID.match(cid or "") else None
        if not d:
            return None
        anterior = _atual_id
        _atual_id = cid
        if anterior != cid:
            _limpar_vazia(anterior)
        return d


def salvar(mensagens: list) -> None:
    """Grava as mensagens na conversa em uso (e dá um título a partir da primeira pergunta)."""
    with _lock:
        d = atual()
        excesso = len(mensagens) - MAX_MENSAGENS
        if excesso > 0:  # corta a lista de quem chamou também, para os índices do resumo continuarem valendo
            del mensagens[:excesso]
            d["resumo_n"] = max(0, d["resumo_n"] - excesso)
        d["mensagens"] = list(mensagens)
        if not d["titulo"]:
            for m in d["mensagens"]:
                if m.get("role") == "user" and m.get("content"):
                    d["titulo"] = re.sub(r"\s+", " ", m["content"]).strip()[:60]
                    break
        d["atualizada"] = _agora()
        _gravar(d)


def definir_modo(modo: str) -> bool:
    if modo not in config.MODOS:
        return False
    with _lock:
        d = atual()
        d["modo"] = modo
        _gravar(d)
    return True


def marcar(cid: str, pendente: bool) -> bool:
    with _lock:
        d = _ler(cid) if ID.match(cid or "") else None
        if not d:
            return False
        d["pendente"] = bool(pendente)
        _gravar(d)
        return True


def renomear(cid: str, titulo: str) -> bool:
    titulo = re.sub(r"\s+", " ", titulo or "").strip()[:60]
    with _lock:
        d = _ler(cid) if ID.match(cid or "") else None
        if not d or not titulo:
            return False
        d["titulo"] = titulo
        _gravar(d)
        return True


def apagar(cid: str) -> bool:
    """Apaga uma conversa. Se era a que estava aberta, volta uma em branco."""
    global _atual_id
    with _lock:
        if not ID.match(cid or "") or not _arq(cid).exists():
            return False
        _arq(cid).unlink()
        if _atual_id == cid:
            _atual_id = _nova()["id"]  # apagou a que estava aberta: abre uma em branco
        return True


def limpar_atual() -> None:
    with _lock:
        d = atual()
        d["mensagens"], d["titulo"], d["pendente"], d["resumo"], d["resumo_n"] = [], "", False, "", 0
        _gravar(d)


def _previa(msgs: list) -> str:
    for m in reversed(msgs):
        if m.get("content"):
            t = re.sub(r"[*`#]+", "", m["content"])
            return re.sub(r"\s+", " ", t).strip()[:90]
    return ""


def listar() -> list:
    with _lock:
        cur = atual()["id"]
        itens = []
        for cid in _ids():
            d = _ler(cid)
            if not d or (not d["mensagens"] and cid != cur):
                continue
            itens.append({"id": cid, "titulo": d["titulo"] or "Nova conversa", "modo": d["modo"],
                          "atualizada": d.get("atualizada", ""), "pendente": d["pendente"],
                          "n": len(d["mensagens"]), "previa": _previa(d["mensagens"]), "atual": cid == cur})
        itens.sort(key=lambda x: x["atualizada"], reverse=True)
        return itens[:MAX_CONVERSAS]


# ---------- gestão de tokens: compressão automática do histórico ----------
# O histórico completo continua salvo (você pode ler tudo); o modelo recebe só o RESUMO do começo + as mensagens recentes.
def estimar_tokens(texto: str) -> int:
    """Estimativa barata (português: cerca de 3 caracteres por token; erra para mais, de propósito)."""
    return len(texto or "") // 3 + 1


def _tokens_msgs(msgs: list) -> int:
    return sum(estimar_tokens(m.get("content", "")) + 4 for m in msgs)


def precisa_comprimir() -> bool:
    with _lock:
        d = atual()
        pend = d["mensagens"][d["resumo_n"]:]
        return len(pend) > config.MANTER_RECENTES + 1 and _tokens_msgs(pend) > config.CONTEXTO_LIMITE_TOKENS


def _resumo_extrativo(anterior: str, trecho: list) -> str:
    """Resumo sem modelo (reserva): primeiras palavras de cada mensagem. Sempre funciona."""
    linhas = [anterior.strip()] if anterior.strip() else []
    for m in trecho:
        quem = "Você" if m.get("role") == "user" else "Alfred"
        t = re.sub(r"\s+", " ", re.sub(r"[*`#]+", "", m.get("content", ""))).strip()
        if t:
            linhas.append(f"- {quem}: {t[:150 if m.get('role') == 'user' else 200]}")
    texto = "\n".join(linhas)
    if len(texto) > config.MAX_RESUMO_CHARS:  # mantém o que veio por último
        texto = "..." + texto[-(config.MAX_RESUMO_CHARS - 3):]
    return texto


def comprimir(resumidor=None) -> bool:
    """Condensa as mensagens antigas num resumo. resumidor(resumo_anterior, trecho) -> texto (usa o modelo leve);
    se faltar ou falhar, usa o resumo extrativo. Retorna True se comprimiu."""
    with _lock:
        if not precisa_comprimir():
            return False
        d = atual()
        corte = len(d["mensagens"]) - config.MANTER_RECENTES
        trecho = d["mensagens"][d["resumo_n"]:corte]
        novo = ""
        if resumidor:
            try:
                novo = (resumidor(d["resumo"], trecho) or "").strip()
            except Exception:
                novo = ""
        if len(novo) < 20:
            novo = _resumo_extrativo(d["resumo"], trecho)
        d["resumo"] = novo[: config.MAX_RESUMO_CHARS]
        d["resumo_n"] = corte
        _gravar(d)
        return True


def contexto(historico: list) -> tuple:
    """(resumo, mensagens) que vão ao modelo: o resumo do começo e as recentes, cortadas para caber no orçamento."""
    with _lock:
        d = atual()
    n = min(d["resumo_n"], len(historico))
    resumo = d["resumo"] if n else ""
    pend = list(historico[n:])
    orcamento = config.CONTEXTO_ORCAMENTO_TOKENS - estimar_tokens(resumo)
    while len(pend) > 1 and _tokens_msgs(pend) > orcamento:  # teto duro: descarta as mais antigas
        pend.pop(0)
    return resumo, pend
