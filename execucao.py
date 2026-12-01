"""Executor de Python com travas. Roda código pequeno (cálculos, análise de dados, protótipos de lógica).

ATENÇÃO: são travas de segurança, não uma caixa-preta perfeita. Por isso o Alfred SEMPRE mostra o código
e só roda depois da sua aprovação. Camadas: (1) verificação do código antes de rodar (AST), (2) processo
separado em modo isolado, sem variáveis de ambiente, numa pasta temporária, (3) builtins reduzidos e só
módulos de uma lista curta (sem arquivos, rede ou sistema), (4) limites de memória, CPU e tempo.
"""
import ast
import json
import os
import subprocess
import sys
import tempfile

PERMITIDOS = {"math", "statistics", "random", "re", "json", "datetime", "collections", "itertools",
              "functools", "string", "textwrap", "decimal", "fractions", "heapq", "bisect", "csv",
              "unicodedata", "operator", "numbers", "dataclasses", "enum", "typing"}
NOMES_PROIBIDOS = {"__import__", "eval", "exec", "compile", "open", "input", "globals", "locals", "vars",
                   "getattr", "setattr", "delattr", "breakpoint", "exit", "quit", "memoryview", "help",
                   "type", "super", "object", "classmethod", "staticmethod", "property"}
BUILTINS_OK = ("abs all any ascii bin bool bytes callable chr complex dict divmod enumerate filter float "
               "format frozenset hash hex int isinstance issubclass iter len list map max min next oct ord pow "
               "print range repr reversed round set slice sorted str sum tuple zip "
               "Exception ValueError TypeError KeyError IndexError ZeroDivisionError ArithmeticError "
               "StopIteration AttributeError RuntimeError NotImplementedError AssertionError "
               "True False None").split()


def verificar(codigo: str):
    """Retorna None se o código passou nas travas, ou o motivo da recusa."""
    if len(codigo) > 20000:
        return "Código grande demais (máximo 20 mil caracteres)."
    try:
        arvore = ast.parse(codigo)
    except SyntaxError as e:
        return f"Erro de sintaxe na linha {e.lineno}: {e.msg}"
    for no in ast.walk(arvore):
        if isinstance(no, ast.Import):
            for a in no.names:
                if a.name.split(".")[0] not in PERMITIDOS or "." in a.name:
                    return f"Módulo não permitido: {a.name}"
        elif isinstance(no, ast.ImportFrom):
            if no.level or not no.module or no.module.split(".")[0] not in PERMITIDOS or "." in no.module:
                return f"Módulo não permitido: {no.module or '.'}"
        elif isinstance(no, ast.Name):
            if no.id in NOMES_PROIBIDOS or (no.id.startswith("__") and no.id.endswith("__")):
                return f"Nome não permitido: {no.id}"
        elif isinstance(no, ast.Attribute):
            if no.attr.startswith("_"):
                return f"Atributo não permitido: {no.attr}"
        elif isinstance(no, (ast.Global, ast.Nonlocal)):
            return "global/nonlocal não são permitidos."
        elif isinstance(no, (ast.AsyncFunctionDef, ast.Await, ast.AsyncFor, ast.AsyncWith, ast.Yield, ast.YieldFrom)):
            return "Código assíncrono e geradores não são permitidos."
        elif isinstance(no, ast.Constant) and isinstance(no.value, str) and "__" in no.value:
            return "Textos com '__' não são permitidos."
    return None


def _filho() -> None:
    """Modo filho: lê o código, aplica limites e executa com builtins reduzidos."""
    dados = json.loads(sys.stdin.read())
    codigo, tempo, mem_mb, saida_max = dados["codigo"], dados["tempo"], dados["mem"], dados["saida"]
    try:
        import resource
        for lim, val in ((resource.RLIMIT_CPU, tempo + 1), (resource.RLIMIT_AS, mem_mb * 1024 * 1024),
                         (resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_NOFILE, 16)):
            try:
                resource.setrlimit(lim, (val, val))
            except (ValueError, OSError):
                pass
        try:
            resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))
        except (ValueError, OSError):
            pass
    except ImportError:
        pass  # Windows: sem rlimit; o tempo limite do processo pai continua valendo

    import builtins
    import types
    real_import = builtins.__import__
    cache = {}

    def importar(nome, globais=None, locais=None, fromlist=(), level=0):
        raiz = nome.split(".")[0]
        if level or raiz not in PERMITIDOS or "." in nome:
            raise ImportError(f"módulo não permitido: {nome}")
        if raiz not in cache:
            mod = real_import(raiz)
            # Entrega só o que é público e não é outro módulo (evita alcançar os/sys por dentro de um módulo).
            ns = types.SimpleNamespace(**{k: v for k, v in vars(mod).items()
                                          if not k.startswith("_") and not isinstance(v, types.ModuleType)})
            cache[raiz] = ns
        return cache[raiz]

    seguros = {n: getattr(builtins, n) for n in BUILTINS_OK if hasattr(builtins, n)}
    seguros["__import__"] = importar

    class Saida:
        def __init__(self):
            self.n = 0

        def write(self, s):
            self.n += len(s)
            if self.n > saida_max * 3:
                raise SystemExit("saída longa demais")
            sys.__stdout__.write(s)
            return len(s)

        def flush(self):
            pass

    sys.stdout = Saida()
    sys.stderr = sys.stdout
    try:
        exec(compile(codigo, "<alfred>", "exec"), {"__builtins__": seguros, "__name__": "alfred"})
    except SystemExit:
        pass
    except BaseException as e:  # noqa: erro do código do usuário: mostra só o tipo e a mensagem
        sys.__stdout__.write(f"\nErro: {type(e).__name__}: {e}\n")
    sys.__stdout__.flush()
    os._exit(0)


def executar(codigo: str, tempo: int = 10, mem_mb: int = 400, saida_max: int = 4000) -> str:
    motivo = verificar(codigo)
    if motivo:
        return f"Código recusado pelas travas de segurança: {motivo}"
    with tempfile.TemporaryDirectory(prefix="alfred_exec_") as pasta:
        try:
            p = subprocess.run(
                [sys.executable, "-I", os.path.abspath(__file__), "--filho"],
                input=json.dumps({"codigo": codigo, "tempo": tempo, "mem": mem_mb, "saida": saida_max}),
                capture_output=True, text=True, timeout=tempo, cwd=pasta, env={}, errors="replace")
        except subprocess.TimeoutExpired:
            return f"Interrompido: passou de {tempo} segundos."
    saida = (p.stdout or "") + (p.stderr or "")
    if len(saida) > saida_max:
        saida = saida[:saida_max] + "\n[saída cortada]"
    return saida.strip() or "(sem saída: use print() para mostrar resultados)"


if __name__ == "__main__":
    if "--filho" in sys.argv:
        _filho()
