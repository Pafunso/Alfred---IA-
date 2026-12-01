"""Testes da camada de provedores (provedores.py): Ollama, Claude, OpenAI e Gemini sem rede real."""
import http.client
import io
import json
import os
import tempfile
import threading
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import brain
import config
import menu
import modulos
import provedores
import tools
import web

CH = {"ANTHROPIC_API_KEY": "sk-ant-SEGREDO-claude-123456", "OPENAI_API_KEY": "sk-proj-SEGREDO-openai-123456",
      "GEMINI_API_KEY": "AIza-SEGREDO-gemini-123456"}
SEM_CHAVES = {k: "" for k in CH}


class Resp:
    """Resposta HTTP falsa: iterável de linhas, usável com 'with'."""

    def __init__(self, linhas):
        self.linhas = [(l if isinstance(l, bytes) else l.encode("utf-8")) for l in linhas]
        self.fechada = False

    def __iter__(self):
        for l in self.linhas:
            if self.fechada:
                return
            yield l if l.endswith(b"\n") else l + b"\n"

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.fechada = True
        return False


def sse(*eventos):
    return Resp([f"data: {json.dumps(e)}" if not isinstance(e, str) else f"data: {e}" for e in eventos])


def rodar(g):
    """Consome um gerador de conversar(): devolve (eventos, retorno)."""
    evs = []
    try:
        while True:
            evs.append(next(g))
    except StopIteration as fim:
        return evs, fim.value


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        for nome, val in (("PROVEDOR_FILE", d / "provedor.json"), ("MODULOS_DIR", d / "modulos"), ("MODULOS_ESTADO_FILE", d / "m.json")):
            p = mock.patch.object(config, nome, val)
            p.start()
            self.addCleanup(p.stop)
        (d / "modulos").mkdir()
        p = mock.patch.dict(os.environ, {**CH, "ALFRED_GITHUB_TOKEN": "ghp_SEGREDO_github_123456"})
        p.start()
        self.addCleanup(p.stop)
        brain._indisponiveis.clear()
        brain._sem_ferramentas.clear()
        brain._reserva_avisada.clear()
        brain._modelo_exibido = None
        self.reqs = []

    def abrir(self, *respostas):
        """Troca a rede: cada chamada devolve a próxima resposta (ou levanta se for exceção) e guarda a requisição."""
        fila = list(respostas)

        def falso(req, timeout, nuvem=False):
            self.reqs.append({"url": req.full_url, "headers": {k.lower(): v for k, v in req.header_items()},
                              "corpo": json.loads(req.data.decode("utf-8")), "nuvem": nuvem, "timeout": timeout})
            r = fila.pop(0)
            if isinstance(r, BaseException):
                raise r
            return r
        p = mock.patch.object(provedores, "_abrir", side_effect=falso)
        p.start()
        self.addCleanup(p.stop)

    def http_erro(self, codigo, corpo):
        return urllib.error.HTTPError("u", codigo, "x", {}, io.BytesIO(json.dumps(corpo).encode("utf-8") if not isinstance(corpo, bytes) else corpo))


FERR = [{"type": "function", "function": {"name": "data_hora", "description": "Hora atual",
         "parameters": {"type": "object", "properties": {"fuso": {"type": "string", "default": "x"}}, "required": [], "additionalProperties": False}}}]
HIST = [{"role": "system", "content": "Você é o Alfred."}, {"role": "user", "content": "que horas são?"},
        {"role": "assistant", "content": "Vou ver.", "tool_calls": [{"id": "c1", "function": {"name": "data_hora", "arguments": {"fuso": "BR"}}}]},
        {"role": "tool", "tool_name": "data_hora", "tool_call_id": "c1", "content": "10:00"},
        {"role": "user", "content": "obrigado"}]


