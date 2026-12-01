"""Conexão GitHub: repositórios e issues. Só biblioteca padrão; fala apenas com api.github.com.

Ativa quando a variável de ambiente ALFRED_GITHUB_TOKEN existe (token pessoal; para leitura basta o escopo de leitura
de repositórios, e para criar issue/comentar, permissão de issues). O token nunca é gravado, mostrado nem devolvido.
Leitura roda livre; criar issue e comentar passam pelo cartão de aprovação.
"""
import json
import os
import re
import urllib.error
import urllib.request

import conexoes

nome = "github"
descricao = "GitHub: repositórios e issues (requer ALFRED_GITHUB_TOKEN)"

_API = "https://api.github.com"
_RE_REPO = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
_MAX_RESPOSTA = 1_000_000


def _token() -> str:
    return (os.environ.get("ALFRED_GITHUB_TOKEN") or "").strip()


def ativo() -> bool:
    return bool(_token())


def _requisitar(metodo: str, caminho: str, corpo: dict | None = None):
    """Chamada à API. Devolve o JSON; levanta RuntimeError com mensagem curta (sem o token)."""
    dados = json.dumps(corpo).encode() if corpo is not None else None
    req = urllib.request.Request(_API + caminho, data=dados, method=metodo, headers={
        "Authorization": "Bearer " + _token(), "Accept": "application/vnd.github+json", "User-Agent": "alfred-conexao",
        "X-GitHub-Api-Version": "2022-11-28", **({"Content-Type": "application/json"} if dados else {})})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read(_MAX_RESPOSTA).decode("utf-8", "replace") or "null")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read(5000).decode("utf-8", "replace")).get("message", "")
        except Exception:
            msg = ""
        dica = {401: "token inválido ou expirado", 403: "sem permissão ou limite de uso atingido",
                404: "não encontrado (ou o token não enxerga esse repositório)"}.get(e.code, "")
        raise RuntimeError(f"GitHub respondeu {e.code}: {dica or msg or 'erro'}"[:200]) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise RuntimeError("Não consegui falar com o GitHub (sem rede ou tempo esgotado).") from None


def _repo(r) -> str:
    r = str(r or "").strip()
    if not _RE_REPO.match(r):
        raise ValueError("repositório deve ser no formato dono/nome (ex.: caetano/alfred)")
    return r


def _inteiro(v, minimo, maximo, rotulo):
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ValueError(f"{rotulo} deve ser um número") from None
    if not minimo <= n <= maximo:
        raise ValueError(f"{rotulo} deve ficar entre {minimo} e {maximo}")
    return n


def _seguro(fn):
    """Erros de validação e de rede viram texto para o modelo, nunca exceção."""
    def f(**kw):
        try:
            return fn(**kw)
        except (ValueError, RuntimeError) as e:
            return f"GitHub: {e}"
    f.__name__ = fn.__name__
    f.__doc__ = fn.__doc__
    f.__wrapped__ = fn   # inspect.signature segue __wrapped__, então a conferência de argumentos continua valendo
    return f


def _listar_repos(limite=10):
    n = _inteiro(limite, 1, 30, "limite")
    itens = _requisitar("GET", f"/user/repos?per_page={n}&sort=updated")
    linhas = [f"{x['full_name']}{' (privado)' if x.get('private') else ''} - {(x.get('description') or '').strip()[:120]}"
              for x in itens]
    return conexoes.conteudo_externo("github", "\n".join(linhas) or "Nenhum repositório.")


def _listar_issues(repo, estado="open", limite=10):
    repo = _repo(repo)
    if estado not in ("open", "closed", "all"):
        raise ValueError("estado deve ser open, closed ou all")
    n = _inteiro(limite, 1, 30, "limite")
    itens = _requisitar("GET", f"/repos/{repo}/issues?state={estado}&per_page={n}")
    linhas = [f"#{x['number']} [{x['state']}] {x['title'][:150]} (por {x['user']['login']})"
              for x in itens if "pull_request" not in x]
    return conexoes.conteudo_externo("github", "\n".join(linhas) or "Nenhuma issue.")


