"""Ferramentas do Alfred. Todas retornam texto e as varreduras são somente leitura."""
import ast
import hashlib
import json
import math
import operator
import os
import platform
import re
import shlex
import shutil
import subprocess
import threading
import time
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import config
import internet
from biblioteca import lib

IGNORAR = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "AppData", "Library",
    "$RECYCLE.BIN", "System Volume Information", "Windows", "Program Files",
    "Program Files (x86)", "proc", "sys",
}
EXT_TEXTO = {".txt", ".md", ".py", ".js", ".ts", ".json", ".csv", ".html", ".css",
             ".java", ".c", ".cpp", ".h", ".log", ".ini", ".yml", ".yaml", ".sql"}


# ---------- utilitários ----------
def _fmt(b: float) -> str:
    for u in ("B", "KB", "MB", "GB", "TB"):
        if b < 1024:
            return f"{b:.1f} {u}"
        b /= 1024
    return f"{b:.1f} PB"


def _pasta(pasta: str | None) -> Path:
    # Sem pasta informada, usa a primeira pasta permitida (por padrão, a pasta pessoal)
    p = Path(pasta).expanduser() if pasta else Path(config.PASTAS_PERMITIDAS[0])
    p = p.resolve()
    for ok in config.PASTAS_PERMITIDAS:
        try:
            if p.is_relative_to(Path(ok).resolve()):
                return p
        except (ValueError, OSError):
            continue
    raise PermissionError(
        f"Pasta fora das permitidas: {p}. Edite PASTAS_PERMITIDAS em config.py se quiser liberar."
    )


def _arquivos(raiz: Path):
    """Percorre arquivos pulando pastas ocultas/de sistema, com limite de segurança."""
    n = 0
    for atual, dirs, files in os.walk(raiz):
        dirs[:] = [d for d in dirs if d not in IGNORAR and not d.startswith(".")]
        for nome in files:
            n += 1
            if n > config.MAX_ARQUIVOS_VARREDURA:
                return
            yield Path(atual) / nome


# ---------- arquivos ----------
def buscar_arquivos(termo: str, pasta: str | None = None) -> str:
    """Busca arquivos pelo nome."""
    raiz, t, achados = _pasta(pasta), termo.lower(), []
    for f in _arquivos(raiz):
        if t in f.name.lower():
            try:
                st = f.stat()
                achados.append(f"{f} ({_fmt(st.st_size)}, {datetime.fromtimestamp(st.st_mtime):%d/%m/%Y})")
            except OSError:
                continue
            if len(achados) >= config.MAX_RESULTADOS:
                break
    return "\n".join(achados) or f"Nenhum arquivo com '{termo}' em {raiz}."


def buscar_texto(termo: str, pasta: str | None = None) -> str:
    """Busca um texto dentro de arquivos de texto/código."""
    raiz, t, achados = _pasta(pasta), termo.lower(), []
    for f in _arquivos(raiz):
        if f.suffix.lower() not in EXT_TEXTO:
            continue
        try:
            if f.stat().st_size > 2_000_000:
                continue
            with f.open(encoding="utf-8", errors="ignore") as fh:
                for i, linha in enumerate(fh, 1):
                    if t in linha.lower():
                        achados.append(f"{f}:{i}: {linha.strip()[:120]}")
                        break  # uma ocorrência por arquivo
        except OSError:
            continue
        if len(achados) >= config.MAX_RESULTADOS:
            break
    return "\n".join(achados) or f"Nada com '{termo}' dentro dos arquivos de {raiz}."


def varrer_pasta(pasta: str | None = None) -> str:
    """Resumo de uma pasta: tamanho total, tipos que mais ocupam e maiores arquivos."""
    raiz = _pasta(pasta)
    total, qtd, por_ext, maiores = 0, 0, Counter(), []
    for f in _arquivos(raiz):
        try:
            s = f.stat().st_size
        except OSError:
            continue
        total += s
        qtd += 1
        por_ext[f.suffix.lower() or "(sem ext)"] += s
        maiores.append((s, f))
    maiores.sort(reverse=True)
    linhas = [f"Pasta: {raiz}", f"{qtd} arquivos, {_fmt(total)} no total", "Tipos que mais ocupam:"]
    linhas += [f"  {e}: {_fmt(s)}" for e, s in por_ext.most_common(6)]
    linhas.append("Maiores arquivos:")
    linhas += [f"  {_fmt(s)}  {f}" for s, f in maiores[:8]]
    return "\n".join(linhas)