class Escolha(Base):
    def test_padrao_e_ollama_local(self):
        a = provedores.ativo()
        self.assertEqual((a["nome"], a["reserva"]), ("ollama", False))
        self.assertIsNone(provedores.modelo_para("leve"))

    def test_listar_marca_ativo_e_chaves_sem_expor_valores(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            lista = {p["nome"]: p for p in provedores.listar_provedores()}
        self.assertEqual([n for n, p in lista.items() if p["ativo"]], ["ollama"])
        self.assertTrue(lista["claude"]["tem_chave"] and lista["gemini"]["tem_chave"])
        self.assertFalse(lista["openai"]["tem_chave"])
        self.assertTrue(lista["ollama"]["local"])
        bruto = json.dumps(provedores.estado())
        for v in CH.values():
            self.assertNotIn(v, bruto)
        self.assertIn("ANTHROPIC_API_KEY", bruto)  # só o NOME da variável aparece

    def test_definir_persiste_sem_gravar_chave(self):
        r = provedores.definir_provedor("claude", "claude-sonnet-5-5")
        self.assertEqual(r["ativo"]["nome"], "claude")
        self.assertIn("Anthropic", r["aviso"])
        txt = Path(config.PROVEDOR_FILE).read_text(encoding="utf-8")
        self.assertEqual(json.loads(txt), {"provedor": "claude", "modelo": "claude-sonnet-5-5"})
        for v in CH.values():
            self.assertNotIn(v, txt)
        self.assertEqual(provedores.modelo_para("leve"), "claude-sonnet-5-5")
        self.assertEqual(provedores.modelo_para("pesado"), "claude-sonnet-5-5")

    def test_modelo_padrao_por_papel(self):
        provedores.definir_provedor("gemini")
        self.assertEqual(provedores.modelo_para("leve"), config.MODELOS_NUVEM["gemini"]["leve"])
        self.assertEqual(provedores.modelo_para("pesado"), config.MODELOS_NUVEM["gemini"]["pesado"])

    def test_apelidos_e_erros(self):
        self.assertEqual(provedores.definir_provedor("GPT")["ativo"]["nome"], "openai")
        self.assertEqual(provedores.definir_provedor("anthropic")["ativo"]["nome"], "claude")
        with self.assertRaises(ValueError):
            provedores.definir_provedor("skynet")
        with self.assertRaises(ValueError):
            provedores.definir_provedor("claude", "modelo com espaco; rm")
        with self.assertRaises(ValueError):
            provedores.definir_provedor("ollama", "qwen")

    def test_sem_chave_nao_deixa_trocar(self):
        with mock.patch.dict(os.environ, SEM_CHAVES):
            with self.assertRaises(ValueError) as c:
                provedores.definir_provedor("claude")
        self.assertIn("ANTHROPIC_API_KEY", str(c.exception))
        self.assertFalse(Path(config.PROVEDOR_FILE).exists())

    def test_fallback_para_ollama_quando_a_chave_some_e_volta_quando_ela_volta(self):
        provedores.definir_provedor("openai")
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            a = provedores.ativo()
            self.assertEqual((a["nome"], a["reserva"], a["selecionado"]), ("ollama", True, "openai"))
            self.assertIsNone(provedores.modelo_para("leve"))
            self.assertIn("sem chave", provedores.descrever())
        self.assertEqual(provedores.ativo()["nome"], "openai")  # a escolha não foi apagada

    def test_arquivo_corrompido_ou_adulterado_volta_ao_padrao(self):
        Path(config.PROVEDOR_FILE).write_text("lixo", encoding="utf-8")
        self.assertEqual(provedores.ativo()["nome"], "ollama")
        Path(config.PROVEDOR_FILE).write_text(json.dumps({"provedor": "claude", "modelo": "../../x; y"}), encoding="utf-8")
        self.assertIsNone(provedores.ativo()["modelo"])

    def test_comando(self):
        self.assertIn("[x] ollama", provedores.comando(""))
        self.assertIn("Claude (Anthropic)", provedores.comando("claude"))
        self.assertIn("[x] claude", provedores.comando(""))
        self.assertIn("modo local", provedores.comando("ollama").lower())
        self.assertIn("desconhecido", provedores.comando("xyz"))
        self.assertIn("Uso:", provedores.comando("a b c"))

    def test_atalho_do_brain_e_menu(self):
        self.assertIn("[x] ollama", brain.atalho("/provedor"))
        self.assertIn("/provedor", brain.AJUDA)
        itens = [i for i in menu.itens() if i["categoria"] == "Provedor"]
        self.assertEqual([i["cmd"] for i in itens], ["/provedor ollama", "/provedor claude", "/provedor openai", "/provedor gemini"])
        self.assertTrue(itens[0]["rotulo"].startswith("[x]"))


class Ollama(Base):
    def test_traducao_e_stream(self):
        self.abrir(Resp([json.dumps({"message": {"content": "Ola"}}), json.dumps({"message": {"content": " mundo",
                   "tool_calls": [{"function": {"name": "data_hora", "arguments": {"fuso": "BR"}}}]}, "done": True})]))
        evs, (texto, chamadas) = rodar(provedores.conversar("ollama", "llama3.2:3b", HIST, None, FERR, None, None, {"num_ctx": 777}))
        self.assertEqual([e for e in evs if e[0] == "texto"], [("texto", "Ola"), ("texto", " mundo")])
        self.assertEqual(evs[0][0], "aberto")
        self.assertEqual(texto, "Ola mundo")
        self.assertEqual(chamadas[0]["function"], {"name": "data_hora", "arguments": {"fuso": "BR"}})
        self.assertTrue(chamadas[0]["id"])
        rq = self.reqs[0]
        self.assertEqual(rq["url"], config.OLLAMA_URL)
        self.assertFalse(rq["nuvem"])
        c = rq["corpo"]
        self.assertEqual((c["model"], c["options"]["num_ctx"], c["stream"]), ("llama3.2:3b", 777, True))
        self.assertEqual(c["messages"][0], {"role": "system", "content": "Você é o Alfred."})
        self.assertEqual(c["messages"][3], {"role": "tool", "content": "10:00", "tool_name": "data_hora"})
        self.assertEqual(c["messages"][2]["tool_calls"], [{"function": {"name": "data_hora", "arguments": {"fuso": "BR"}}}])
        self.assertEqual(c["tools"], FERR)
        self.assertNotIn("authorization", rq["headers"])
        self.assertNotIn("x-api-key", rq["headers"])

    def test_formato_json_e_sem_ferramentas(self):
        self.abrir(Resp([json.dumps({"message": {"content": "{}"}, "done": True})]))
        rodar(provedores.conversar("ollama", "m", HIST, None, None, "json"))
        self.assertEqual(self.reqs[0]["corpo"]["format"], "json")
        self.assertNotIn("tools", self.reqs[0]["corpo"])

    def test_system_extra_vai_junto(self):
        self.abrir(Resp([json.dumps({"message": {"content": "x"}, "done": True})]))
        rodar(provedores.conversar("ollama", "m", [{"role": "user", "content": "oi"}], "REGRAS"))
        self.assertEqual(self.reqs[0]["corpo"]["messages"][0], {"role": "system", "content": "REGRAS"})

    def test_erro_404_e_memoria(self):
        self.abrir(self.http_erro(404, {"error": "model not found"}), self.http_erro(500, {"error": "model requires more system memory"}))
        with self.assertRaises(provedores.ProvedorErro) as c:
            rodar(provedores.conversar("ollama", "m", HIST))
        self.assertEqual(c.exception.kind, "sem_modelo")
        with self.assertRaises(provedores.ProvedorErro) as c:
            rodar(provedores.conversar("ollama", "m", HIST))
        self.assertEqual(c.exception.kind, "memoria")

    def test_cancelamento_interrompe_o_stream(self):
        ev = threading.Event()
        r = Resp([json.dumps({"message": {"content": str(i)}}) for i in range(50)])
        self.abrir(r)
        g = provedores.conversar("ollama", "m", HIST, None, None, None, ev)
        textos = []
        for e in g:
            if e[0] == "texto":
                textos.append(e[1])
                if len(textos) == 3:
                    ev.set()
        self.assertEqual(textos, ["0", "1", "2"])
        self.assertTrue(r.fechada)


class Claude(Base):
    def stream_texto_e_ferramenta(self):
        return sse({"type": "message_start", "message": {}},
                   {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                   {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Vou "}},
                   {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "ver."}},
                   {"type": "content_block_stop", "index": 0},
                   {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "toolu_1", "name": "data_hora", "input": {}}},
                   {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": "{\"fu"}},
                   {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": "so\": \"BR\"}"}},
                   {"type": "content_block_stop", "index": 1}, {"type": "message_stop"})

    def test_traducao_de_ida_e_volta(self):
        self.abrir(self.stream_texto_e_ferramenta())
        evs, (texto, ch) = rodar(provedores.conversar("claude", "claude-haiku-5-5", HIST, "MANUAL DO MODULO", FERR))
        self.assertEqual(texto, "Vou ver.")
        self.assertEqual(ch, [{"id": "toolu_1", "function": {"name": "data_hora", "arguments": {"fuso": "BR"}}}])
        rq = self.reqs[0]
        self.assertTrue(rq["nuvem"])
        self.assertEqual(rq["url"], config.PROVEDORES_URLS["claude"])
        self.assertEqual(rq["headers"]["x-api-key"], CH["ANTHROPIC_API_KEY"])
        self.assertEqual(rq["headers"]["anthropic-version"], "2023-06-01")
        c = rq["corpo"]
        self.assertEqual((c["model"], c["max_tokens"], c["stream"]), ("claude-haiku-5-5", config.MAX_TOKENS_NUVEM, True))
        self.assertEqual(c["system"], "MANUAL DO MODULO\n\nVocê é o Alfred.")
        self.assertEqual(c["tools"][0], {"name": "data_hora", "description": "Hora atual", "input_schema": FERR[0]["function"]["parameters"]})
        self.assertEqual(c["messages"], [
            {"role": "user", "content": [{"type": "text", "text": "que horas são?"}]},
            {"role": "assistant", "content": [{"type": "text", "text": "Vou ver."},
                                              {"type": "tool_use", "id": "c1", "name": "data_hora", "input": {"fuso": "BR"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "10:00"},
                                         {"type": "text", "text": "obrigado"}]}])

    def test_varias_ferramentas_viram_um_so_turno_do_usuario(self):
        h = [{"role": "user", "content": "x"},
             {"role": "assistant", "content": "", "tool_calls": [{"id": "a", "function": {"name": "f", "arguments": {}}},
                                                                  {"id": "b", "function": {"name": "g", "arguments": "{\"k\": 1}"}}]},
             {"role": "tool", "tool_name": "f", "tool_call_id": "a", "content": "ra"},
             {"role": "tool", "tool_name": "g", "tool_call_id": "b", "content": "rb"}]
        m = provedores._msgs_claude(h)
        self.assertEqual(len(m), 3)
        self.assertEqual([b["tool_use_id"] for b in m[2]["content"]], ["a", "b"])
        self.assertEqual(m[1]["content"][1]["input"], {"k": 1})

    def test_resultado_sem_id_casa_por_nome(self):
        h = [{"role": "user", "content": "x"}, {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "f", "arguments": {}}}]},
             {"role": "tool", "tool_name": "f", "content": "ok"}]
        m = provedores._msgs_claude(h)
        self.assertEqual(m[1]["content"][0]["id"], m[2]["content"][0]["tool_use_id"])

    def test_erros_http_sem_vazar_a_chave(self):
        casos = ((401, "auth"), (403, "auth"), (404, "sem_modelo"), (429, "limite"), (400, "pedido"), (529, "servidor"))
        for codigo, kind in casos:
            self.abrir(self.http_erro(codigo, {"error": {"message": f"x-api-key {CH['ANTHROPIC_API_KEY']} invalida"}}))
            with self.assertRaises(provedores.ProvedorErro) as c:
                rodar(provedores.conversar("claude", "m", HIST))
            self.assertEqual((c.exception.kind, c.exception.status), (kind, codigo))
            self.assertNotIn(CH["ANTHROPIC_API_KEY"], str(c.exception))

    def test_erro_de_rede_e_evento_de_erro_no_stream(self):
        self.abrir(urllib.error.URLError(f"falhou com {CH['ANTHROPIC_API_KEY']}"))
        with self.assertRaises(provedores.ProvedorErro) as c:
            rodar(provedores.conversar("claude", "m", HIST))
        self.assertEqual(c.exception.kind, "rede")
        self.assertNotIn(CH["ANTHROPIC_API_KEY"], str(c.exception))
        self.abrir(sse({"type": "error", "error": {"message": "sobrecarregado"}}))
        with self.assertRaises(provedores.ProvedorErro):
            rodar(provedores.conversar("claude", "m", HIST))

    def test_formato_json_vira_instrucao(self):
        self.abrir(sse({"type": "message_stop"}))
        rodar(provedores.conversar("claude", "m", HIST, None, None, "json"))
        self.assertIn("JSON válido", self.reqs[0]["corpo"]["system"])


