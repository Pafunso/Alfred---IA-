"""Agentes especialistas do Alfred.

Cada agente é um arquivo .md dentro de agentes/<departamento>/. O cabeçalho (entre ---) define o agente
e o texto abaixo dele é o que o agente "é" (seu prompt). Departamentos podem ter um _departamento.md.
Fluxos (receitas com vários agentes em sequência) ficam em agentes/_fluxos/*.md.

Cabeçalho do agente:
    nome: Desenvolvedor Frontend
    descricao: uma linha dizendo o que ele faz
    palavras: react, css, html, interface        (usadas para o Alfred escolher o agente certo)
    ferramentas: ler_arquivo, escrever_arquivo   (só estas ferramentas ficam disponíveis para ele)
Também são aceitos os nomes do estilo Claude Code: name, description, tools.
"""
import json
import re
import threading
import unicodedata
from pathlib import Path

import config

_lock = threading.RLock()
_cache = {"sig": None, "dados": None}
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")
ORQUESTRADOR = "alfred"


def sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")


def _palavras(s: str) -> list:
    return re.findall(r"[a-z0-9+#.]{2,}", sem_acento(s))


def _radical(p: str) -> str:
    return p[:5] if len(p) > 5 else p


# ---------- leitura dos arquivos ----------
def _separar(texto: str):
    """Divide 'cabeçalho + corpo'. Retorna (dict, corpo)."""
    texto = texto.replace("\r\n", "\n").lstrip("\ufeff")
    meta, corpo = {}, texto
    if texto.startswith("---\n"):
        fim = texto.find("\n---", 4)
        if fim != -1:
            for linha in texto[4:fim].split("\n"):
                if ":" in linha and not linha.startswith((" ", "#")):
                    k, _, v = linha.partition(":")
                    meta[k.strip().lower()] = v.strip().strip("\"'")
            corpo = texto[fim + 4:].lstrip("\ufeff")
    return meta, corpo.strip()


def _lista(v: str) -> list:
    v = (v or "").strip().strip("[]")
    return [x.strip().strip("\"'") for x in v.split(",") if x.strip()]


def _assinatura() -> tuple:
    d = Path(config.AGENTES_DIR)
    if not d.exists():
        return ()
    return tuple(sorted((str(p), p.stat().st_mtime_ns) for p in d.rglob("*.md")))


def _carregar() -> dict:
    import tools
    tools.sincronizar_conexoes()
    validas = set(tools.FERRAMENTAS)
    base = Path(config.AGENTES_DIR)
    agentes, deptos, fluxos, problemas = {}, {}, {}, []
    if base.exists():
        for pasta in sorted(p for p in base.iterdir() if p.is_dir()):
            if pasta.name == "_fluxos":
                for arq in sorted(pasta.glob("*.md")):
                    meta, corpo = _separar(arq.read_text(encoding="utf-8", errors="ignore"))
                    passos = []
                    for linha in corpo.split("\n"):
                        m = re.match(r"^\s*(?:\d+[.)]|[-*])\s*([a-z0-9-]+)\s*:\s*(.+)$", linha)
                        if m:
                            passos.append({"agente": m.group(1), "tarefa": m.group(2).strip()})
                    fluxos[arq.stem] = {"id": arq.stem, "nome": meta.get("nome") or arq.stem,
                                        "descricao": meta.get("descricao", ""), "passos": passos,
                                        "palavras": _lista(meta.get("palavras", ""))}
                continue
            if pasta.name.startswith((".", "_")):
                continue
            did = pasta.name
            deptos[did] = {"id": did, "nome": did.replace("-", " ").title(), "descricao": ""}
            for arq in sorted(pasta.glob("*.md")):
                meta, corpo = _separar(arq.read_text(encoding="utf-8", errors="ignore"))
                if arq.name == "_departamento.md":
                    deptos[did]["nome"] = meta.get("nome") or deptos[did]["nome"]
                    deptos[did]["descricao"] = meta.get("descricao", "")
                    continue
                if arq.name.startswith("_") or not SLUG.match(arq.stem):
                    problemas.append(f"{did}/{arq.name}: nome de arquivo inválido (use letras minúsculas e hífen)")
                    continue
                if arq.stem in agentes:
                    problemas.append(f"{did}/{arq.name}: já existe um agente com o id '{arq.stem}'")
                    continue
                ferr = _lista(meta.get("ferramentas") or meta.get("tools") or "")
                desc = meta.get("descricao") or meta.get("description") or ""
                if not corpo or not desc:
                    problemas.append(f"{did}/{arq.name}: faltam descrição ou instruções")
                    continue
                desconhecidas = [f for f in ferr if f not in validas]
                if desconhecidas:
                    problemas.append(f"{did}/{arq.name}: ferramentas desconhecidas ignoradas ({', '.join(desconhecidas)})")
                agentes[arq.stem] = {
                    "id": arq.stem, "departamento": did,
                    "nome": meta.get("nome") or meta.get("name") or arq.stem.replace("-", " ").title(),
                    "descricao": desc, "palavras": _lista(meta.get("palavras", "")),
                    "ferramentas": [f for f in ferr if f in validas], "prompt": corpo,
                    "modelo": re.sub(r"[^\w.:/-]", "", str(meta.get("modelo") or ""))[:60],
                }
    for f in fluxos.values():
        for p in f["passos"]:
            if p["agente"] not in agentes:
                problemas.append(f"fluxo {f['id']}: agente '{p['agente']}' não existe")
        f["passos"] = [p for p in f["passos"] if p["agente"] in agentes]
    return {"agentes": agentes, "deptos": deptos, "fluxos": fluxos, "problemas": problemas}


