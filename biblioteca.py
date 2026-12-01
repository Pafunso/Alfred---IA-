"""Biblioteca do Alfred: guarda documentos e encontra os trechos mais relevantes.

100% local e sem dependências obrigatórias: a busca usa BM25 (ranking por palavras, com
tratamento de acentos, plural e palavras comuns do português). PDFs precisam do pypdf
(pip install pypdf) ou do programa pdftotext; os demais formatos funcionam só com o Python.
"""
import hashlib
import html.parser
import io
import json
import math
import re
import shutil
import subprocess
import threading
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import config

DIR = config.BIBLIOTECA_DIR
ARQUIVOS = DIR / "arquivos"  # originais
TRECHOS = DIR / "trechos"  # texto extraído e dividido
INDICE = DIR / "indice.json"

EXT_TEXTO = {
    ".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json", ".log", ".xml", ".tex", ".srt",
    ".py", ".js", ".ts", ".jsx", ".tsx", ".java", ".c", ".cpp", ".h", ".cs", ".go", ".rs", ".rb",
    ".php", ".sql", ".yml", ".yaml", ".ini", ".toml", ".css",
}
EXT_HTML = {".html", ".htm", ".xhtml"}

ALVO, MAXP, JANELA, SOBRE = 900, 1200, 1000, 150  # tamanhos de trecho (caracteres)
PAGINA = 2600  # tamanho de cada "parte" lida por ler_documento
K1, B = 1.5, 0.75


class BibliotecaErro(Exception):
    """Erro que pode ser mostrado ao usuário."""


# ---------- texto: normalização e palavras ----------
_STOP = set("""
a o as os um uma uns umas de do da dos das em no na nos nas por para pra com sem sobre entre ate ao aos
e ou mas que se como qual quais quem quando onde porque isso isto esse essa esses essas este esta estes
estas aquele aquela ele ela eles elas eu tu voce voces nos me te lhe meu minha meus minhas seu sua seus
suas teu tua ser sao foi era eram sera esta estao estava ha tem tinha tinham ter vai vou pode podem
mais menos muito muita muitos muitas ja nao sim tambem so apenas cada todo toda todos todas outro outra
outros outras alem pelo pela pelos pelas num numa dele dela deles delas desse dessa nesse nessa disso
nisso aqui ali la entao assim tal qualquer fazer faz fez quero gostaria favor foram sido
""".split())
_STOP_CONSULTA = set("""
documento documentos arquivo arquivos pdf texto livro biblioteca resuma resumo resumir explique explicar
fale falar diga dizer conte mostre mostrar procure procurar busque buscar achar ache pergunta resposta
""".split())