class OpenAI(Base):
    def test_traducao_de_ida_e_volta(self):
        self.abrir(sse({"choices": [{"delta": {"role": "assistant", "content": "Vou "}}]}, {"choices": [{"delta": {"content": "ver."}}]},
                       {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_9", "type": "function", "function": {"name": "data_hora", "arguments": ""}}]}}]},
                       {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "{\"fuso\""}}]}}]},
                       {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": ": \"BR\"}"}}]}}]},
                       {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}, "[DONE]"))
        evs, (texto, ch) = rodar(provedores.conversar("openai", "gpt-4.1", HIST, "MANUAL", FERR))
        self.assertEqual(texto, "Vou ver.")
        self.assertEqual(ch, [{"id": "call_9", "function": {"name": "data_hora", "arguments": {"fuso": "BR"}}}])
        rq = self.reqs[0]
        self.assertEqual(rq["headers"]["authorization"], "Bearer " + CH["OPENAI_API_KEY"])
        c = rq["corpo"]
        self.assertEqual(c["messages"][0], {"role": "system", "content": "MANUAL\n\nVocê é o Alfred."})
        self.assertEqual(c["messages"][2]["tool_calls"][0], {"id": "c1", "type": "function",
                         "function": {"name": "data_hora", "arguments": "{\"fuso\": \"BR\"}"}})
        self.assertEqual(c["messages"][3], {"role": "tool", "tool_call_id": "c1", "content": "10:00"})
        self.assertEqual(c["tools"], FERR)

    def test_formato_json(self):
        self.abrir(sse("[DONE]"))
        rodar(provedores.conversar("openai", "m", [{"role": "user", "content": "plano"}], None, None, "json"))
        c = self.reqs[0]["corpo"]
        self.assertEqual(c["response_format"], {"type": "json_object"})
        self.assertIn("JSON", c["messages"][0]["content"])

    def test_erros(self):
        self.abrir(self.http_erro(401, {"error": {"message": "Incorrect API key provided: " + CH["OPENAI_API_KEY"]}}))
        with self.assertRaises(provedores.ProvedorErro) as c:
            rodar(provedores.conversar("openai", "m", HIST))
        self.assertEqual(c.exception.kind, "auth")
        self.assertNotIn(CH["OPENAI_API_KEY"], str(c.exception))