def achar_duplicados(pasta: str | None = None) -> str:
    """Encontra arquivos duplicados (mesmo conteúdo). Só relata, não apaga."""
    raiz = _pasta(pasta)
    por_tamanho = defaultdict(list)
    for f in _arquivos(raiz):
        try:
            s = f.stat().st_size
        except OSError:
            continue
        if 1024 <= s <= 200_000_000:
            por_tamanho[s].append(f)

    grupos = []
    for s, lista in por_tamanho.items():
        if len(lista) < 2:
            continue
        por_hash = defaultdict(list)
        for f in lista:
            try:
                h = hashlib.sha1()
                with f.open("rb") as fh:
                    for bloco in iter(lambda: fh.read(1 << 20), b""):
                        h.update(bloco)
                por_hash[h.hexdigest()].append(f)
            except OSError:
                continue
        grupos += [(s, g) for g in por_hash.values() if len(g) > 1]

    if not grupos:
        return f"Nenhum duplicado encontrado em {raiz}."
    grupos.sort(key=lambda x: x[0] * (len(x[1]) - 1), reverse=True)
    desperdicio = sum(s * (len(g) - 1) for s, g in grupos)
    linhas = [f"{len(grupos)} grupos de duplicados, {_fmt(desperdicio)} desperdiçados:"]
    for s, g in grupos[:8]:
        linhas.append(f"- {_fmt(s)} x{len(g)}: " + " | ".join(str(x) for x in g[:3]))
    return "\n".join(linhas)


# ---------- sistema ----------
def _ram():
    try:
        import psutil
        m = psutil.virtual_memory()
        return m.total, m.available
    except ImportError:
        pass
    sistema = platform.system()
    if sistema == "Windows":
        import ctypes

        class MEM(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]

        m = MEM()
        m.dwLength = ctypes.sizeof(MEM)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.ullTotalPhys, m.ullAvailPhys
    if sistema == "Linux":
        info = {}
        for linha in Path("/proc/meminfo").read_text().splitlines():
            k, v = linha.split(":", 1)
            info[k] = int(v.split()[0]) * 1024
        return info["MemTotal"], info.get("MemAvailable", info["MemFree"])
    return None


def info_sistema() -> str:
    """Resumo do computador: SO, CPU, RAM e disco."""
    linhas = [f"Sistema: {platform.system()} {platform.release()} ({platform.machine()})",
              f"Núcleos de CPU: {os.cpu_count()}"]
    ram = _ram()
    if ram:
        total, livre = ram
        linhas.append(f"RAM: {_fmt(total - livre)} em uso de {_fmt(total)} ({_fmt(livre)} livres)")
    d = shutil.disk_usage(Path.home().anchor or "/")
    linhas.append(f"Disco: {_fmt(d.used)} usados de {_fmt(d.total)} ({_fmt(d.free)} livres)")
    try:
        import psutil
        linhas.append(f"CPU agora: {psutil.cpu_percent(interval=0.5)}%")
        if psutil.sensors_battery():
            b = psutil.sensors_battery()
            linhas.append(f"Bateria: {b.percent:.0f}% ({'carregando' if b.power_plugged else 'na bateria'})")
    except ImportError:
        linhas.append("(Instale psutil para ver CPU e bateria: pip install psutil)")
    return "\n".join(linhas)


def listar_processos(quantidade: int = 8) -> str:
    """Processos que mais usam memória (útil pra achar o que está deixando o PC lento)."""
    try:
        import psutil
    except ImportError:
        return "Preciso do psutil para isso: pip install psutil"
    procs = []
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            procs.append((p.info["memory_info"].rss, p.info["name"]))
        except (psutil.Error, AttributeError):
            continue
    agregados = Counter()
    for rss, nome in procs:
        agregados[nome] += rss
    return "\n".join(f"{_fmt(m)}  {n}" for n, m in agregados.most_common(int(quantidade)))


# ---------- apps ----------
def abrir_app(nome: str) -> str:
    """Abre um app da lista permitida em config.APPS."""
    chave = nome.lower().strip()
    app = config.APPS.get(chave)
    if not app:
        return f"Não tenho '{nome}' na lista. Disponíveis: {', '.join(config.APPS)}."
    sistema = platform.system()
    cmd = app.get(sistema)
    if not cmd:
        return f"'{nome}' não está configurado para {sistema}."
    try:
        if sistema == "Windows":
            subprocess.Popen(cmd, shell=True)  # comando vem só do config.py
        else:
            subprocess.Popen(shlex.split(cmd))
    except OSError as e:
        return f"Não consegui abrir '{nome}': {e}"
    return f"Abrindo {nome}."