def _ler_issue(repo, numero):
    repo = _repo(repo)
    n = _inteiro(numero, 1, 10_000_000, "numero")
    x = _requisitar("GET", f"/repos/{repo}/issues/{n}")
    return conexoes.conteudo_externo(
        "github", f"#{x['number']} [{x['state']}] {x['title']} (por {x['user']['login']})\n{(x.get('body') or '')[:2500]}")


def _criar_issue(repo, titulo, corpo=""):
    repo = _repo(repo)
    titulo, corpo = str(titulo or "").strip(), str(corpo or "")
    if not titulo or len(titulo) > 256 or len(corpo) > 6000:
        raise ValueError("título obrigatório (até 256 caracteres) e texto até 6000")
    x = _requisitar("POST", f"/repos/{repo}/issues", {"title": titulo, "body": corpo})
    return f"Issue criada: #{x['number']} {x['html_url']}"


def _comentar_issue(repo, numero, texto):
    repo = _repo(repo)
    n = _inteiro(numero, 1, 10_000_000, "numero")
    texto = str(texto or "").strip()
    if not texto or len(texto) > 6000:
        raise ValueError("texto obrigatório, até 6000 caracteres")
    x = _requisitar("POST", f"/repos/{repo}/issues/{n}/comments", {"body": texto})
    return f"Comentário publicado: {x['html_url']}"


def ferramentas() -> list:
    repo = {"type": "string", "description": "Repositório no formato dono/nome"}
    num = {"type": "integer", "description": "Número da issue"}
    return [
        {"nome": "listar_repos", "descricao": "Lista seus repositórios mais recentes.", "funcao": _seguro(_listar_repos),
         "parametros": {"limite": {"type": "integer", "description": "1 a 30 (padrão 10)"}}, "obrigatorios": [],
         "requer_aprovacao": False},
        {"nome": "listar_issues", "descricao": "Lista issues de um repositório.", "funcao": _seguro(_listar_issues),
         "parametros": {"repo": repo, "estado": {"type": "string", "description": "open, closed ou all (padrão open)"},
                        "limite": {"type": "integer", "description": "1 a 30 (padrão 10)"}},
         "obrigatorios": ["repo"], "requer_aprovacao": False},
        {"nome": "ler_issue", "descricao": "Lê o título e o texto de uma issue.", "funcao": _seguro(_ler_issue),
         "parametros": {"repo": repo, "numero": num}, "obrigatorios": ["repo", "numero"], "requer_aprovacao": False},
        {"nome": "criar_issue", "descricao": "Cria uma issue nova.", "funcao": _seguro(_criar_issue),
         "parametros": {"repo": repo, "titulo": {"type": "string", "description": "Título"},
                        "corpo": {"type": "string", "description": "Texto opcional"}},
         "obrigatorios": ["repo", "titulo"], "requer_aprovacao": True, "titulo_aprovacao": "Criar issue no GitHub",
         "resumo_aprovacao": lambda a: f"Repositório: {a.get('repo')}\nTítulo: {a.get('titulo')}\n\n{str(a.get('corpo', ''))[:1500]}"},
        {"nome": "comentar_issue", "descricao": "Publica um comentário em uma issue.", "funcao": _seguro(_comentar_issue),
         "parametros": {"repo": repo, "numero": num, "texto": {"type": "string", "description": "Comentário"}},
         "obrigatorios": ["repo", "numero", "texto"], "requer_aprovacao": True, "titulo_aprovacao": "Comentar no GitHub",
         "resumo_aprovacao": lambda a: f"Repositório: {a.get('repo')} #{a.get('numero')}\n\n{str(a.get('texto', ''))[:1500]}"},
    ]