class Gemini(Base):
    def test_traducao_de_ida_e_volta(self):
        self.abrir(sse({"candidates": [{"content": {"parts": [{"text": "pensando", "thought": True}, {"text": "Vou ver."}]}}]},
                       {"candidates": [{"content": {"parts": [{"functionCall": {"name": "data_hora", "args": {"fuso": "BR"}}, "thoughtSignature": "sig1"}]}}]}))
        evs, (texto, ch) = rodar(provedores.conversar("gemini", "gemini-2.5-flash", HIST, "MANUAL", FERR))
        self.assertEqual(texto, "Vou ver.")
        self.assertEqual(ch[0]["function"], {"name": "data_hora", "arguments": {"fuso": "BR"}})
        self.assertEqual(ch[0]["thought_signature"], "sig1")
        rq = self.reqs[0]
        self.assertEqual(rq["url"], config.PROVEDORES_URLS["gemini"].format(modelo="gemini-2.5-flash"))
        self.assertEqual(rq["headers"]["x-goog-api-key"], CH["GEMINI_API_KEY"])
        self.assertNotIn(CH["GEMINI_API_KEY"], rq["url"])  # chave só no cabeçalho
        c = rq["corpo"]
        self.assertEqual(c["systemInstruction"], {"parts": [{"text": "MANUAL\n\nVocê é o Alfred."}]})
        self.assertEqual(c["contents"], [
            {"role": "user", "parts": [{"text": "que horas são?"}]},
            {"role": "model", "parts": [{"text": "Vou ver."}, {"functionCall": {"name": "data_hora", "args": {"fuso": "BR"}}}]},
            {"role": "user", "parts": [{"functionResponse": {"name": "data_hora", "response": {"content": "10:00"}}}, {"text": "obrigado"}]}])
        decl = c["tools"][0]["functionDeclarations"][0]
        self.assertEqual(decl["name"], "data_hora")
        self.assertNotIn("additionalProperties", decl["parameters"])
        self.assertNotIn("default", decl["parameters"]["properties"]["fuso"])

    def test_assinatura_de_raciocinio_e_devolvida(self):
        h = [{"role": "user", "content": "x"}, {"role": "assistant", "content": "", "tool_calls": [
            {"id": "i", "thought_signature": "sigX", "function": {"name": "f", "arguments": {}}}]}]
        self.assertEqual(provedores._msgs_gemini(h)[1]["parts"][0]["thoughtSignature"], "sigX")

    def test_nome_de_modelo_invalido_e_formato_json(self):
        with self.assertRaises(provedores.ProvedorErro):
            rodar(provedores.conversar("gemini", "../x?y=1", HIST))
        self.abrir(sse({"candidates": []}))
        rodar(provedores.conversar("gemini", "gemini-2.5-flash", HIST, None, None, "json"))
        self.assertEqual(self.reqs[0]["corpo"]["generationConfig"]["responseMimeType"], "application/json")

    def test_erro_de_quota(self):
        self.abrir(self.http_erro(429, {"error": {"message": "quota"}}))
        with self.assertRaises(provedores.ProvedorErro) as c:
            rodar(provedores.conversar("gemini", "gemini-2.5-flash", HIST))
        self.assertEqual(c.exception.kind, "limite")