# ---------- notas e lembretes ----------
_lock = threading.Lock()


def salvar_nota(texto: str) -> str:
    """Salva uma anotação rápida em notas.md."""
    with config.NOTAS_FILE.open("a", encoding="utf-8") as f:
        f.write(f"- [{datetime.now():%d/%m/%Y %H:%M}] {texto}\n")
    return "Anotado."


def _ler_lembretes() -> list:
    if config.LEMBRETES_FILE.exists():
        try:
            return json.loads(config.LEMBRETES_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return []
    return []


def _gravar_lembretes(lista: list) -> None:
    config.LEMBRETES_FILE.write_text(json.dumps(lista, ensure_ascii=False, indent=2), encoding="utf-8")


def criar_lembrete(texto: str, minutos: float) -> str:
    """Cria um lembrete para daqui a N minutos (avisa enquanto o Alfred estiver aberto)."""
    quando = datetime.now() + timedelta(minutes=float(minutos))
    with _lock:
        lista = _ler_lembretes()
        lista.append({"id": uuid.uuid4().hex[:6], "texto": texto,
                      "quando": quando.isoformat(timespec="seconds"), "avisado": False})
        _gravar_lembretes(lista)
    return f"Lembrete criado para {quando:%d/%m %H:%M}: {texto}"


def listar_lembretes() -> str:
    """Lista os lembretes pendentes."""
    with _lock:
        pend = [l for l in _ler_lembretes() if not l["avisado"]]
    if not pend:
        return "Nenhum lembrete pendente."
    return "\n".join(f"{datetime.fromisoformat(l['quando']):%d/%m %H:%M}  {l['texto']}" for l in pend)


def iniciar_vigia(ao_vencer) -> None:
    """Thread que checa lembretes vencidos a cada 15s e chama ao_vencer(texto)."""
    def loop():
        while True:
            time.sleep(15)
            vencidos = []
            with _lock:
                lista = _ler_lembretes()
                agora = datetime.now()
                for l in lista:
                    if not l["avisado"] and datetime.fromisoformat(l["quando"]) <= agora:
                        l["avisado"] = True
                        vencidos.append(l["texto"])
                if vencidos:
                    _gravar_lembretes(lista)
            for t in vencidos:
                ao_vencer(t)

    threading.Thread(target=loop, daemon=True).start()


def data_hora() -> str:
    """Data e hora atuais."""
    return datetime.now().strftime("%A, %d/%m/%Y %H:%M")


# ---------- biblioteca (documentos que o Caetano enviou) ----------
def buscar_biblioteca(pergunta: str) -> str:
    """Busca nos documentos da biblioteca os trechos mais relevantes para a pergunta."""
    res = lib.buscar(pergunta, k=4, estrito=False)
    if not res:
        if not lib.listar():
            return "A biblioteca está vazia. Envie arquivos na aba Biblioteca."
        return "Nada relevante encontrado na biblioteca para essa pergunta."
    return "\n\n".join(
        f"[{r['nome']}{', ' + r['rotulo'] if r['rotulo'] else ''}]\n{r['texto'][:700]}" for r in res
    )


def listar_biblioteca() -> str:
    """Lista os documentos que estão na biblioteca."""
    docs = lib.listar()
    if not docs:
        return "A biblioteca está vazia."
    return "\n".join(f"- {d['nome']} ({d['tipo']}, {d['trechos']} trecho{'s' if d['trechos'] != 1 else ''})" for d in docs)


def ler_documento(nome: str, parte: int = 1) -> str:
    """Lê um documento da biblioteca em partes sequenciais (para resumir ou estudar o arquivo todo)."""
    meta = lib.achar_doc(nome)
    if not meta:
        return f"Não achei '{nome}' na biblioteca. Use listar_biblioteca para ver os nomes."
    texto, p, total = lib.ler_parte(meta, int(parte))
    rodape = f"\n\n(parte {p} de {total}" + (f"; peça a parte {p + 1} para continuar)" if p < total else "; fim)")
    return f"[{meta['nome']}]\n{texto}{rodape}"


# ---------- internet limitada ----------
def acessar_site(url: str, parte: int = 1) -> str:
    """Le o texto de uma pagina da internet (somente sites autorizados pelo usuario)."""
    return internet.acessar(url, int(parte or 1))


# ---------- área de trabalho, leitura e cálculo ----------
EXT_ESCRITA = {".md", ".txt", ".csv", ".json", ".html", ".css", ".js", ".py", ".sql", ".yml", ".yaml",
               ".xml", ".svg", ".log", ".toml", ".ini"}
_NOMES_SENSIVEIS = {"token.txt", "memoria.json", "internet.json", "agentes_estado.json", ".env", "id_rsa", "id_ed25519",
                    "credentials", "known_hosts", "authorized_keys", "shadow", "passwd"}
_EXT_SENSIVEIS = {".pem", ".key", ".p12", ".pfx", ".kdbx", ".ppk"}
_PASTAS_SENSIVEIS = {".ssh", ".aws", ".gnupg", ".kube", ".docker"}


def _workspace() -> Path:
    config.WORKSPACE_DIR.mkdir(exist_ok=True)
    return config.WORKSPACE_DIR.resolve()


def _no_workspace(nome: str) -> Path:
    """Resolve um nome relativo dentro do workspace. Qualquer fuga (.., link, caminho absoluto) é recusada."""
    ws = _workspace()
    nome = (nome or "").strip().replace("\\", "/")
    if not nome or nome.startswith("/") or ":" in nome:
        raise PermissionError("Use um nome relativo, como 'relatorio.md' ou 'projeto/index.html'.")
    p = (ws / nome).resolve()
    if not p.is_relative_to(ws) or p == ws:
        raise PermissionError("Só posso escrever dentro da pasta workspace.")
    return p


def escrever_arquivo(nome: str, conteudo: str) -> str:
    p = _no_workspace(nome)
    if p.suffix.lower() not in EXT_ESCRITA:
        raise PermissionError(f"Tipo de arquivo não permitido ({p.suffix or 'sem extensão'}). "
                              f"Permitidos: {' '.join(sorted(EXT_ESCRITA))}")
    dados = (conteudo or "").encode("utf-8")
    if len(dados) > config.MAX_ESCRITA_KB * 1024:
        return f"Conteúdo grande demais (máximo {config.MAX_ESCRITA_KB} KB)."
    if len(p.relative_to(_workspace()).parts) > 4:
        raise PermissionError("Pastas aninhadas demais.")
    existia = p.exists()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(dados)
    return f"{'Atualizei' if existia else 'Criei'} {p.relative_to(_workspace()).as_posix()} ({_fmt(len(dados))}) no workspace."


def listar_workspace() -> str:
    ws = _workspace()
    itens = sorted(f for f in ws.rglob("*") if f.is_file())
    if not itens:
        return "O workspace está vazio."
    return "\n".join(f"{f.relative_to(ws).as_posix()}  ({_fmt(f.stat().st_size)})" for f in itens[:60])


def ler_arquivo(caminho: str, parte: int = 1) -> str:
    """Lê um arquivo de texto/código (somente leitura, dentro das pastas permitidas ou do workspace)."""
    if not caminho:
        return "Informe o caminho do arquivo."
    c = Path(caminho).expanduser()
    if not c.is_absolute():
        c = _workspace() / c
    c = c.resolve()
    ws = _workspace()
    if not c.is_relative_to(ws):
        c = _pasta(str(c))
        base = Path(config.BASE_DIR).resolve()
        if c.is_relative_to(base) and not c.is_relative_to(Path(config.AGENTES_DIR).resolve()):
            raise PermissionError("Os arquivos internos do Alfred não podem ser lidos por aqui.")
    partes = {p.lower() for p in c.parts}
    if c.name.lower() in _NOMES_SENSIVEIS or c.suffix.lower() in _EXT_SENSIVEIS or partes & _PASTAS_SENSIVEIS:
        raise PermissionError("Arquivo sensível: não leio chaves, senhas ou credenciais.")
    if not c.is_file():
        return f"Não achei o arquivo: {c}"
    if c.suffix.lower() not in EXT_TEXTO and c.suffix.lower() not in EXT_ESCRITA:
        return f"Só leio arquivos de texto e código ({c.suffix or 'sem extensão'} não está na lista)."
    if c.stat().st_size > 2_000_000:
        return "Arquivo grande demais para ler de uma vez (máximo 2 MB)."
    texto = c.read_text(encoding="utf-8", errors="ignore")
    tam = 2800
    total = max(1, -(-len(texto) // tam))
    parte = max(1, min(int(parte or 1), total))
    trecho = texto[(parte - 1) * tam: parte * tam]
    return f"[{c.name} - parte {parte}/{total}]\n{trecho}" + (f"\n[continua: parte {parte + 1}]" if parte < total else "")


def listar_pasta(pasta: str | None = None) -> str:
    p = _pasta(pasta)
    if not p.is_dir():
        return f"Não é uma pasta: {p}"
    linhas = []
    for f in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        if f.name.startswith("."):
            continue
        try:
            linhas.append(f"[pasta] {f.name}" if f.is_dir() else f"{f.name}  ({_fmt(f.stat().st_size)})")
        except OSError:
            continue
        if len(linhas) >= 60:
            linhas.append("...")
            break
    return f"{p}\n" + ("\n".join(linhas) or "(vazia)")


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
        ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUNCS = {"sqrt": math.sqrt, "abs": abs, "round": round, "min": min, "max": max, "sin": math.sin,
          "cos": math.cos, "tan": math.tan, "log": math.log, "log10": math.log10, "floor": math.floor,
          "ceil": math.ceil, "radians": math.radians, "degrees": math.degrees}
_CONST = {"pi": math.pi, "e": math.e}


def calcular(expressao: str) -> str:
    """Calculadora segura: só números, operadores e funções matemáticas básicas."""
    def av(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            a, b = av(n.left), av(n.right)
            if isinstance(n.op, ast.Pow) and (abs(b) > 1000 or abs(a) > 1e6):
                raise ValueError("potência grande demais")
            return _OPS[type(n.op)](a, b)
        if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](av(n.operand))
        if isinstance(n, ast.Name) and n.id in _CONST:
            return _CONST[n.id]
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUNCS and not n.keywords:
            return _FUNCS[n.func.id](*[av(a) for a in n.args])
        raise ValueError("expressão não permitida")
    texto = (expressao or "").replace("^", "**")
    if len(texto) > 200:
        return "Expressão longa demais."
    try:
        r = av(ast.parse(texto.strip(), mode="eval").body)
    except ZeroDivisionError:
        return "Divisão por zero."
    except (ValueError, SyntaxError, TypeError, OverflowError) as e:
        return f"Não consegui calcular ({e}). Use números, + - * / ** % e funções como sqrt()."
    return f"{texto.strip()} = {round(r, 10) if isinstance(r, float) else r}"


def executar_python(codigo: str) -> str:
    """Roda um código Python curto, mas só depois de você aprovar (o código é mostrado na tela)."""
    import aprovacao
    import execucao
    motivo = execucao.verificar(codigo or "")
    if motivo:
        return f"Código recusado pelas travas de segurança: {motivo}"
    if not aprovacao.pedir("Executar código Python", codigo):
        return "O Caetano não aprovou a execução (ou o tempo acabou). Nada foi executado."
    return execucao.executar(codigo, config.EXEC_TEMPO, config.EXEC_MEMORIA_MB, config.EXEC_SAIDA_MAX)


# ---------- dual boot ----------
_RE_BOOT_EFI = re.compile(r"^[0-9A-Fa-f]{4}$")
_RE_BOOT_GUID = re.compile(r"^\{[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\}$")
_RE_BOOT_TITULO = re.compile(r"^[^\x00-\x1f\x7f]{1,100}$")


def _uefi() -> bool:
    return os.path.isdir("/sys/firmware/efi")


def _admin_windows() -> bool:
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _prefixo_root() -> list:
    """Linux: comandos de boot precisam de root. Fora do root usa 'sudo -n' (nunca trava pedindo senha)."""
    return [] if getattr(os, "geteuid", lambda: 1)() == 0 else ["sudo", "-n"]


def _plano_boot(atual: str, alvo: str) -> list:
    """Monta os comandos (lista de listas, sem shell). Levanta ValueError com instrução clara se faltar configuração."""
    if atual == "Linux":
        ident = (config.BOOT_WINDOWS_ID or "").strip()
        metodo = (config.BOOT_METODO_LINUX or "auto").lower()
        if metodo not in ("auto", "efibootmgr", "grub"):
            raise ValueError(f"ALFRED_BOOT_METODO inválido ('{metodo}'). Use auto, efibootmgr ou grub.")
        if metodo == "auto":
            metodo = "efibootmgr" if (shutil.which("efibootmgr") and _uefi()) else "grub"
        if not ident:
            raise ValueError(
                "Entrada do Windows não configurada. Defina BOOT_WINDOWS_ID em config.py ou a variável "
                "ALFRED_BOOT_WINDOWS_ID. Com UEFI, rode `efibootmgr` e use o número da linha do Windows "
                "(ex.: Boot0000* Windows Boot Manager -> 0000). Com GRUB, use o título exato da entrada.")
        if metodo == "efibootmgr":
            if not shutil.which("efibootmgr"):
                raise ValueError("efibootmgr não está instalado (ou use ALFRED_BOOT_METODO=grub).")
            if not _RE_BOOT_EFI.match(ident):
                raise ValueError(f"BOOT_WINDOWS_ID '{ident}' não parece um número do efibootmgr (4 dígitos hex, ex.: 0000).")
            definir = [*_prefixo_root(), "efibootmgr", "--bootnext", ident.upper()]
        else:
            gr = shutil.which("grub-reboot") or shutil.which("grub2-reboot")
            if not gr:
                raise ValueError("Nem efibootmgr nem grub-reboot estão disponíveis neste Linux.")
            if not _RE_BOOT_TITULO.match(ident):
                raise ValueError("BOOT_WINDOWS_ID contém caracteres inválidos para uma entrada do GRUB.")
            definir = [*_prefixo_root(), os.path.basename(gr), ident]
        return [definir, ["systemctl", "reboot"]]
    ident = (config.BOOT_LINUX_ID or "").strip()
    if not ident:
        raise ValueError(
            "Entrada do Linux não configurada. Defina BOOT_LINUX_ID em config.py ou a variável ALFRED_BOOT_LINUX_ID "
            "com o GUID da entrada de firmware (num prompt de administrador: `bcdedit /enum firmware`, "
            "use o identificador {...} da linha do Linux/GRUB).")
    if not _RE_BOOT_GUID.match(ident):
        raise ValueError("BOOT_LINUX_ID deve ser um GUID no formato {xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx}.")
    if not _admin_windows():
        raise ValueError("Abra o Alfred em um terminal de administrador: o bcdedit exige essa permissão.")
    return [["bcdedit", "/set", "{fwbootmgr}", "bootsequence", ident, "/addfirst"], ["shutdown", "/r", "/t", "0"]]


def trocar_so(destino: str = "") -> str:
    """Reinicia direto no outro sistema (Linux <-> Windows), só depois de você aprovar no cartão."""
    import aprovacao
    atual = platform.system()
    if atual not in ("Linux", "Windows"):
        return f"A troca de sistema só está disponível em Linux e Windows (detectado: {atual or 'desconhecido'})."
    alvo = "Windows" if atual == "Linux" else "Linux"
    pedido = (destino or "").strip().lower()
    if pedido and pedido not in ("windows", "linux"):
        return f"Destino inválido: '{destino}'. Use 'windows' ou 'linux'."
    if pedido == atual.lower():
        return f"Já estamos no {atual}. O único destino possível é {alvo}."
    try:
        comandos = _plano_boot(atual, alvo)
    except ValueError as e:
        return str(e)
    detalhe = (f"Sistema atual: {atual}\nDestino: {alvo}\n\nComandos (nesta ordem):\n"
               + "\n".join("  " + " ".join(c) for c in comandos)
               + "\n\nSalve seu trabalho: o computador reinicia logo após a aprovação.")
    if not aprovacao.pedir(f"Reiniciar no {alvo}", detalhe):
        return "O Caetano não aprovou a reinicialização (ou o tempo acabou). Nada foi alterado."
    for i, cmd in enumerate(comandos):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        except FileNotFoundError:
            return f"Comando não encontrado: {cmd[0]}. Nada foi reiniciado."
        except subprocess.TimeoutExpired:
            return f"O comando '{cmd[0]}' demorou demais. Nada foi reiniciado." if i == 0 else f"Reinicialização no {alvo} solicitada."
        if r.returncode != 0:
            erro = (r.stderr or r.stdout or "sem detalhes").strip()[:300]
            dica = " (para sudo sem senha, libere esses comandos no sudoers)" if cmd[0] == "sudo" else ""
            return f"Falha em '{' '.join(cmd[:3])}': {erro}{dica}. O computador não foi reiniciado." if i == 0 \
                else f"O comando de reinício falhou: {erro}"
    return f"Reiniciando agora no {alvo}."


# Depois que texto da internet entra na conversa, so estas ferramentas continuam liberadas naquela pergunta.
# Assim, uma pagina maliciosa nao consegue mandar o Alfred abrir apps, ler arquivos ou salvar notas.
PERMITIDAS_COM_EXTERNO = {"acessar_site", "data_hora"}

# ---------- registro (o que o modelo enxerga) ----------
def _schema(nome, desc, props=None, obrig=None):
    return {"type": "function", "function": {
        "name": nome, "description": desc,
        "parameters": {"type": "object", "properties": props or {}, "required": obrig or []}}}


_S = {"type": "string"}
_PASTA = {"type": "string", "description": "Pasta (opcional; padrão: pasta pessoal)"}

def importar_modulo(url: str = "") -> str:
    """Só pelo comando /importar (sem schema: o modelo não consegue chamar). Passa pelo cartão de aprovação."""
    import modulos
    return modulos.importar(url)


def executar_modulo(nome: str = "", args: str = "") -> str:
    import modulos
    if not nome:
        return "Informe o nome do módulo. " + modulos.descrever()
    return modulos.executar(nome, args)


FERRAMENTAS = {f.__name__: f for f in (
    buscar_arquivos, buscar_texto, varrer_pasta, achar_duplicados, info_sistema,
    listar_processos, abrir_app, salvar_nota, criar_lembrete, listar_lembretes, data_hora,
    buscar_biblioteca, listar_biblioteca, ler_documento, acessar_site,
    escrever_arquivo, listar_workspace, ler_arquivo, listar_pasta, calcular, executar_python, trocar_so, executar_modulo, importar_modulo)}

SCHEMAS = [
    _schema("buscar_arquivos", "Busca arquivos pelo nome no computador.",
            {"termo": {"type": "string", "description": "Parte do nome do arquivo"}, "pasta": _PASTA}, ["termo"]),
    _schema("buscar_texto", "Busca um texto dentro do conteúdo de arquivos de texto e código.",
            {"termo": {"type": "string", "description": "Texto a procurar"}, "pasta": _PASTA}, ["termo"]),
    _schema("varrer_pasta", "Analisa uma pasta: tamanho total, tipos que mais ocupam e maiores arquivos.",
            {"pasta": _PASTA}),
    _schema("achar_duplicados", "Encontra arquivos duplicados em uma pasta (somente relata).", {"pasta": _PASTA}),
    _schema("info_sistema", "Mostra SO, CPU, RAM, disco e bateria do computador."),
    _schema("listar_processos", "Lista os programas que mais consomem memória agora.",
            {"quantidade": {"type": "integer", "description": "Quantos mostrar (padrão 8)"}}),
    _schema("abrir_app", "Abre um aplicativo permitido (calculadora, navegador, vscode...).",
            {"nome": {"type": "string", "description": "Nome do app"}}, ["nome"]),
    _schema("salvar_nota", "Salva uma anotação rápida.", {"texto": _S}, ["texto"]),
    _schema("criar_lembrete", "Cria um lembrete para daqui a N minutos.",
            {"texto": _S, "minutos": {"type": "number", "description": "Minutos a partir de agora"}},
            ["texto", "minutos"]),
    _schema("listar_lembretes", "Lista lembretes pendentes."),
    _schema("data_hora", "Retorna a data e hora atuais."),
    _schema("buscar_biblioteca", "Procura nos documentos da biblioteca (PDFs, livros, notas que o usuário enviou) "
            "os trechos que respondem a uma pergunta.",
            {"pergunta": {"type": "string", "description": "Pergunta ou palavras-chave"}}, ["pergunta"]),
    _schema("listar_biblioteca", "Lista os documentos disponíveis na biblioteca."),
    _schema("ler_documento", "Lê um documento da biblioteca em partes, para resumir ou estudar o arquivo inteiro.",
            {"nome": {"type": "string", "description": "Nome (ou parte do nome) do documento"},
             "parte": {"type": "integer", "description": "Número da parte (padrão 1)"}}, ["nome"]),
    _schema("acessar_site", "Lê o texto de uma página da internet. Só funciona em sites que o usuário autoriza "
            "(o sistema pergunta a ele). Use apenas URLs https informadas pelo usuário ou vistas em páginas já lidas.",
            {"url": {"type": "string", "description": "Endereço completo, começando com https://"},
             "parte": {"type": "integer", "description": "Parte da página, para continuar a leitura (padrão 1)"}},
            ["url"]),
    _schema("ler_arquivo", "Lê um arquivo de texto ou código do computador (somente leitura) ou do workspace.",
            {"caminho": {"type": "string", "description": "Caminho do arquivo (nome simples = workspace)"},
             "parte": {"type": "integer", "description": "Parte, para arquivos longos (padrão 1)"}}, ["caminho"]),
    _schema("listar_pasta", "Lista o conteúdo de uma pasta do computador (somente leitura).", {"pasta": _PASTA}),
    _schema("escrever_arquivo", "Salva um arquivo de texto no workspace (a pasta de entregas do Alfred). "
            "Use para guardar documentos, planos, código, relatórios. Nome relativo, ex.: 'plano.md'.",
            {"nome": {"type": "string", "description": "Nome do arquivo, com extensão (.md, .txt, .html, .py, .csv...)"},
             "conteudo": {"type": "string", "description": "Conteúdo completo do arquivo"}}, ["nome", "conteudo"]),
    _schema("listar_workspace", "Lista os arquivos já produzidos no workspace."),
    _schema("calcular", "Calcula uma expressão matemática (+ - * / ** % sqrt log sin cos pi...).",
            {"expressao": {"type": "string", "description": "Ex.: 1250*0.15 + sqrt(144)"}}, ["expressao"]),
    _schema("executar_python", "Executa um código Python curto (cálculos, análise de dados, testar lógica). "
            "Só módulos matemáticos/texto/dados, sem arquivos nem rede. O usuário precisa aprovar antes de rodar. "
            "Use print() para mostrar resultados.",
            {"codigo": {"type": "string", "description": "Código Python completo"}}, ["codigo"]),
    _schema("trocar_so", "Reinicia o computador direto no outro sistema do dual boot (Linux <-> Windows). "
            "O usuário precisa aprovar no cartão antes; use só quando ele pedir explicitamente para trocar de sistema.",
            {"destino": {"type": "string", "description": "'windows' ou 'linux' (opcional; padrão: o outro sistema)"}}),
    _schema("executar_modulo", "Roda o comando de um módulo ativo (projeto/ferramenta salvo em modulos/) com argumentos. "
            "Só módulos marcados [x] que tenham comando; o usuário precisa aprovar no cartão antes.",
            {"nome": {"type": "string", "description": "Id do módulo (veja os MÓDULOS ATIVOS no contexto)"},
             "args": {"type": "string", "description": "Argumentos da linha de comando (opcional)"}}, ["nome"]),
]
SCHEMAS_EXTERNO = [s for s in SCHEMAS if s["function"]["name"] in PERMITIDAS_COM_EXTERNO]


# ---------- conexões plug-and-play (pasta conexoes/) ----------
_NUCLEO = dict(FERRAMENTAS)
_SCHEMAS_NUCLEO = list(SCHEMAS)
_trava_conexoes = threading.Lock()


def sincronizar_conexoes() -> None:
    """Põe as ferramentas das conexões ativas em FERRAMENTAS/SCHEMAS (e tira as que sumiram). Nunca levanta erro
    e nunca sobrescreve uma ferramenta do núcleo. Barata: só reimporta quando algum arquivo da pasta muda."""
    try:
        import conexoes
        funcs, schemas = conexoes.ferramentas_ativas()
    except Exception:
        funcs, schemas = {}, []
    with _trava_conexoes:
        for n in [n for n in FERRAMENTAS if n not in _NUCLEO]:
            del FERRAMENTAS[n]
        FERRAMENTAS.update({n: f for n, f in funcs.items() if n not in _NUCLEO})
        SCHEMAS[:] = _SCHEMAS_NUCLEO + [x for x in schemas if x["function"]["name"] in funcs and x["function"]["name"] not in _NUCLEO]


def executar(nome: str, args: dict) -> str:
    if nome not in _NUCLEO:
        sincronizar_conexoes()
    func = FERRAMENTAS.get(nome)
    if not func:
        return f"Ferramenta desconhecida: {nome}"
    try:
        return str(func(**(args or {})))[: 3600 if nome in ("acessar_site", "ler_arquivo") else 3000]
    except PermissionError as e:
        return f"Bloqueado: {e}"
    except TypeError as e:
        return f"Argumentos inválidos para {nome}: {e}"
    except Exception as e:
        return f"Erro em {nome}: {e}"