def _ascii(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower()


def _stem(w: str) -> str:
    """Radical bem simples (plural, feminino, -mente) para 'casa/casas' casarem."""
    if len(w) <= 3 or w.isdigit():
        return w
    if w.endswith("mente") and len(w) > 8:
        w = w[:-5]
    for suf, rep in (("oes", "ao"), ("aes", "ao"), ("ais", "al"), ("eis", "el")):
        if w.endswith(suf):
            w = w[: -len(suf)] + rep
            break
    else:
        if w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
    if len(w) >= 5 and w[-1] in "aoe":
        w = w[:-1]
    return w


def tokens(texto: str, consulta: bool = False) -> list:
    saida = []
    for w in re.findall(r"[a-z0-9]+", _ascii(texto)):
        if w in _STOP or (consulta and w in _STOP_CONSULTA):
            continue
        saida.append(_stem(w))
    return saida


def _nome_simples(s: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", _ascii(s)))


def _nome_seguro(nome: str) -> str:
    base = Path((nome or "").replace("\\", "/")).name
    base = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", base).strip(" .")[:100]
    return base or "arquivo"


# ---------- extração de texto (cada função devolve [(rotulo, texto), ...]) ----------
def _decodificar(dados: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return dados.decode(enc)
        except UnicodeDecodeError:
            pass
    return dados.decode("cp1252", errors="replace")


class _HTMLTexto(html.parser.HTMLParser):
    BLOCOS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section",
              "article", "table", "blockquote", "pre"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.partes, self._ignorar = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self._ignorar += 1
        elif tag in self.BLOCOS:
            self.partes.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head"):
            self._ignorar = max(0, self._ignorar - 1)
        elif tag in self.BLOCOS:
            self.partes.append("\n")

    def handle_data(self, dado):
        if not self._ignorar:
            self.partes.append(dado)


def _html_para_texto(s: str) -> str:
    p = _HTMLTexto()
    p.feed(s)
    return "".join(p.partes)


def _abrir_zip(dados: bytes) -> zipfile.ZipFile:
    try:
        z = zipfile.ZipFile(io.BytesIO(dados))
    except zipfile.BadZipFile:
        raise BibliotecaErro("O arquivo está corrompido ou não é do formato esperado.")
    if sum(i.file_size for i in z.infolist()) > 300 * 1024 * 1024:
        raise BibliotecaErro("Arquivo descompactado grande demais.")
    return z


def _docx(dados: bytes):
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with _abrir_zip(dados) as z:
        try:
            raiz = ET.fromstring(z.read("word/document.xml"))
        except (KeyError, ET.ParseError):
            raise BibliotecaErro("Não consegui ler esse Word (.docx).")
    paragrafos = ["".join(t.text or "" for t in p.iter(w + "t")) for p in raiz.iter(w + "p")]
    return [(None, "\n\n".join(p for p in paragrafos if p.strip()))]


def _pptx(dados: bytes):
    a = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    secoes = []
    with _abrir_zip(dados) as z:
        slides = sorted(
            (n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
            key=lambda n: int(re.findall(r"\d+", n)[-1]),
        )
        for n in slides:
            try:
                raiz = ET.fromstring(z.read(n))
            except ET.ParseError:
                continue
            paragrafos = ["".join(t.text or "" for t in p.iter(a + "t")) for p in raiz.iter(a + "p")]
            texto = "\n\n".join(p for p in paragrafos if p.strip())
            if texto:
                secoes.append((f"slide {int(re.findall(r'\d+', n)[-1])}", texto))
    return secoes


def _epub(dados: bytes):
    secoes = []
    with _abrir_zip(dados) as z:
        nomes = sorted(n for n in z.namelist() if n.lower().endswith((".xhtml", ".html", ".htm")))
        for i, n in enumerate(nomes, 1):
            texto = _html_para_texto(_decodificar(z.read(n)))
            if texto.strip():
                secoes.append((f"cap. {i}", texto))
    return secoes


def suporta_pdf() -> bool:
    try:
        import pypdf  # noqa: F401
        return True
    except ImportError:
        return shutil.which("pdftotext") is not None


def _pdf(dados: bytes):
    try:
        from pypdf import PdfReader
    except ImportError:
        PdfReader = None

    secoes = []
    if PdfReader:
        try:
            leitor = PdfReader(io.BytesIO(dados))
            if leitor.is_encrypted and not leitor.decrypt(""):
                raise BibliotecaErro("Esse PDF é protegido por senha.")
            for i, pag in enumerate(leitor.pages, 1):
                t = (pag.extract_text() or "").strip()
                if t:
                    secoes.append((f"p. {i}", t))
        except BibliotecaErro:
            raise
        except Exception as e:
            raise BibliotecaErro(f"Não consegui ler esse PDF ({type(e).__name__}).")
    elif shutil.which("pdftotext"):
        try:
            r = subprocess.run(["pdftotext", "-enc", "UTF-8", "-", "-"], input=dados,
                               capture_output=True, timeout=180)
        except (subprocess.TimeoutExpired, OSError):
            raise BibliotecaErro("Demorei demais para ler esse PDF.")
        for i, t in enumerate(r.stdout.decode("utf-8", "replace").split("\f"), 1):
            if t.strip():
                secoes.append((f"p. {i}", t.strip()))
    else:
        raise BibliotecaErro("Para ler PDFs, instale o leitor: pip install pypdf")
    if not secoes:
        raise BibliotecaErro("Esse PDF parece ser escaneado (só imagens), sem texto para ler.")
    return secoes


def extrair(nome: str, dados: bytes):
    """Retorna (tipo, secoes) para o arquivo, ou levanta BibliotecaErro."""
    ext = Path(nome).suffix.lower()
    if ext == ".pdf":
        return "pdf", _pdf(dados)
    if ext == ".docx":
        return "docx", _docx(dados)
    if ext == ".pptx":
        return "pptx", _pptx(dados)
    if ext == ".epub":
        return "epub", _epub(dados)
    if ext in EXT_HTML:
        return "html", [(None, _html_para_texto(_decodificar(dados)))]
    if ext in EXT_TEXTO or (b"\x00" not in dados[:4096] and ext not in (".doc", ".xls", ".xlsx", ".ppt")):
        return (ext.lstrip(".") or "txt"), [(None, _decodificar(dados))]
    raise BibliotecaErro(
        f"Formato '{ext or 'desconhecido'}' ainda não é suportado. "
        "Converta para PDF, DOCX ou TXT."
    )


# ---------- divisão em trechos ----------
def _janelas(p: str):
    i = 0
    while i < len(p):
        fim = min(len(p), i + JANELA)
        if fim < len(p):
            corte = p.rfind(" ", i + int(JANELA * 0.6), fim)
            if corte > i:
                fim = corte
        yield p[i:fim].strip()
        if fim >= len(p):
            break
        i = max(fim - SOBRE, i + 1)


def _paragrafos(texto: str):
    texto = texto.replace("\r\n", "\n").replace("\r", "\n")
    for p in re.split(r"\n\s*\n", texto):
        p = re.sub(r"[ \t]+", " ", p).strip()
        if not p:
            continue
        if len(p) <= MAXP:
            yield p
        else:
            yield from (j for j in _janelas(p) if j)


def _trechar(secoes):
    """Junta parágrafos em trechos de ~900 caracteres. Retorna (trechos, truncado)."""
    trechos, total = [], 0
    for rotulo, texto in secoes:
        atual, tam = [], 0
        for p in _paragrafos(texto):
            if atual and tam + len(p) > ALVO:
                t = "\n\n".join(atual)
                if len(t) >= 20:
                    trechos.append({"t": t, "r": rotulo})
                    total += len(t)
                atual, tam = [], 0
            atual.append(p)
            tam += len(p) + 2
            if total > config.MAX_CARACTERES_DOC:
                return trechos, True
        t = "\n\n".join(atual)
        if len(t) >= 20:
            trechos.append({"t": t, "r": rotulo})
            total += len(t)
    return trechos, False


# ---------- a biblioteca ----------
class Biblioteca:
    def __init__(self):
        self._lock = threading.RLock()
        self._pronto = False
        self._zerar()

    def _zerar(self):
        self._docs = {}  # id -> metadados
        self._trechos = []  # (doc_id, rotulo, texto, n_palavras)
        self._post = defaultdict(list)  # palavra -> [(indice_trecho, frequencia)]
        self._faixa = {}  # id -> (primeiro, depois_do_ultimo)
        self._tam_total = 0

    def _garantir(self):
        with self._lock:
            if self._pronto:
                return
            for d in (ARQUIVOS, TRECHOS):
                d.mkdir(parents=True, exist_ok=True)
            try:
                indice = json.loads(INDICE.read_text(encoding="utf-8")) if INDICE.exists() else []
            except (json.JSONDecodeError, OSError):
                indice = []
            self._zerar()
            for meta in indice:
                lista = self._ler_trechos(meta.get("id", ""))
                if lista is not None:
                    self._indexar(meta, lista)
            self._pronto = True

    @staticmethod
    def _ler_trechos(doc_id: str):
        try:
            return json.loads((TRECHOS / f"{doc_id}.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def _indexar(self, meta: dict, lista: list):
        ini = len(self._trechos)
        for item in lista:
            idx = len(self._trechos)
            toks = tokens(item["t"])
            self._trechos.append((meta["id"], item.get("r"), item["t"], len(toks)))
            self._tam_total += len(toks)
            for termo, tf in Counter(toks).items():
                self._post[termo].append((idx, tf))
        self._faixa[meta["id"]] = (ini, len(self._trechos))
        self._docs[meta["id"]] = meta

    def _salvar_indice(self):
        tmp = INDICE.with_suffix(".tmp")
        tmp.write_text(json.dumps(list(self._docs.values()), ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(INDICE)

    # ---- adicionar / remover ----
    def adicionar_arquivo(self, nome: str, dados: bytes):
        """Retorna (metadados, novo). novo=False se o mesmo conteúdo já estava na biblioteca."""
        nome = _nome_seguro(nome)
        if not dados:
            raise BibliotecaErro("Arquivo vazio.")
        doc_id = hashlib.sha1(dados).hexdigest()[:10]
        with self._lock:
            self._garantir()
            if doc_id in self._docs:
                return self._docs[doc_id], False

        tipo, secoes = extrair(nome, dados)  # parte lenta: fora do lock
        trechos, truncado = _trechar(secoes)
        if not trechos:
            raise BibliotecaErro("Não encontrei texto nesse arquivo.")
        meta = {
            "id": doc_id, "nome": nome, "tipo": tipo, "bytes": len(dados),
            "caracteres": sum(len(t["t"]) for t in trechos), "trechos": len(trechos),
            "adicionado": datetime.now().isoformat(timespec="seconds"),
            "origem": "arquivo", "truncado": truncado,
        }
        with self._lock:
            if doc_id in self._docs:
                return self._docs[doc_id], False
            (ARQUIVOS / f"{doc_id}_{nome}").write_bytes(dados)
            (TRECHOS / f"{doc_id}.json").write_text(json.dumps(trechos, ensure_ascii=False), encoding="utf-8")
            self._indexar(meta, trechos)
            self._salvar_indice()
        return meta, True

    def adicionar_texto(self, titulo: str, texto: str):
        texto = (texto or "").strip()
        if len(texto) < 10:
            raise BibliotecaErro("Escreva um pouco mais de texto.")
        titulo = _nome_seguro(titulo or f"Nota {datetime.now():%d-%m-%Y %H-%M}")
        if not Path(titulo).suffix:
            titulo += ".md"
        meta, novo = self.adicionar_arquivo(titulo, texto.encode("utf-8"))
        if novo:
            with self._lock:
                meta["origem"] = "texto"
                self._salvar_indice()
        return meta, novo

    def remover(self, doc_id: str) -> bool:
        with self._lock:
            self._garantir()
            if doc_id not in self._docs:
                return False
            for p in ARQUIVOS.glob(f"{doc_id}_*"):
                p.unlink(missing_ok=True)
            (TRECHOS / f"{doc_id}.json").unlink(missing_ok=True)
            del self._docs[doc_id]
            self._salvar_indice()
            restantes = list(self._docs.values())
            self._zerar()
            for m in restantes:
                lista = self._ler_trechos(m["id"])
                if lista is not None:
                    self._indexar(m, lista)
            return True

    # ---- consulta ----
    def listar(self) -> list:
        with self._lock:
            self._garantir()
            return list(self._docs.values())[::-1]

    def resumo(self) -> dict:
        with self._lock:
            self._garantir()
            return {
                "documentos": len(self._docs),
                "trechos": len(self._trechos),
                "caracteres": sum(d.get("caracteres", 0) for d in self._docs.values()),
            }

    def buscar(self, consulta: str, k: int = 4, estrito: bool = True) -> list:
        """Trechos mais relevantes. estrito=True exige que boa parte das palavras da pergunta apareça."""
        with self._lock:
            self._garantir()
            n_trechos = len(self._trechos)
            if not n_trechos:
                return []
            todos = set(tokens(consulta))
            termos = list(dict.fromkeys(tokens(consulta, consulta=True)))
            scores, acertos = defaultdict(float), defaultdict(int)
            media = (self._tam_total / n_trechos) or 1
            for termo in termos:
                lista = self._post.get(termo)
                if not lista:
                    continue
                df = len(lista)
                idf = math.log(1 + (n_trechos - df + 0.5) / (df + 0.5))
                for idx, tf in lista:
                    dl = self._trechos[idx][3]
                    scores[idx] += idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * dl / media))
                    acertos[idx] += 1

            minimo = max(1, math.ceil(0.4 * len(termos))) if estrito else 1
            cand = sorted(((s, i) for i, s in scores.items() if acertos[i] >= minimo), reverse=True)
            if cand and estrito:
                corte = 0.4 * cand[0][0]
                cand = [c for c in cand if c[0] >= corte]
            escolhidos = [i for _, i in cand[:k]]

            # Se a pergunta cita o nome de um documento, garante trechos dele
            for doc_id, meta in self._docs.items():
                nome_t = set(tokens(Path(meta["nome"]).stem))
                if nome_t and nome_t <= todos:
                    ini, fim = self._faixa[doc_id]
                    if sum(1 for i in escolhidos if ini <= i < fim) < 2:
                        extras = sorted((i for i in range(ini, fim) if i in scores), key=lambda i: -scores[i])[:2]
                        extras = extras or list(range(ini, min(fim, ini + 2)))
                        escolhidos += [i for i in extras if i not in escolhidos]

            saida = []
            for i in escolhidos:
                doc_id, rotulo, texto, _ = self._trechos[i]
                saida.append({"doc_id": doc_id, "nome": self._docs[doc_id]["nome"], "rotulo": rotulo,
                              "texto": texto, "score": round(scores.get(i, 0.0), 2)})
            return saida

    def contexto_para(self, consulta: str):
        """Texto pronto para o prompt + lista de fontes. Vazio se nada for relevante."""
        res = self.buscar(consulta, k=config.BIB_TRECHOS_CONTEXTO, estrito=True)
        partes, fontes, usado = [], [], 0
        for r in res:
            rot = f", {r['rotulo']}" if r["rotulo"] else ""
            bloco = f"[{r['nome']}{rot}]\n{r['texto']}"
            if partes and usado + len(bloco) > config.BIB_MAX_CHARS_CONTEXTO:
                break
            partes.append(bloco)
            usado += len(bloco)
            fonte = f"{r['nome']} ({r['rotulo']})" if r["rotulo"] else r["nome"]
            if fonte not in fontes:
                fontes.append(fonte)
        return "\n\n".join(partes), fontes

    def achar_doc(self, nome: str):
        with self._lock:
            self._garantir()
            alvo = _nome_simples(nome)
            if not alvo:
                return None
            parciais = []
            for m in self._docs.values():
                completo, sem_ext = _nome_simples(m["nome"]), _nome_simples(Path(m["nome"]).stem)
                if alvo in (completo, sem_ext):
                    return m
                if alvo in completo:
                    parciais.append(m)
            if parciais:
                return parciais[-1]
            alvo_t = set(tokens(nome))
            for m in reversed(list(self._docs.values())):
                if alvo_t and alvo_t <= set(tokens(m["nome"])):
                    return m
            return None

    def ler_parte(self, meta: dict, parte: int = 1):
        """Lê o documento em partes de ~2600 caracteres. Retorna (texto, parte, total_de_partes)."""
        with self._lock:
            ini, fim = self._faixa[meta["id"]]
            paginas, atual, tam, ultimo = [], [], 0, object()
            for i in range(ini, fim):
                _, rotulo, texto, _ = self._trechos[i]
                bloco = texto if rotulo == ultimo or not rotulo else f"[{rotulo}]\n{texto}"
                ultimo = rotulo
                if atual and tam + len(bloco) > PAGINA:
                    paginas.append("\n\n".join(atual))
                    atual, tam = [], 0
                atual.append(bloco)
                tam += len(bloco) + 2
            if atual:
                paginas.append("\n\n".join(atual))
            parte = min(max(1, parte), len(paginas) or 1)
            return (paginas[parte - 1] if paginas else ""), parte, len(paginas)


lib = Biblioteca()