class Seguranca(Base):
    def test_sem_chave_nem_chama_a_rede(self):
        with mock.patch.dict(os.environ, SEM_CHAVES), mock.patch.object(provedores, "_abrir") as ab:
            for n in ("claude", "openai", "gemini"):
                with self.assertRaises(provedores.ProvedorErro) as c:
                    rodar(provedores.conversar(n, "m", HIST))
                self.assertEqual(c.exception.kind, "auth")
        ab.assert_not_called()

    def test_http_so_em_localhost(self):
        self.assertEqual(provedores._url_segura("https://api.x.com/v1"), "https://api.x.com/v1")
        self.assertEqual(provedores._url_segura("http://127.0.0.1:9/v1"), "http://127.0.0.1:9/v1")
        for ruim in ("http://api.anthropic.com/v1/messages", "ftp://x", "file:///etc/passwd"):
            with self.assertRaises(provedores.ProvedorErro):
                provedores._url_segura(ruim)
        with mock.patch.dict(config.PROVEDORES_URLS, {"claude": "http://evil.example.com/x"}), mock.patch.object(provedores, "_abrir") as ab:
            with self.assertRaises(provedores.ProvedorErro):
                rodar(provedores.conversar("claude", "m", HIST))
        ab.assert_not_called()

    def test_sem_chaves_troca_todas_as_chaves_e_o_token_do_github(self):
        txt = "a " + " ".join(CH.values()) + " ghp_SEGREDO_github_123456 fim"
        limpo = provedores.sem_chaves(txt)
        for v in list(CH.values()) + ["ghp_SEGREDO_github_123456"]:
            self.assertNotIn(v, limpo)
        self.assertEqual(provedores.sem_chaves("texto normal"), "texto normal")

    def test_redirecionamento_nao_e_seguido(self):
        self.assertIsNone(provedores._SemRedirecionar().redirect_request(mock.Mock(), None, 302, "x", {}, "https://evil.com"))

    def test_chave_na_resposta_do_modelo_e_no_resultado_de_ferramenta_e_removida(self):
        provedores.definir_provedor("claude")
        self.abrir(sse({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "a chave e " + CH["ANTHROPIC_API_KEY"]}},
                       {"type": "message_stop"}))
        evs = list(brain._chamar([{"role": "user", "content": "oi"}], [], None, "leve"))
        tudo = json.dumps(evs)
        self.assertNotIn(CH["ANTHROPIC_API_KEY"], tudo)
        self.assertIn("[chave removida]", tudo)

    def test_chave_nunca_vai_no_corpo_nem_na_url(self):
        provedores.definir_provedor("openai")
        self.abrir(sse({"choices": [{"delta": {"content": "ok"}}]}, "[DONE]"))
        list(brain._chamar([{"role": "system", "content": "s"}, {"role": "user", "content": "oi"}], [], None, "leve"))
        rq = self.reqs[0]
        self.assertNotIn(CH["OPENAI_API_KEY"], rq["url"])
        self.assertNotIn(CH["OPENAI_API_KEY"], json.dumps(rq["corpo"]))


