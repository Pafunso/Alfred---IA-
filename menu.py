"""Catálogo e seletor do /menu. O terminal usa o seletor daqui; a web recebe o mesmo catálogo em /api/menu."""
import os
import platform
import re
import sys
import unicodedata

import agentes

PAGINA = 12  # linhas visíveis da lista no terminal


def itens() -> list:
    """Lista única de ações. 'cmd' é o texto que seria digitado; 'arg' = precisa de complemento (vai para o campo)."""
    alvo = "Windows" if platform.system() == "Linux" else "Linux"

    def i(cat, rot, desc, cmd, arg=False):
        return {"categoria": cat, "rotulo": rot, "desc": desc, "cmd": cmd, "arg": arg}
    lista = [
        i("Conversa", "Nova conversa", "Começa uma conversa nova (a atual fica salva)", "/nova"),
        i("Conversa", "Conversas salvas", "Lista as conversas para retomar", "/conversas"),
        i("Conversa", "Modo", "Mostra os modos e o atual (/modo nome troca)", "/modo"),
        i("Conversa", "Limpar memória", "Apaga as mensagens da conversa atual", "/limpar"),
        i("Sistema", f"Trocar de SO (reiniciar no {alvo})", "Pede aprovação antes de reiniciar", "/trocar-so"),
        i("Sistema", "Estado do computador", "CPU, RAM, disco e bateria", "/sistema"),
        i("Sistema", "Processos", "O que mais consome memória", "/processos"),
        i("Sistema", "Varrer pasta", "Tamanho e maiores arquivos de uma pasta", "/varrer ", True),
        i("Sistema", "Arquivos duplicados", "Acha duplicados em uma pasta", "/duplicados ", True),
        i("Agentes", "Listar agentes", "Especialistas por departamento", "/agentes"),
        i("Agentes", "Fluxos prontos", "Sequências de especialistas", "/fluxos"),
        i("Agentes", "Montar equipe", "O Alfred escolhe os especialistas da tarefa", "/equipe ", True),
    ]
    try:
        for dp in agentes.publico()["departamentos"]:
            for a in dp["agentes"]:
                if a["ativo"]:
                    lista.append(i(f"Agentes: {dp['nome']}", a["nome"], a["descricao"], "@" + a["id"] + " ", True))
    except Exception:
        pass
    try:
        import provedores
        for x in provedores.listar_provedores():
            chave = "local" if x["local"] else ("chave ok" if x["tem_chave"] else "sem chave: defina " + x["variavel"])
            lista.append(i("Provedor", f"[{'x' if x['ativo'] else ' '}] {x['rotulo']}", chave, "/provedor " + x["nome"]))
    except Exception:
        pass
    try:
        import modulos
        mods = modulos.listar_modulos()
    except Exception:
        mods = []
    if not mods:
        lista.append(i("Módulos", "Nenhum módulo salvo", "Coloque uma pasta em modulos/ (veja modulos/_modelo)", "/modulos"))
    lista.append(i("Módulos", "Importar do GitHub", "Baixa um repositório público para modulos/ (pede aprovação)", "/importar ", True))
    for m in mods:
        lista.append(i("Módulos", f"[{'x' if m['ativo'] else ' '}] {m['nome']} [{m['tag']}]",
                       m["descricao"] or "Liga ou desliga este módulo", "/modulo " + m["id"]))
    try:
        import conexoes
        cons = conexoes.listar_conexoes()
    except Exception:
        cons = []
    if not cons:
        lista.append(i("Conexões", "Nenhuma conexão configurada", "Crie um .py em conexoes/ (veja _modelo.py)", "/conexoes"))
    for c in cons:
        lista.append(i("Conexões", f"{c['nome']} [{c['estado']}]", c["erro"] or c["descricao"], "/conexoes " + c["nome"]))
    lista += [
        i("Status", "Modelos", "Leve e pesado em uso", "/modelos"),
        i("Status", "Internet", "Sites permitidos e atividade", "/internet"),
        i("Status", "Biblioteca", "Documentos que o Alfred estuda", "/biblioteca"),
        i("Status", "Lembretes", "Lembretes pendentes", "/lembretes"),
        i("Status", "Notas", "Anotações salvas", "/notas"),
        i("Status", "Workspace", "O que os agentes produziram", "/workspace"),
        i("Status", "Ajuda", "Todos os comandos", "/ajuda"),
    ]
    return lista