def dados() -> dict:
    with _lock:
        sig = _assinatura()
        if _cache["dados"] is None or sig != _cache["sig"]:
            _cache["dados"], _cache["sig"] = _carregar(), sig
        return _cache["dados"]


def recarregar() -> None:
    with _lock:
        _cache["dados"] = None


# ---------- estado (ligar/desligar, modo automático) ----------
def _estado() -> dict:
    try:
        e = json.loads(Path(config.AGENTES_ESTADO_FILE).read_text(encoding="utf-8"))
        return e if isinstance(e, dict) else {}
    except (OSError, ValueError):
        return {}


def _gravar_estado(e: dict) -> None:
    Path(config.AGENTES_ESTADO_FILE).write_text(json.dumps(e, ensure_ascii=False, indent=1), encoding="utf-8")


def auto_ligado() -> bool:
    return bool(_estado().get("auto", config.AGENTES_AUTO))


def definir_auto(ligado: bool) -> None:
    with _lock:
        e = _estado()
        e["auto"] = bool(ligado)
        _gravar_estado(e)


def ativo(aid: str) -> bool:
    return aid not in _estado().get("desativados", [])


def definir_ativo(aid: str, ligado: bool) -> bool:
    if aid not in dados()["agentes"]:
        return False
    with _lock:
        e = _estado()
        des = set(e.get("desativados", []))
        (des.discard if ligado else des.add)(aid)
        e["desativados"] = sorted(des)
        _gravar_estado(e)
    return True


# ---------- consulta ----------
def obter(aid: str):
    return dados()["agentes"].get((aid or "").lower().lstrip("@"))


def publico() -> dict:
    """Versão para a interface (sem os prompts completos)."""
    d = dados()
    des = set(_estado().get("desativados", []))
    deptos = []
    for did, dp in d["deptos"].items():
        ags = [{"id": a["id"], "nome": a["nome"], "descricao": a["descricao"], "ferramentas": a["ferramentas"], "modelo": a.get("modelo", ""),
                "ativo": a["id"] not in des} for a in d["agentes"].values() if a["departamento"] == did]
        deptos.append({**dp, "agentes": ags})
    return {"departamentos": deptos, "auto": auto_ligado(), "problemas": d["problemas"],
            "fluxos": [{"id": f["id"], "nome": f["nome"], "descricao": f["descricao"],
                        "passos": [{"agente": p["agente"], "nome": d["agentes"][p["agente"]]["nome"]} for p in f["passos"]]}
                       for f in d["fluxos"].values()]}


def pontuar(texto: str, agente: dict) -> float:
    """Quanto o texto combina com o agente: palavras-chave valem mais que o resto da descrição."""
    t = sem_acento(texto)
    palavras_t = {_radical(p) for p in _palavras(texto)}
    pts = 0.0
    for k in agente["palavras"]:
        ks = sem_acento(k)
        if " " in ks:
            pts += 3.0 if ks in t else 0.0
        elif _radical(ks) in palavras_t:
            pts += 2.0
    extra = {_radical(p) for p in _palavras(agente["nome"] + " " + agente["descricao"]) if len(p) > 3}
    pts += 0.5 * len(extra & palavras_t)
    return pts


def rotear(texto: str, n: int = 3, deptos=None) -> list:
    """Melhores agentes ativos para o texto: lista de (agente, pontuação), do melhor para o pior.
    deptos: se informado, só considera agentes desses departamentos (usado pelos modos)."""
    des = set(_estado().get("desativados", []))
    pont = [(a, pontuar(texto, a)) for a in dados()["agentes"].values()
            if a["id"] not in des and (not deptos or a["departamento"] in deptos)]
    pont = [(a, p) for a, p in pont if p > 0]
    pont.sort(key=lambda x: -x[1])
    return pont[:n]