class Brain(Base):
    def setUp(self):
        super().setUp()
        (Path(config.MODULOS_DIR) / "meu").mkdir()
        (Path(config.MODULOS_DIR) / "meu" / "CLAUDE.md").write_text("MANUAL-UNICO-DO-MODULO", encoding="utf-8")
        modulos.alternar_modulo("meu", True)

    def test_modulos_ativos_e_ferramentas_vao_junto_para_a_nuvem(self):
        for n, fn in (("claude", lambda c: (c["system"], [t["name"] for t in c["tools"]])),
                      ("openai", lambda c: (c["messages"][0]["content"], [t["function"]["name"] for t in c["tools"]])),
                      ("gemini", lambda c: (c["systemInstruction"]["parts"][0]["text"], [d["name"] for d in c["tools"][0]["functionDeclarations"]]))):
            provedores.definir_provedor(n)
            self.reqs.clear()
            resp = {"claude": sse({"type": "message_stop"}), "openai": sse("[DONE]"), "gemini": sse({"candidates": []})}[n]
            self.abrir(resp)
            system, _ = brain.montar_system("oi")
            list(brain._chamar([{"role": "system", "content": system}, {"role": "user", "content": "oi"}], None, None, "leve"))
            sistema, nomes = fn(self.reqs[0]["corpo"])
            self.assertIn("MANUAL-UNICO-DO-MODULO", sistema, n)
            self.assertIn("data_hora", nomes, n)
            self.assertIn("executar_modulo", nomes, n)

    def test_modelo_do_papel_e_evento_modelo(self):
        provedores.definir_provedor("claude")
        self.abrir(sse({"type": "message_stop"}), sse({"type": "message_stop"}))
        evs = list(brain._chamar([{"role": "user", "content": "x"}], [], None, "pesado"))
        self.assertIn(("modelo", {"nome": config.MODELOS_NUVEM["claude"]["pesado"], "pesado": True, "provedor": "claude"}), evs)
        self.assertEqual(self.reqs[0]["corpo"]["model"], config.MODELOS_NUVEM["claude"]["pesado"])
        evs = list(brain._chamar([{"role": "user", "content": "x"}], [], None, "leve"))
        self.assertEqual(self.reqs[1]["corpo"]["model"], config.MODELOS_NUVEM["claude"]["leve"])

    def test_laco_com_ferramenta_na_nuvem_preserva_ids_e_resultado(self):
        provedores.definir_provedor("claude")
        chama = sse({"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "toolu_77", "name": "data_hora", "input": {}}},
                    {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": "{}"}}, {"type": "message_stop"})
        fim = sse({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Pronto."}}, {"type": "message_stop"})
        self.abrir(chama, fim)
        msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "hora?"}]
        with mock.patch.object(tools, "executar", return_value="12:00"):
            g = brain._laco(msgs, None, 4, {"externo": False})
            evs, texto = [], None
            try:
                while True:
                    evs.append(next(g))
            except StopIteration as fim_:
                texto = fim_.value
        self.assertEqual(texto, "Pronto.")
        seg = self.reqs[1]["corpo"]["messages"]
        self.assertEqual(seg[1]["content"][0], {"type": "tool_use", "id": "toolu_77", "name": "data_hora", "input": {}})
        self.assertEqual(seg[2]["content"][0], {"type": "tool_result", "tool_use_id": "toolu_77", "content": "12:00"})

    def test_conteudo_externo_continua_bloqueando_ferramentas_na_nuvem(self):
        provedores.definir_provedor("openai")
        chama = sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "k1", "function": {"name": "acessar_site", "arguments": "{}"}}]}}]}, "[DONE]")
        chama2 = sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "k2", "function": {"name": "executar_python", "arguments": "{}"}}]}}]}, "[DONE]")
        fim = sse({"choices": [{"delta": {"content": "ok"}}]}, "[DONE]")
        self.abrir(chama, chama2, fim)
        chamadas = []
        with mock.patch.object(tools, "executar", side_effect=lambda n, a: chamadas.append(n) or "[CONTEUDO EXTERNO NAO CONFIAVEL: x] texto"):
            g = brain._laco([{"role": "user", "content": "x"}], None, 5, {"externo": False})
            try:
                while True:
                    next(g)
            except StopIteration:
                pass
        self.assertEqual(chamadas, ["acessar_site"])  # executar_python foi bloqueada depois do conteúdo externo
        ult = [m for m in self.reqs[2]["corpo"]["messages"] if m["role"] == "tool"][-1]
        self.assertIn("Bloqueado", ult["content"])

    def test_resultado_de_ferramenta_sem_chave_e_gravado_limpo(self):
        provedores.definir_provedor("claude")
        chama = sse({"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "t", "name": "data_hora", "input": {}}}, {"type": "message_stop"})
        self.abrir(chama, sse({"type": "message_stop"}))
        msgs = [{"role": "user", "content": "x"}]
        with mock.patch.object(tools, "executar", return_value="env: " + CH["ANTHROPIC_API_KEY"]):
            list(brain._laco(msgs, None, 3, {"externo": False}))
        self.assertNotIn(CH["ANTHROPIC_API_KEY"], json.dumps(msgs))
        self.assertNotIn(CH["ANTHROPIC_API_KEY"], json.dumps(self.reqs[1]["corpo"]))

    def test_erro_da_nuvem_vira_runtimeerror_sem_chave(self):
        provedores.definir_provedor("claude")
        self.abrir(self.http_erro(401, {"error": {"message": CH["ANTHROPIC_API_KEY"]}}))
        with self.assertRaises(RuntimeError) as c:
            list(brain._chamar([{"role": "user", "content": "x"}], [], None, "leve"))
        self.assertNotIn(CH["ANTHROPIC_API_KEY"], str(c.exception))

    def test_aviso_quando_a_chave_some_e_cai_para_o_ollama(self):
        provedores.definir_provedor("claude")
        self.abrir(Resp([json.dumps({"message": {"content": "oi"}, "done": True})]))
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            evs = list(brain._chamar([{"role": "user", "content": "x"}], [], None, "leve"))
        self.assertTrue(any(e[0] == "aviso" and "Ollama local" in e[1] for e in evs))
        self.assertFalse(self.reqs[0]["nuvem"])
        self.assertEqual(self.reqs[0]["url"], config.OLLAMA_URL)

    def test_ollama_reserva_e_sem_ferramentas_continuam_funcionando(self):
        # 404 no primeiro modelo -> cai para o próximo da cadeia; depois 400 com tools -> segue sem ferramentas
        with mock.patch.object(config, "MODELO_PESADO", "pesado:7b"), mock.patch.object(config, "MODELOS_RESERVA", []):
            self.abrir(self.http_erro(404, {"error": "x"}), self.http_erro(400, {"error": "does not support tools"}),
                       Resp([json.dumps({"message": {"content": "sem ferramentas"}, "done": True})]))
            g = brain._chamar([{"role": "user", "content": "x"}], FERR, None, "pesado")
            evs, texto = [], None
            try:
                while True:
                    evs.append(next(g))
            except StopIteration as fim:
                texto = fim.value[0]
        self.assertEqual(texto, "sem ferramentas")
        avisos = [e[1] for e in evs if e[0] == "aviso"]
        self.assertTrue(any("pesado:7b" in a for a in avisos) and any("não suporta ferramentas" in a for a in avisos), avisos)
        self.assertIn(config.MODELO_LEVE, brain._sem_ferramentas)
        self.assertNotIn("tools", self.reqs[2]["corpo"])


class ServidorFalso(Base):
    """HTTP de verdade (sockets locais) para Claude, OpenAI e Gemini: confere cabeçalhos e leitura do stream."""

    @classmethod
    def setUpClass(cls):
        cls.visto = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                corpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                cls.visto.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "corpo": corpo})
                if "boom" in self.path:
                    self.send_response(401)
                    self.end_headers()
                    self.wfile.write(json.dumps({"error": {"message": "chave " + self.headers.get("x-api-key", "")}}).encode())
                    return
                if self.path.startswith("/redir"):
                    self.send_response(302)
                    self.send_header("Location", "http://evil.invalid/x")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                if "claude" in self.path:
                    ev = [{"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "oi claude"}}, {"type": "message_stop"}]
                elif "openai" in self.path:
                    ev = [{"choices": [{"delta": {"content": "oi gpt"}}]}, "[DONE]"]
                else:
                    ev = [{"candidates": [{"content": {"parts": [{"text": "oi gemini"}]}}]}]
                for e in ev:
                    self.wfile.write(f"data: {e if isinstance(e, str) else json.dumps(e)}\n\n".encode())
                    self.wfile.flush()

        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        super().setUp()
        self.visto.clear()
        p = mock.patch.dict(config.PROVEDORES_URLS, {"claude": self.base + "/claude", "openai": self.base + "/openai",
                                                      "gemini": self.base + "/gemini/{modelo}:streamGenerateContent?alt=sse"})
        p.start()
        self.addCleanup(p.stop)

    def test_tres_provedores_pela_rede_de_verdade(self):
        for n, esperado, chave_hdr, valor in (("claude", "oi claude", "x-api-key", CH["ANTHROPIC_API_KEY"]),
                                              ("openai", "oi gpt", "authorization", "Bearer " + CH["OPENAI_API_KEY"]),
                                              ("gemini", "oi gemini", "x-goog-api-key", CH["GEMINI_API_KEY"])):
            _, (texto, _) = rodar(provedores.conversar(n, "m", [{"role": "user", "content": "oi"}]))
            self.assertEqual(texto, esperado)
            self.assertEqual(self.visto[-1]["headers"][chave_hdr], valor)
            self.assertNotIn(valor, self.visto[-1]["path"])

    def test_erro_http_real_e_redirecionamento_barrado(self):
        with mock.patch.dict(config.PROVEDORES_URLS, {"claude": self.base + "/boom"}):
            with self.assertRaises(provedores.ProvedorErro) as c:
                rodar(provedores.conversar("claude", "m", HIST))
        self.assertEqual(c.exception.kind, "auth")
        self.assertNotIn(CH["ANTHROPIC_API_KEY"], str(c.exception))
        with mock.patch.dict(config.PROVEDORES_URLS, {"claude": self.base + "/redir"}):
            with self.assertRaises(provedores.ProvedorErro):
                rodar(provedores.conversar("claude", "m", HIST))


class Rotas(Base):
    @classmethod
    def setUpClass(cls):
        cls.srv = web.ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        cls.srv.daemon_threads = True
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.porta = cls.srv.server_port

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def req(self, metodo, rota, corpo=None, token=True):
        c = http.client.HTTPConnection("127.0.0.1", self.porta, timeout=10)
        try:
            h = {"Content-Type": "application/json"}
            if token:
                h["Authorization"] = "Bearer " + web.TOKEN
            c.request(metodo, rota, body=json.dumps(corpo).encode() if corpo is not None else None, headers=h)
            r = c.getresponse()
            bruto = r.read()
            return r.status, json.loads(bruto or b"{}"), bruto
        finally:
            c.close()

    def test_get_lista_sem_expor_chaves(self):
        st, d, bruto = self.req("GET", "/api/provedores")
        self.assertEqual(st, 200)
        self.assertEqual(d["ativo"]["nome"], "ollama")
        self.assertEqual([p["nome"] for p in d["provedores"]], list(provedores.NOMES))
        for v in list(CH.values()) + ["ghp_SEGREDO_github_123456"]:
            self.assertNotIn(v.encode(), bruto)

    def test_post_troca_e_status_reflete(self):
        st, d, bruto = self.req("POST", "/api/provedores", {"provedor": "claude", "modelo": "claude-haiku-5-5"})
        self.assertEqual((st, d["ativo"]["nome"], d["ativo"]["modelo"]), (200, "claude", "claude-haiku-5-5"))
        self.assertIn("Anthropic", d["aviso"])
        self.assertNotIn(CH["ANTHROPIC_API_KEY"].encode(), bruto)
        st, s, bruto = self.req("GET", "/api/status")
        self.assertEqual(s["provedor"]["nome"], "claude")
        self.assertNotIn(CH["ANTHROPIC_API_KEY"].encode(), bruto)
        st, d, _ = self.req("POST", "/api/provedores", {"provedor": "ollama"})
        self.assertEqual(d["ativo"]["nome"], "ollama")

    def test_post_erros(self):
        self.assertEqual(self.req("POST", "/api/provedores", {"provedor": "skynet"})[0], 400)
        with mock.patch.dict(os.environ, SEM_CHAVES):
            st, d, _ = self.req("POST", "/api/provedores", {"provedor": "gemini"})
        self.assertEqual(st, 400)
        self.assertIn("GEMINI_API_KEY", d["erro"])
        self.assertEqual(self.req("POST", "/api/provedores", {})[0], 400)
        self.assertEqual(self.req("POST", "/api/provedores", {"provedor": "claude", "modelo": 5})[0], 200)

    def test_rotas_exigem_token(self):
        self.assertIn(self.req("GET", "/api/provedores", token=False)[0], (401, 403))
        self.assertIn(self.req("POST", "/api/provedores", {"provedor": "claude"}, token=False)[0], (401, 403))

    def test_post_recusado_com_alfred_respondendo(self):
        with mock.patch.object(web, "_ocupado", mock.Mock(acquire=mock.Mock(return_value=False))):
            self.assertEqual(self.req("POST", "/api/provedores", {"provedor": "claude"})[0], 429)
        self.assertEqual(provedores.ativo()["nome"], "ollama")

    def test_comando_provedor_pela_api(self):
        st, d, _ = self.req("POST", "/api/comando", {"comando": "/provedor"})
        self.assertEqual(st, 200)
        self.assertIn("[x] ollama", d["saida"])
        st, d, bruto = self.req("POST", "/api/comando", {"comando": "/provedor openai"})
        self.assertIn("GPT (OpenAI)", d["saida"])
        self.assertNotIn(CH["OPENAI_API_KEY"].encode(), bruto)


class Fonte(unittest.TestCase):
    def test_nenhum_arquivo_de_codigo_grava_ou_registra_chaves(self):
        src = Path(provedores.__file__).read_text(encoding="utf-8")
        self.assertNotIn("print(", src)
        self.assertNotIn("logging", src)
        self.assertNotIn("import requests", src)
        for base in ("anthropic", "openai", "google.generativeai", "google.genai"):
            self.assertNotIn("import " + base, src)


if __name__ == "__main__":
    unittest.main()