def _norm(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")


def filtrar(lista: list, texto: str) -> list:
    """Todas as palavras do filtro precisam aparecer (sem acento, sem diferença de maiúsculas)."""
    palavras = _norm(texto).split()
    return [x for x in lista if all(p in _norm(f"{x['categoria']} {x['rotulo']} {x['desc']} {x['cmd']}") for p in palavras)]


def renderizar(visiveis: list, filtro: str, sel: int, linhas: int = PAGINA, cor: bool = True) -> list:
    """Linhas de texto do seletor (testável). O item selecionado fica invertido (ANSI 7)."""
    out = ["MENU  " + ("> " + filtro if filtro else "(digite para filtrar)"), ""]
    if not visiveis:
        return out + ["  nenhuma ação encontrada", "", "setas navegam | Enter escolhe | Esc cancela"]
    ini = max(0, min(sel - linhas // 2, len(visiveis) - linhas))
    cat = None
    for k in range(ini, min(len(visiveis), ini + linhas)):
        x = visiveis[k]
        if x["categoria"] != cat:
            cat = x["categoria"]
            out.append(f"> {cat.upper()}")
        txt = f"  {x['rotulo']:<34.34} {x['cmd'].strip()}"
        out.append(f"\x1b[7m{txt}\x1b[0m" if (k == sel and cor) else (("* " + txt[2:]) if k == sel else txt))
    return out + ["", f"{sel + 1}/{len(visiveis)}  setas navegam | Enter escolhe | Esc cancela"]


def ler_tecla() -> str:
    """Uma tecla: 'cima', 'baixo', 'enter', 'esc', 'apagar' ou o caractere digitado. Windows e Linux."""
    if os.name == "nt":
        import msvcrt
        c = msvcrt.getwch()
        if c in ("\x00", "\xe0"):
            return {"H": "cima", "P": "baixo"}.get(msvcrt.getwch(), "")
        return {"\r": "enter", "\x1b": "esc", "\x08": "apagar", "\x03": "esc"}.get(c, c)
    import select
    import termios
    import tty
    fd = sys.stdin.fileno()
    antigo = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        c = sys.stdin.read(1)
        if c == "\x1b":
            if select.select([sys.stdin], [], [], 0.05)[0]:
                seq = sys.stdin.read(2)
                return {"[A": "cima", "[B": "baixo"}.get(seq, "")
            return "esc"
        return {"\n": "enter", "\r": "enter", "\x7f": "apagar", "\x08": "apagar", "\x03": "esc"}.get(c, c)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, antigo)


def _interativo() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _numerado(lista: list, entrada, saida) -> dict | None:
    """Sem terminal interativo (pipe, IDE): lista numerada; número escolhe, texto filtra, Enter vazio cancela."""
    vis = lista
    while True:
        cat = None
        for n, x in enumerate(vis, 1):
            if x["categoria"] != cat:
                cat = x["categoria"]
                saida(f"> {cat.upper()}")
            saida(f"  {n:>2}. {x['rotulo']}  ({x['cmd'].strip()})")
        r = entrada("Número, texto para filtrar ou Enter para cancelar: ").strip()
        if not r:
            return None
        if r.isdigit() and 1 <= int(r) <= len(vis):
            return vis[int(r) - 1]
        vis = filtrar(lista, r) or (saida("  nada encontrado") or lista)


def abrir(lista: list | None = None, teclas=None, saida=print, entrada=input) -> dict | None:
    """Mostra o menu e devolve o item escolhido (ou None). 'teclas' permite testar sem terminal."""
    lista = itens() if lista is None else lista
    if teclas is None and not _interativo():
        return _numerado(lista, entrada, saida)
    tecla = teclas if callable(teclas) else (lambda: next(teclas)) if teclas is not None else ler_tecla
    filtro, sel, altura = "", 0, 0
    if teclas is None and os.name == "nt":
        os.system("")  # habilita sequências ANSI no console do Windows
    while True:
        vis = filtrar(lista, filtro)
        sel = max(0, min(sel, len(vis) - 1))
        quadro = renderizar(vis, filtro, sel)
        if teclas is None:
            sys.stdout.write((f"\x1b[{altura}A" if altura else "") + "\r\x1b[J" + "\n".join(quadro) + "\n")
            sys.stdout.flush()
            altura = len(quadro)
        else:
            saida("\n".join(quadro))
        try:
            k = tecla()
        except (StopIteration, KeyboardInterrupt, EOFError):
            return None
        if k == "esc":
            return None
        if k == "enter":
            if vis:
                return vis[sel]
        elif k == "cima" and vis:
            sel = (sel - 1) % len(vis)
        elif k == "baixo" and vis:
            sel = (sel + 1) % len(vis)
        elif k == "apagar":
            filtro, sel = filtro[:-1], 0
        elif len(k) == 1 and k.isprintable():
            filtro, sel = filtro + k, 0