def escolher_automatico(texto: str, deptos=None):
    """Agente que o Alfred chamaria sozinho, ou None se nenhum combinar o bastante.
    Dentro de um modo (deptos), o limiar é menor: você já disse o que quer fazer."""
    if not auto_ligado() or len(texto.strip()) < 12:
        return None
    r = rotear(texto, 2, deptos)
    if not r or r[0][1] < config.AGENTES_LIMIAR * (0.6 if deptos else 1):
        return None
    if len(r) > 1 and r[0][1] - r[1][1] < 0.5:  # empate: prefere o Alfred generalista a chutar
        return None
    return r[0][0]


def fluxo_por_nome(nome: str):
    f = dados()["fluxos"]
    nome = sem_acento(nome.strip()).replace(" ", "-")
    return f.get(nome)


def interpretar(entrada: str):
    """Entende pedidos explícitos. Retorna (modo, alvo, texto) ou None.
    modo: 'agente' (alvo = agente), 'equipe' (alvo = None), 'fluxo' (alvo = fluxo), 'erro' (alvo = mensagem)."""
    e = entrada.strip()
    if e.startswith("@"):
        nome, _, resto = e[1:].partition(" ")
        nome = nome.lower()
        if nome == "equipe":
            return ("equipe", None, resto.strip()) if resto.strip() else ("erro", "Uso: @equipe <tarefa>", "")
        a = obter(nome)
        if not a:
            return ("erro", f"Não existe o agente '{nome}'. Use /agentes para ver a lista.", "")
        if not ativo(a["id"]):
            return ("erro", f"O agente {a['nome']} está desligado. Ligue na aba Agentes ou com /agente ligar {a['id']}.", "")
        return ("agente", a, resto.strip()) if resto.strip() else ("erro", f"Uso: @{a['id']} <pedido>", "")
    cmd, _, resto = e.partition(" ")
    if cmd == "/equipe":
        return ("equipe", None, resto.strip()) if resto.strip() else ("erro", "Uso: /equipe <tarefa>", "")
    if cmd == "/fluxo":
        nome, _, tarefa = resto.strip().partition(" ")
        f = fluxo_por_nome(nome) if nome else None
        if not f:
            nomes = ", ".join(dados()["fluxos"]) or "nenhum"
            return ("erro", f"Uso: /fluxo <nome> <tarefa>. Fluxos disponíveis: {nomes}", "")
        return ("fluxo", f, tarefa.strip()) if tarefa.strip() else ("erro", f"Uso: /fluxo {f['id']} <tarefa>", "")
    return None


# ---------- criação de agentes ----------
def criar(departamento: str, aid: str, nome: str, descricao: str, palavras: str, ferramentas: str, prompt: str):
    """Cria um agente novo (arquivo .md). Retorna (ok, mensagem)."""
    import tools
    departamento, aid = (departamento or "").strip().lower(), (aid or "").strip().lower()
    if not SLUG.match(departamento) or not SLUG.match(aid):
        return False, "Use só letras minúsculas, números e hífen em departamento e id (mínimo 2 caracteres)."
    if aid == ORQUESTRADOR or aid == "equipe" or aid in dados()["agentes"]:
        return False, f"O id '{aid}' já está em uso."
    nome, descricao, prompt = (nome or "").strip(), (descricao or "").strip(), (prompt or "").strip()
    if not nome or not descricao or len(prompt) < 20:
        return False, "Preencha nome, descrição e instruções (mínimo 20 caracteres)."
    if len(prompt) > 6000 or len(descricao) > 300 or len(nome) > 60:
        return False, "Texto grande demais."
    ferr = [f for f in _lista(ferramentas) if f in tools.FERRAMENTAS]
    pal = [p for p in _lista(palavras)][:30]
    def limpa(s):
        return re.sub(r"[\r\n]+", " ", s).replace("---", "-")
    pasta = Path(config.AGENTES_DIR) / departamento
    pasta.mkdir(parents=True, exist_ok=True)
    arq = pasta / f"{aid}.md"
    arq.write_text(f"---\nnome: {limpa(nome)}\ndescricao: {limpa(descricao)}\npalavras: {limpa(', '.join(pal))}\n"
                   f"ferramentas: {', '.join(ferr)}\n---\n{prompt}\n", encoding="utf-8")
    recarregar()
    return True, f"Agente '{nome}' criado em {departamento}/{aid}.md. Chame com @{aid}."
