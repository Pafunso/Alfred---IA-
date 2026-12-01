"""Provedores de IA do Alfred: Ollama (local, padrão), Claude (Anthropic), GPT (OpenAI) e Gemini (Google).

Só biblioteca padrão (urllib + json). O brain.py monta mensagens, system (com os módulos [x]) e ferramentas no formato do
Ollama; aqui cada adaptador traduz isso para a API do provedor e devolve texto + chamadas de ferramenta normalizadas:
    conversar(...) é um gerador que emite ("texto", pedaço) e retorna (texto, [{"id", "function": {"name", "arguments": dict}}]).
As chaves vêm só de variáveis de ambiente (ANTHROPIC_API_KEY, OPENAI_API_KEY, GEMINI_API_KEY): nunca são gravadas, devolvidas
pela API, colocadas em URL ou mostradas em mensagens de erro (sem_chaves() troca qualquer ocorrência por um marcador).
"""
import json
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import config

NOMES = ("ollama", "claude", "openai", "gemini")
VARIAVEIS = {"claude": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY"}
ROTULOS = {"ollama": "Ollama (local)", "claude": "Claude (Anthropic)", "openai": "GPT (OpenAI)", "gemini": "Gemini (Google)"}
EMPRESAS = {"claude": "a Anthropic", "openai": "a OpenAI", "gemini": "o Google"}
_RE_MODELO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
_lock = threading.RLock()


class ProvedorErro(RuntimeError):
    """Falha de um provedor. kind: auth, sem_modelo, limite, pedido, memoria, servidor, rede, resposta, outro."""

    def __init__(self, kind: str, mensagem: str, status=None):
        super().__init__(mensagem)
        self.kind, self.status = kind, status


# ---------- chaves ----------
def _chave(nome: str) -> str:
    var = VARIAVEIS.get(nome)
    return (os.environ.get(var, "") if var else "").strip()


def _segredos() -> list:
    vals = [os.environ.get(v, "").strip() for v in list(VARIAVEIS.values()) + ["ALFRED_GITHUB_TOKEN"]]
    return [v for v in vals if len(v) >= 8]


def sem_chaves(texto) -> str:
    """Troca qualquer chave de API presente no texto por um marcador (erros, resultados de ferramentas, respostas)."""
    texto = texto if isinstance(texto, str) else str(texto)
    for s in _segredos():
        if s in texto:
            texto = texto.replace(s, "[chave removida]")
    return texto


# ---------- escolha do provedor (provedor.json: só nome e modelo) ----------
def _ler() -> dict:
    try:
        d = json.loads(Path(config.PROVEDOR_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(d, dict):
        return {}
    nome = d.get("provedor")
    modelo = d.get("modelo")
    return {"provedor": nome if nome in NOMES else config.PROVEDOR_PADRAO,
            "modelo": modelo if isinstance(modelo, str) and _RE_MODELO.match(modelo) else None}


def ativo() -> dict:
    """Provedor em uso agora. Se o escolhido é de nuvem e a chave sumiu, volta para o Ollama (reserva=True) sem apagar a escolha."""
    e = _ler()
    sel = e.get("provedor", config.PROVEDOR_PADRAO)
    if sel in VARIAVEIS and not _chave(sel):
        return {"nome": "ollama", "modelo": None, "selecionado": sel, "reserva": True}
    return {"nome": sel, "modelo": e.get("modelo") if sel in VARIAVEIS else None, "selecionado": sel, "reserva": False}


def modelo_para(papel: str = "leve", nome=None):
    """Modelo de nuvem para o papel ('pesado' ou outro = leve). None para o Ollama (o brain escolhe pela cadeia dele)."""
    a = ativo()
    nome = nome or a["nome"]
    if nome not in VARIAVEIS:
        return None
    if a["nome"] == nome and a["modelo"]:
        return a["modelo"]
    return config.MODELOS_NUVEM[nome]["pesado" if papel == "pesado" else "leve"]


def descricao_ativa() -> dict:
    a = ativo()
    if a["nome"] == "ollama":
        modelo = config.MODELO_LEVE + (f" + {config.MODELO_PESADO}" if config.MODELO_PESADO else "")
    else:
        modelo = a["modelo"] or "/".join(dict.fromkeys(config.MODELOS_NUVEM[a["nome"]].values()))
    return {"nome": a["nome"], "rotulo": ROTULOS[a["nome"]], "modelo": modelo, "reserva": a["reserva"],
            "selecionado": a["selecionado"]}


def listar_provedores() -> list:
    """Todos os provedores, qual está ativo e quais têm chave. Nunca inclui o valor de uma chave."""
    a = ativo()
    out = []
    for n in NOMES:
        nuvem = n in VARIAVEIS
        out.append({"nome": n, "rotulo": ROTULOS[n], "local": not nuvem,
                    "variavel": VARIAVEIS.get(n, ""), "tem_chave": (bool(_chave(n)) if nuvem else True),
                    "ativo": a["nome"] == n, "selecionado": a["selecionado"] == n,
                    "modelos": ({"leve": config.MODELO_LEVE, "pesado": config.MODELO_PESADO} if not nuvem else dict(config.MODELOS_NUVEM[n])),
                    "modelo": (a["modelo"] if a["nome"] == n and a["modelo"] else None)})
    return out


def aviso_envio(nome: str) -> str:
    if nome in EMPRESAS:
        return (f"Com {ROTULOS[nome]} ativo, suas mensagens, trechos da biblioteca, módulos [x] e resultados de ferramentas "
                f"são enviados para {EMPRESAS[nome]}. Use /provedor ollama para voltar ao modo local.")
    return "Modo local: nada sai do seu computador."


def definir_provedor(nome: str, modelo=None) -> dict:
    """Troca o provedor (e opcionalmente o modelo). Levanta ValueError com mensagem clara. Não grava chaves."""
    n = (nome or "").strip().lower()
    alias = {"anthropic": "claude", "gpt": "openai", "google": "gemini", "local": "ollama"}
    n = alias.get(n, n)
    if n not in NOMES:
        raise ValueError(f"Provedor desconhecido: '{nome}'. Opções: {', '.join(NOMES)}.")
    modelo = (modelo or "").strip() or None
    if n == "ollama":
        if modelo:
            raise ValueError("No Ollama os modelos ficam em config.py (MODELO_LEVE e MODELO_PESADO).")
    else:
        if not _chave(n):
            raise ValueError(f"Falta a chave: defina a variável de ambiente {VARIAVEIS[n]} e reinicie o Alfred.")
        if modelo and not _RE_MODELO.match(modelo):
            raise ValueError("Nome de modelo inválido (use letras, números, ponto, hífen e sublinhado).")
    with _lock:
        arq = Path(config.PROVEDOR_FILE)
        tmp = arq.with_suffix(".tmp")
        tmp.write_text(json.dumps({"provedor": n, "modelo": modelo}, ensure_ascii=False), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, arq)
    return {"ativo": descricao_ativa(), "aviso": aviso_envio(n)}


def estado() -> dict:
    """Resposta da API: lista + ativo + aviso. Sem chaves."""
    d = descricao_ativa()
    return {"provedores": listar_provedores(), "ativo": d, "aviso": aviso_envio(d["nome"])}


# ---------- HTTP ----------
class _SemRedirecionar(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # a chave nunca segue um redirecionamento para outro endereço
        return None


def _url_segura(url: str) -> str:
    u = urllib.parse.urlsplit(url)
    if u.scheme == "https" or (u.scheme == "http" and (u.hostname or "") in ("localhost", "127.0.0.1", "::1")):
        return url
    raise ProvedorErro("outro", "Endereço do provedor inseguro: só https (http apenas em localhost).")


def _abrir(req, timeout, nuvem=False):
    """Ponto único de rede (os testes trocam esta função)."""
    if nuvem:
        return urllib.request.build_opener(_SemRedirecionar).open(req, timeout=timeout)
    return urllib.request.urlopen(req, timeout=timeout)


def _erro_http(nome: str, e: urllib.error.HTTPError) -> ProvedorErro:
    try:
        corpo = e.read()[:2000]
    except OSError:
        corpo = b""
    msg = ""
    try:
        d = json.loads(corpo.decode("utf-8", "replace"))
        er = d.get("error") if isinstance(d, dict) else None
        msg = (er.get("message") if isinstance(er, dict) else er) or ""
        if not msg and isinstance(d, dict):
            msg = d.get("message") or ""
    except ValueError:
        msg = corpo.decode("utf-8", "replace")
    msg = sem_chaves(str(msg))[:300]
    c = e.code
    if c in (401, 403):
        kind, txt = "auth", f"{ROTULOS[nome]} recusou a chave (HTTP {c}). Confira a variável {VARIAVEIS.get(nome, '')}."
    elif c == 404:
        kind, txt = "sem_modelo", f"{ROTULOS[nome]}: modelo não encontrado. {msg}".strip()
    elif c == 429:
        kind, txt = "limite", f"{ROTULOS[nome]}: limite de uso ou de velocidade atingido (HTTP 429). {msg}".strip()
    elif c == 500 and b"memory" in corpo.lower():
        kind, txt = "memoria", "não coube na memória"
    elif c >= 500:
        kind, txt = "servidor", f"{ROTULOS[nome]} indisponível (HTTP {c}). {msg}".strip()
    else:
        kind, txt = "pedido", f"{ROTULOS[nome]}: pedido recusado (HTTP {c}). {msg}".strip()
    return ProvedorErro(kind, txt, c)


def _post(nome, url, corpo: dict, headers: dict, timeout):
    nuvem = nome in VARIAVEIS
    if nuvem:
        _url_segura(url)
    req = urllib.request.Request(url, data=json.dumps(corpo).encode("utf-8"), headers=headers, method="POST")
    try:
        return _abrir(req, timeout, nuvem)
    except urllib.error.HTTPError as e:
        raise _erro_http(nome, e)
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        if nuvem:
            raise ProvedorErro("rede", f"Não consegui falar com {ROTULOS[nome]}: {sem_chaves(getattr(e, 'reason', e))}")
        raise


def _linhas(resp, cancel):
    """Linhas de texto do stream; para quando o evento de cancelamento é acionado."""
    for bruta in resp:
        if cancel is not None and cancel.is_set():
            return
        linha = bruta.decode("utf-8", "replace").strip() if isinstance(bruta, bytes) else str(bruta).strip()
        if linha:
            yield linha


def _sse(resp, cancel):
    """Eventos 'data:' de um stream SSE (já em dict). [DONE] encerra."""
    for linha in _linhas(resp, cancel):
        if not linha.startswith("data:"):
            continue
        dado = linha[5:].strip()
        if dado == "[DONE]":
            return
        try:
            yield json.loads(dado)
        except ValueError:
            continue


# ---------- normalização de mensagens ----------
def _args(a) -> dict:
    if isinstance(a, str):
        try:
            a = json.loads(a)
        except ValueError:
            a = {}
    return a if isinstance(a, dict) else {}


def _id(c: dict) -> str:
    return str(c.get("id") or f"call_{uuid.uuid4().hex[:16]}")


def normalizar_chamadas(brutas) -> list:
    out = []
    for c in brutas or []:
        f = c.get("function", {}) if isinstance(c, dict) else {}
        if f.get("name"):
            item = {"id": _id(c), "function": {"name": f["name"], "arguments": _args(f.get("arguments"))}}
            if c.get("thought_signature"):
                item["thought_signature"] = c["thought_signature"]
            out.append(item)
    return out


def _separar(mensagens: list, system) -> tuple:
    """(texto do system, mensagens sem system). System = parâmetro + mensagens role=system."""
    partes = [system] if system else []
    resto = []
    for m in mensagens:
        if m.get("role") == "system":
            if m.get("content"):
                partes.append(m["content"])
        else:
            resto.append(m)
    return "\n\n".join(partes), resto


class _Pares:
    """Casa resultados de ferramenta com as chamadas pedidas (por id; se faltar, por nome na ordem)."""

    def __init__(self):
        self.pend = []

    def resolver(self, m: dict) -> tuple:
        cid, nome = m.get("tool_call_id"), m.get("tool_name") or ""
        for i, (pid, pn) in enumerate(self.pend):
            if (cid and pid == cid) or (not cid and (pn == nome or not nome)):
                self.pend.pop(i)
                return pid, pn or nome
        return cid or f"call_{uuid.uuid4().hex[:16]}", nome


# ---------- Ollama ----------
def _msgs_ollama(msgs: list) -> list:
    out = []
    for m in msgs:
        d = {"role": m["role"], "content": m.get("content") or ""}
        if m.get("tool_calls"):
            d["tool_calls"] = [{"function": {"name": c["function"]["name"], "arguments": _args(c["function"].get("arguments"))}}
                               for c in m["tool_calls"] if c.get("function", {}).get("name")]
        if m["role"] == "tool" and m.get("tool_name"):
            d["tool_name"] = m["tool_name"]
        out.append(d)
    return out


def _conversar_ollama(modelo, mensagens, system, tools, formato, cancel, opcoes):
    sys_txt, msgs = _separar(mensagens, system)
    todas = ([{"role": "system", "content": sys_txt}] if sys_txt else []) + _msgs_ollama(msgs)
    corpo = {"model": modelo, "messages": todas, "stream": True,
             "options": {"num_ctx": opcoes.get("num_ctx", config.NUM_CTX)}, "keep_alive": opcoes.get("keep_alive", config.KEEP_ALIVE_LEVE)}
    if formato:
        corpo["format"] = formato
    if tools:
        corpo["tools"] = tools
    r = _post("ollama", config.OLLAMA_URL, corpo, {"Content-Type": "application/json"}, opcoes.get("timeout", 300))
    yield ("aberto", None)
    texto, chamadas = "", []
    with r:
        for linha in _linhas(r, cancel):
            pedaco = json.loads(linha)
            msg = pedaco.get("message", {})
            c = msg.get("content", "")
            if c:
                texto += c
                yield ("texto", c)
            chamadas += msg.get("tool_calls") or []
            if pedaco.get("done"):
                break
    return texto, normalizar_chamadas(chamadas)


# ---------- Claude (Anthropic) ----------
def _msgs_claude(msgs: list) -> list:
    out, pares = [], _Pares()

    def add(papel, blocos):
        if out and out[-1]["role"] == papel:
            out[-1]["content"].extend(blocos)
        else:
            out.append({"role": papel, "content": list(blocos)})

    for m in msgs:
        r, c = m["role"], m.get("content") or ""
        if r == "user" and c:
            add("user", [{"type": "text", "text": c}])
        elif r == "assistant":
            chamadas = normalizar_chamadas(m.get("tool_calls"))
            pares.pend = [(x["id"], x["function"]["name"]) for x in chamadas]
            blocos = ([{"type": "text", "text": c}] if c else []) + [
                {"type": "tool_use", "id": x["id"], "name": x["function"]["name"], "input": x["function"]["arguments"]} for x in chamadas]
            if blocos:
                add("assistant", blocos)
        elif r == "tool":
            cid, _ = pares.resolver(m)
            add("user", [{"type": "tool_result", "tool_use_id": cid, "content": c or "(vazio)"}])
    if out and out[0]["role"] != "user":
        out.insert(0, {"role": "user", "content": [{"type": "text", "text": "(início da conversa)"}]})
    return out


def _conversar_claude(modelo, mensagens, system, tools, formato, cancel, opcoes):
    sys_txt, msgs = _separar(mensagens, system)
    if formato:
        sys_txt += "\n\nResponda somente com JSON válido, sem texto antes ou depois."
    corpo = {"model": modelo, "max_tokens": config.MAX_TOKENS_NUVEM, "stream": True, "messages": _msgs_claude(msgs)}
    if sys_txt:
        corpo["system"] = sys_txt
    if tools:
        corpo["tools"] = [{"name": t["function"]["name"], "description": t["function"].get("description", ""),
                           "input_schema": t["function"].get("parameters") or {"type": "object", "properties": {}}} for t in tools]
    h = {"content-type": "application/json", "x-api-key": _chave("claude"), "anthropic-version": "2023-06-01",
         "accept": "text/event-stream"}
    r = _post("claude", config.PROVEDORES_URLS["claude"], corpo, h, config.TEMPO_NUVEM)
    yield ("aberto", None)
    texto, blocos = "", {}
    with r:
        for ev in _sse(r, cancel):
            t = ev.get("type")
            if t == "error":
                raise ProvedorErro("outro", f"{ROTULOS['claude']}: " + sem_chaves((ev.get("error") or {}).get("message", "erro no stream")))
            if t == "content_block_start":
                b = ev.get("content_block") or {}
                if b.get("type") == "tool_use":
                    blocos[ev.get("index")] = {"id": b.get("id"), "name": b.get("name"), "json": ""}
            elif t == "content_block_delta":
                d = ev.get("delta") or {}
                if d.get("type") == "text_delta" and d.get("text"):
                    texto += d["text"]
                    yield ("texto", d["text"])
                elif d.get("type") == "input_json_delta" and ev.get("index") in blocos:
                    blocos[ev["index"]]["json"] += d.get("partial_json", "")
            elif t == "message_stop":
                break
    chamadas = [{"id": b["id"], "function": {"name": b["name"], "arguments": b["json"] or {}}} for _, b in sorted(blocos.items())]
    return texto, normalizar_chamadas(chamadas)


# ---------- OpenAI ----------
def _msgs_openai(sys_txt: str, msgs: list) -> list:
    out = [{"role": "system", "content": sys_txt}] if sys_txt else []
    pares = _Pares()
    for m in msgs:
        r, c = m["role"], m.get("content") or ""
        if r == "user":
            out.append({"role": "user", "content": c})
        elif r == "assistant":
            chamadas = normalizar_chamadas(m.get("tool_calls"))
            pares.pend = [(x["id"], x["function"]["name"]) for x in chamadas]
            d = {"role": "assistant", "content": c or None}
            if chamadas:
                d["tool_calls"] = [{"id": x["id"], "type": "function",
                                    "function": {"name": x["function"]["name"], "arguments": json.dumps(x["function"]["arguments"], ensure_ascii=False)}}
                                   for x in chamadas]
            if c or chamadas:
                out.append(d)
        elif r == "tool":
            cid, _ = pares.resolver(m)
            out.append({"role": "tool", "tool_call_id": cid, "content": c or "(vazio)"})
    return out


def _conversar_openai(modelo, mensagens, system, tools, formato, cancel, opcoes):
    sys_txt, msgs = _separar(mensagens, system)
    corpo = {"model": modelo, "stream": True, "messages": _msgs_openai(sys_txt, msgs)}
    if tools:
        corpo["tools"] = tools
    if formato:
        corpo["response_format"] = {"type": "json_object"}
        if not any("json" in (m.get("content") or "").lower() for m in corpo["messages"]):
            corpo["messages"].insert(0, {"role": "system", "content": "Responda somente com JSON válido."})
    h = {"Content-Type": "application/json", "Authorization": "Bearer " + _chave("openai"), "Accept": "text/event-stream"}
    r = _post("openai", config.PROVEDORES_URLS["openai"], corpo, h, config.TEMPO_NUVEM)
    yield ("aberto", None)
    texto, acum = "", {}
    with r:
        for ev in _sse(r, cancel):
            if ev.get("error"):
                raise ProvedorErro("outro", f"{ROTULOS['openai']}: " + sem_chaves((ev["error"] or {}).get("message", "erro no stream")))
            for ch in ev.get("choices") or []:
                d = ch.get("delta") or {}
                if d.get("content"):
                    texto += d["content"]
                    yield ("texto", d["content"])
                for tc in d.get("tool_calls") or []:
                    a = acum.setdefault(tc.get("index", 0), {"id": None, "name": "", "args": ""})
                    a["id"] = tc.get("id") or a["id"]
                    f = tc.get("function") or {}
                    a["name"] += f.get("name") or ""
                    a["args"] += f.get("arguments") or ""
    chamadas = [{"id": a["id"], "function": {"name": a["name"], "arguments": a["args"] or {}}} for _, a in sorted(acum.items())]
    return texto, normalizar_chamadas(chamadas)


# ---------- Gemini ----------
_CAMPOS_GEMINI = ("type", "description", "properties", "required", "items", "enum", "format")


def _schema_gemini(s):
    """Gemini aceita só um subconjunto do JSON Schema: remove o resto (additionalProperties, default, etc.)."""
    if isinstance(s, dict):
        out = {}
        for k, v in s.items():
            if k not in _CAMPOS_GEMINI:
                continue
            if k == "properties" and isinstance(v, dict):
                out[k] = {n: _schema_gemini(p) for n, p in v.items()}
            else:
                out[k] = _schema_gemini(v) if k == "items" else v
        return out
    return s


def _msgs_gemini(msgs: list) -> list:
    out, pares = [], _Pares()

    def add(papel, partes):
        if out and out[-1]["role"] == papel:
            out[-1]["parts"].extend(partes)
        else:
            out.append({"role": papel, "parts": list(partes)})

    for m in msgs:
        r, c = m["role"], m.get("content") or ""
        if r == "user" and c:
            add("user", [{"text": c}])
        elif r == "assistant":
            chamadas = normalizar_chamadas(m.get("tool_calls"))
            pares.pend = [(x["id"], x["function"]["name"]) for x in chamadas]
            partes = [{"text": c}] if c else []
            for x in chamadas:
                p = {"functionCall": {"name": x["function"]["name"], "args": x["function"]["arguments"]}}
                if x.get("thought_signature"):
                    p["thoughtSignature"] = x["thought_signature"]
                partes.append(p)
            if partes:
                add("model", partes)
        elif r == "tool":
            _, nome = pares.resolver(m)
            add("user", [{"functionResponse": {"name": nome or "ferramenta", "response": {"content": c or "(vazio)"}}}])
    if out and out[0]["role"] != "user":
        out.insert(0, {"role": "user", "parts": [{"text": "(início da conversa)"}]})
    return out


def _conversar_gemini(modelo, mensagens, system, tools, formato, cancel, opcoes):
    if not _RE_MODELO.match(modelo or ""):
        raise ProvedorErro("pedido", "Nome de modelo inválido para o Gemini.")
    sys_txt, msgs = _separar(mensagens, system)
    corpo = {"contents": _msgs_gemini(msgs), "generationConfig": {"maxOutputTokens": config.MAX_TOKENS_NUVEM}}
    if sys_txt:
        corpo["systemInstruction"] = {"parts": [{"text": sys_txt}]}
    if tools:
        corpo["tools"] = [{"functionDeclarations": [
            {"name": t["function"]["name"], "description": t["function"].get("description", ""),
             "parameters": _schema_gemini(t["function"].get("parameters") or {"type": "object", "properties": {}})} for t in tools]}]
    if formato:
        corpo["generationConfig"]["responseMimeType"] = "application/json"
    url = config.PROVEDORES_URLS["gemini"].format(modelo=urllib.parse.quote(modelo, safe=""))
    h = {"Content-Type": "application/json", "x-goog-api-key": _chave("gemini")}  # chave no cabeçalho, nunca na URL
    r = _post("gemini", url, corpo, h, config.TEMPO_NUVEM)
    yield ("aberto", None)
    texto, chamadas = "", []
    with r:
        for ev in _sse(r, cancel):
            if ev.get("error"):
                raise ProvedorErro("outro", f"{ROTULOS['gemini']}: " + sem_chaves((ev["error"] or {}).get("message", "erro no stream")))
            for cand in ev.get("candidates") or []:
                for p in (cand.get("content") or {}).get("parts") or []:
                    if p.get("thought"):
                        continue
                    if p.get("text"):
                        texto += p["text"]
                        yield ("texto", p["text"])
                    fc = p.get("functionCall")
                    if fc and fc.get("name"):
                        item = {"function": {"name": fc["name"], "arguments": fc.get("args") or {}}}
                        if p.get("thoughtSignature"):
                            item["thought_signature"] = p["thoughtSignature"]
                        chamadas.append(item)
    return texto, normalizar_chamadas(chamadas)


_ADAPTADORES = {"ollama": _conversar_ollama, "claude": _conversar_claude, "openai": _conversar_openai, "gemini": _conversar_gemini}


def conversar(provedor: str, modelo: str, mensagens: list, system=None, tools=None, formato=None, cancel_event=None, opcoes=None):
    """Interface única. Gerador: emite ("aberto", None) quando a conexão abre e ("texto", pedaço) durante o stream;
    retorna (texto, tool_calls). cancel_event (threading.Event) interrompe o stream no próximo pedaço.
    mensagens no formato do Ollama (role/content/tool_calls/tool_name, com tool_call_id opcional); system é somado às
    mensagens role=system. Erros: ProvedorErro (ou, só no Ollama, URLError/OSError de conexão)."""
    if provedor not in _ADAPTADORES:
        raise ProvedorErro("outro", f"Provedor desconhecido: {provedor}")
    if provedor in VARIAVEIS and not _chave(provedor):
        raise ProvedorErro("auth", f"Falta a chave: defina {VARIAVEIS[provedor]}.")
    return (yield from _ADAPTADORES[provedor](modelo, mensagens, system, tools or None, formato, cancel_event, opcoes or {}))


# ---------- texto dos comandos /provedor ----------
def descrever() -> str:
    linhas = []
    for x in listar_provedores():
        modelos = x["modelo"] or "/".join(dict.fromkeys(str(v) for v in x["modelos"].values() if v))
        chave = "local" if x["local"] else ("chave ok" if x["tem_chave"] else f"sem chave ({x['variavel']})")
        linhas.append(f"[{'x' if x['ativo'] else ' '}] {x['nome']} - {x['rotulo']} - {modelos} - {chave}")
    d = descricao_ativa()
    if d["reserva"]:
        linhas.append(f"Atenção: {ROTULOS[d['selecionado']]} está escolhido mas sem chave; usando o Ollama local.")
    linhas.append("Use /provedor <nome> [modelo] para trocar. " + aviso_envio(d["nome"]))
    return "\n".join(linhas)


def comando(resto: str) -> str:
    """'/provedor' lista; '/provedor claude [modelo]' troca."""
    partes = resto.split()
    if not partes:
        return descrever()
    if len(partes) > 2:
        return "Uso: /provedor <ollama|claude|openai|gemini> [modelo]"
    try:
        r = definir_provedor(partes[0], partes[1] if len(partes) > 1 else None)
    except ValueError as e:
        return str(e)
    a = r["ativo"]
    return f"Provedor ativo: {a['rotulo']} ({a['modelo']}). {r['aviso']}"
