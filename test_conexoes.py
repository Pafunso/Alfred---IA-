"""Testes da arquitetura de conexões (conexoes/). Usa uma pasta temporária; nenhum serviço externo.
Rodar: python -m unittest test_conexoes"""
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

import aprovacao
import brain
import conexoes
import menu
import tools

BOA = '''
nome = "{nome}"
descricao = "Conexão de teste {nome}"
def ativo(): return {ativo}
def _ler(limite=3): return "lido " + str(limite)
def _gravar(titulo, texto=""): return "gravado " + titulo
def ferramentas():
    return [
        {{"nome": "ler", "descricao": "Lê", "funcao": _ler, "parametros": {{"limite": {{"type": "integer"}}}},
          "obrigatorios": [], "requer_aprovacao": False}},
        {{"nome": "gravar", "descricao": "Grava", "funcao": _gravar,
          "parametros": {{"titulo": {{"type": "string"}}, "texto": {{"type": "string"}}}}, "obrigatorios": ["titulo"],
          "requer_aprovacao": True, "resumo_aprovacao": lambda a: "RESUMO " + a.get("titulo", "")}},
    ]
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        p = mock.patch.object(conexoes, "PASTA", self.dir)
        p.start()
        self.addCleanup(p.stop)
        conexoes._cache.update(sig=None, itens=[])
        self.addCleanup(lambda: conexoes._cache.update(sig=None, itens=[]))
        self.addCleanup(tools.sincronizar_conexoes)  # restaura FERRAMENTAS/SCHEMAS ao estado da pasta real

    def escrever(self, arq, codigo=None, **kw):
        (self.dir / f"{arq}.py").write_text(codigo if codigo is not None else BOA.format(nome=kw.get("nome", arq), ativo=kw.get("ativo", True)),
                                             encoding="utf-8")

    def estados(self):
        return {c["nome"]: c["estado"] for c in conexoes.listar_conexoes()}


class Descoberta(Base):
    def test_pasta_vazia(self):
        self.assertEqual(conexoes.listar_conexoes(), [])
        self.assertEqual(conexoes.ferramentas_ativas(), ({}, []))
        self.assertIn("Nenhuma conexão configurada", conexoes.descrever())

    def test_descobre_arquivos_e_ignora_underscore_e_outros(self):
        self.escrever("agenda")
        self.escrever("notas")
        self.escrever("_rascunho", "raise RuntimeError('nao deveria ser importado')")
        (self.dir / "leiame.txt").write_text("x")
        self.assertEqual(self.estados(), {"agenda": "ativa", "notas": "ativa"})
        funcs, schemas = conexoes.ferramentas_ativas()
        self.assertEqual(sorted(funcs), ["agenda_gravar", "agenda_ler", "notas_gravar", "notas_ler"])
        self.assertEqual(sorted(s["function"]["name"] for s in schemas), sorted(funcs))

    def test_novo_arquivo_aparece_sem_reiniciar_e_remocao_some(self):
        self.escrever("a")
        self.assertEqual(list(self.estados()), ["a"])
        self.escrever("b")
        self.assertEqual(sorted(self.estados()), ["a", "b"])
        (self.dir / "a.py").unlink()
        self.assertEqual(list(self.estados()), ["b"])

    def test_arquivo_editado_e_recarregado(self):
        self.escrever("a", ativo=False)
        self.assertEqual(self.estados(), {"a": "inativa"})
        self.escrever("a", ativo=True)
        (self.dir / "a.py").touch()
        self.assertEqual(self.estados(), {"a": "ativa"})

    def test_schema_tem_prefixo_e_avisa_sobre_aprovacao(self):
        self.escrever("agenda")
        _, schemas = conexoes.ferramentas_ativas()
        por = {s["function"]["name"]: s["function"] for s in schemas}
        self.assertNotIn("aprovar", por["agenda_ler"]["description"])
        self.assertIn("aprovar", por["agenda_gravar"]["description"])
        self.assertEqual(por["agenda_gravar"]["parameters"]["required"], ["titulo"])

    def test_modelo_real_e_ignorado(self):
        self.assertTrue((Path(conexoes.__file__).parent / "_modelo.py").exists())
        with mock.patch.object(conexoes, "PASTA", Path(conexoes.__file__).parent):
            conexoes._cache.update(sig=None, itens=[])
            self.assertNotIn("exemplo", [c["nome"] for c in conexoes.listar_conexoes()])


class IsolamentoDeErros(Base):
    def test_nenhum_erro_derruba_o_carregamento(self):
        self.escrever("boa")
        self.escrever("sintaxe", "def (:")
        self.escrever("explode", "raise RuntimeError('falha no import')")
        self.escrever("sai", "import sys\nsys.exit(3)")
        self.escrever("semnome", "descricao = 'x'\ndef ativo(): return True\ndef ferramentas(): return []")
        self.escrever("nomeruim", BOA.format(nome="Nome Ruim!", ativo=True))
        self.escrever("semfuncao", "nome = 'x'\ndescricao = 'd'\nativo = True\ndef ferramentas(): return []")
        est = self.estados()
        self.assertEqual(est["boa"], "ativa")
        for k in ("sintaxe", "explode", "sai", "semnome", "nomeruim", "semfuncao"):
            self.assertEqual(est[k], "erro", k)
        erros = {c["nome"]: c["erro"] for c in conexoes.listar_conexoes()}
        self.assertIn("RuntimeError", erros["explode"])
        self.assertIn("SystemExit", erros["sai"])
        self.assertIn("'nome'", erros["semnome"])
        self.assertEqual(sorted(conexoes.ferramentas_ativas()[0]), ["boa_gravar", "boa_ler"])

    def test_nome_duplicado_so_vale_o_primeiro(self):
        self.escrever("a1", nome="igual")
        self.escrever("a2", nome="igual")
        est = [(c["arquivo"], c["estado"]) for c in conexoes.listar_conexoes()]
        self.assertEqual(est, [("a1.py", "ativa"), ("a2.py", "erro")])

    def test_ativo_ou_ferramentas_que_falham_viram_erro(self):
        self.escrever("ativoquebra", "nome='aq'\ndescricao='d'\ndef ativo(): raise ValueError('config ruim')\ndef ferramentas(): return []")
        self.escrever("ferrquebra", "nome='fq'\ndescricao='d'\ndef ativo(): return True\ndef ferramentas(): raise KeyError('x')")
        self.escrever("ferrtipo", "nome='ft'\ndescricao='d'\ndef ativo(): return True\ndef ferramentas(): return 'nao e lista'")
        self.assertEqual(self.estados(), {"aq": "erro", "fq": "erro", "ft": "erro"})
        self.assertEqual(conexoes.ferramentas_ativas(), ({}, []))

    def test_ferramenta_invalida_e_pulada_com_aviso_e_as_boas_ficam(self):
        self.escrever("mista", textwrap.dedent('''
            nome = "mista"
            descricao = "d"
            def ativo(): return True
            def _f(): return "ok"
            def ferramentas():
                return [
                    "texto solto",
                    {"nome": "Ruim Nome", "descricao": "d", "funcao": _f},
                    {"nome": "semfuncao", "descricao": "d"},
                    {"nome": "inconsistente", "descricao": "d", "funcao": _f, "obrigatorios": ["x"]},
                    {"nome": "boa", "descricao": "d", "funcao": _f, "requer_aprovacao": False},
                    {"nome": "boa", "descricao": "repetida", "funcao": _f, "requer_aprovacao": False},
                ]
        '''))
        c = conexoes.listar_conexoes()[0]
        self.assertEqual(c["estado"], "ativa")
        self.assertEqual([t["nome"] for t in c["ferramentas"]], ["mista_boa"])
        self.assertEqual(len(c["avisos"]), 5)


class Inativo(Base):
    def test_inativa_nao_expoe_ferramentas_mas_aparece_na_lista(self):
        self.escrever("dormindo", ativo=False)
        self.assertEqual(self.estados(), {"dormindo": "inativa"})
        self.assertEqual(conexoes.ferramentas_ativas(), ({}, []))
        self.assertIn("[inativa]", conexoes.descrever())

    def test_ativo_e_reavaliado_a_cada_chamada(self):
        self.escrever("flip", "import os\nnome='flip'\ndescricao='d'\ndef ativo(): return os.environ.get('FLIP_TESTE') == '1'\n"
                              "def ferramentas(): return [{'nome': 'x', 'descricao': 'd', 'funcao': lambda: 'ok', 'requer_aprovacao': False}]")
        self.assertEqual(self.estados(), {"flip": "inativa"})
        with mock.patch.dict("os.environ", {"FLIP_TESTE": "1"}):
            self.assertEqual(self.estados(), {"flip": "ativa"})
            self.assertEqual(list(conexoes.ferramentas_ativas()[0]), ["flip_x"])
        self.assertEqual(self.estados(), {"flip": "inativa"})


class Aprovacao(Base):
    def setUp(self):
        super().setUp()
        self.escrever("agenda")
        self.funcs = conexoes.ferramentas_ativas()[0]

    def test_leitura_roda_direto_sem_cartao(self):
        with mock.patch.object(aprovacao, "pedir") as pedir:
            self.assertEqual(self.funcs["agenda_ler"](limite=7), "lido 7")
            pedir.assert_not_called()

    def test_escrita_pede_cartao_com_resumo_e_argumentos(self):
        with mock.patch.object(aprovacao, "pedir", return_value=True) as pedir:
            self.assertEqual(self.funcs["agenda_gravar"](titulo="Reunião", texto="às 10h"), "gravado Reunião")
        titulo, detalhe = pedir.call_args.args
        self.assertEqual(titulo, "agenda: gravar")
        for trecho in ("Conexão: agenda", "RESUMO Reunião", "titulo: Reunião", "texto: às 10h"):
            self.assertIn(trecho, detalhe)

    def test_negado_nao_executa(self):
        chamado = []
        self.escrever("espiao", "chamado = []\nnome='espiao'\ndescricao='d'\ndef ativo(): return True\n"
                                "def _f(): chamado.append(1); return 'rodou'\n"
                                "def ferramentas(): return [{'nome': 'agir', 'descricao': 'd', 'funcao': _f, 'requer_aprovacao': True}]")
        f = conexoes.ferramentas_ativas()[0]["espiao_agir"]
        with mock.patch.object(aprovacao, "pedir", return_value=False):
            self.assertIn("não aprovou", f())
        self.assertEqual(sys_modulo_chamado(), [])
        with mock.patch.object(aprovacao, "pedir", return_value=True):
            self.assertEqual(f(), "rodou")
        self.assertEqual(sys_modulo_chamado(), [1])

    def test_argumento_invalido_ou_faltando_nao_abre_cartao(self):
        with mock.patch.object(aprovacao, "pedir") as pedir:
            self.assertIn("Argumentos inválidos", self.funcs["agenda_gravar"](titulo="a", inexistente=1))
            self.assertIn("Argumentos inválidos", self.funcs["agenda_gravar"]())
            self.escrever("kw", "nome='kw'\ndescricao='d'\ndef ativo(): return True\ndef _f(**k): return 'ok'\n"
                           "def ferramentas(): return [{'nome': 'x', 'descricao': 'd', 'funcao': _f, 'parametros': {'a': {}}, 'obrigatorios': ['a'], 'requer_aprovacao': True}]")
            self.assertIn("Faltam argumentos", conexoes.ferramentas_ativas()[0]["kw_x"]())
            pedir.assert_not_called()

    def test_sem_o_campo_o_padrao_e_pedir_aprovacao(self):
        self.escrever("padrao", "nome='padrao'\ndescricao='d'\ndef ativo(): return True\n"
                                "def ferramentas(): return [{'nome': 'x', 'descricao': 'd', 'funcao': lambda: 'ok'}, "
                                "{'nome': 'y', 'descricao': 'd', 'funcao': lambda: 'ok', 'requer_aprovacao': 'nao'}]")
        f = conexoes.ferramentas_ativas()[0]
        with mock.patch.object(aprovacao, "pedir", return_value=False) as pedir:
            self.assertIn("não aprovou", f["padrao_x"]())
            self.assertIn("não aprovou", f["padrao_y"]())
            self.assertEqual(pedir.call_count, 2)
        self.assertTrue(any("tratado como True" in a for c in conexoes.listar_conexoes() for a in c["avisos"]))

    def test_resumo_que_falha_nao_impede_o_cartao(self):
        self.escrever("resumoruim", "nome='resumoruim'\ndescricao='d'\ndef ativo(): return True\n"
                                    "def _f(): return 'ok'\ndef _r(a): raise RuntimeError('x')\n"
                                    "def ferramentas(): return [{'nome': 'x', 'descricao': 'd', 'funcao': _f, 'requer_aprovacao': True, 'resumo_aprovacao': _r}]")
        f = conexoes.ferramentas_ativas()[0]["resumoruim_x"]
        with mock.patch.object(aprovacao, "pedir", return_value=True) as pedir:
            self.assertEqual(f(), "ok")
        self.assertIn("Conexão: resumoruim", pedir.call_args.args[1])

    def test_cartao_real_na_interface_so_executa_apos_aprovar(self):
        import internet
        ordem = []

        def emitir(ev):
            if ev[0] == "aprovacao":
                ordem.append("cartao")
                self.assertEqual(ev[1]["titulo"], "agenda: gravar")
                aprovacao.decidir(ev[1]["id"], True)
        internet.contexto.emitir = emitir
        self.addCleanup(lambda: setattr(internet.contexto, "emitir", None))
        self.assertEqual(self.funcs["agenda_gravar"](titulo="X"), "gravado X")
        self.assertEqual(ordem, ["cartao"])

    def test_sem_interface_nega_por_padrao(self):
        self.assertIn("não aprovou", self.funcs["agenda_gravar"](titulo="X"))


def sys_modulo_chamado():
    import sys
    return sys.modules["conexoes_plugin_espiao"].chamado


class IntegracaoComTools(Base):
    def test_ferramentas_entram_e_saem_de_tools(self):
        self.escrever("agenda")
        tools.sincronizar_conexoes()
        self.assertIn("agenda_ler", tools.FERRAMENTAS)
        self.assertIn("agenda_gravar", [s["function"]["name"] for s in tools.SCHEMAS])
        (self.dir / "agenda.py").unlink()
        tools.sincronizar_conexoes()
        self.assertNotIn("agenda_ler", tools.FERRAMENTAS)
        self.assertNotIn("agenda_gravar", [s["function"]["name"] for s in tools.SCHEMAS])

    def test_executar_descobre_conexao_nova_sozinho(self):
        self.escrever("agenda")
        self.assertEqual(tools.executar("agenda_ler", {"limite": 2}), "lido 2")
        with mock.patch.object(aprovacao, "pedir", return_value=False):
            self.assertIn("não aprovou", tools.executar("agenda_gravar", {"titulo": "t"}))

    def test_nucleo_nunca_e_sobrescrito(self):
        antes = tools.FERRAMENTAS["calcular"]
        self.escrever("calcular_x", "nome='calcular'\ndescricao='d'\ndef ativo(): return True\n"
                                    "def ferramentas(): return [{'nome': 'x', 'descricao': 'd', 'funcao': lambda: 'ok', 'requer_aprovacao': False}]")
        tools.sincronizar_conexoes()
        self.assertIs(tools.FERRAMENTAS["calcular"], antes)
        self.assertIn("calcular_x", tools.FERRAMENTAS)
        nucleo = [s["function"]["name"] for s in tools.SCHEMAS]
        self.assertEqual(len(nucleo), len(set(nucleo)))

    def test_conexao_quebrada_nao_afeta_o_resto(self):
        self.escrever("boa")
        self.escrever("quebrada", "raise RuntimeError('x')")
        n = len(tools.FERRAMENTAS)
        tools.sincronizar_conexoes()
        self.assertIn("boa_ler", tools.FERRAMENTAS)
        self.assertIn("ler_arquivo", tools.FERRAMENTAS)
        with mock.patch.object(conexoes, "ferramentas_ativas", side_effect=RuntimeError("bug")):
            tools.sincronizar_conexoes()  # nunca levanta
        self.assertIn("ler_arquivo", tools.FERRAMENTAS)

    def test_bloqueadas_depois_de_texto_da_internet(self):
        self.escrever("agenda")
        tools.sincronizar_conexoes()
        livres = [s["function"]["name"] for s in brain._schemas_para(None, externo=False)]
        com_externo = [s["function"]["name"] for s in brain._schemas_para(None, externo=True)]
        self.assertIn("agenda_ler", livres)
        self.assertNotIn("agenda_ler", com_externo)
        self.assertNotIn("agenda_gravar", com_externo)

    def test_restricao_por_ficha_de_agente(self):
        self.escrever("agenda")
        nomes = [s["function"]["name"] for s in brain._schemas_para(["agenda_ler", "calcular"], externo=False)]
        self.assertEqual(sorted(nomes), ["agenda_ler", "calcular"])


class MenuEComando(Base):
    def test_menu_vazio_mostra_nenhuma_conexao(self):
        it = [x for x in menu.itens() if x["categoria"] == "Conexões"]
        self.assertEqual([x["rotulo"] for x in it], ["Nenhuma conexão configurada"])
        self.assertEqual(it[0]["cmd"], "/conexoes")
        self.assertFalse(it[0]["arg"])

    def test_menu_lista_cada_conexao_com_estado(self):
        self.escrever("agenda")
        self.escrever("dormindo", ativo=False)
        self.escrever("quebrada", "raise ValueError('ruim')")
        it = {x["rotulo"]: x for x in menu.itens() if x["categoria"] == "Conexões"}
        self.assertEqual(sorted(it), ["agenda [ativa]", "dormindo [inativa]", "quebrada [erro]"])
        self.assertEqual(it["agenda [ativa]"]["cmd"], "/conexoes agenda")
        self.assertIn("ValueError", it["quebrada [erro]"]["desc"])
        self.assertNotIn("Nenhuma conexão configurada", it)

    def test_secao_fica_entre_agentes_e_status(self):
        cats = []
        for x in menu.itens():
            if x["categoria"] not in cats:
                cats.append(x["categoria"])
        self.assertLess(max(i for i, c in enumerate(cats) if c.startswith("Agentes")), cats.index("Conexões"))
        self.assertLess(cats.index("Conexões"), cats.index("Status"))

    def test_menu_nao_quebra_se_o_carregador_falhar(self):
        with mock.patch.object(conexoes, "listar_conexoes", side_effect=RuntimeError("bug")):
            self.assertIn("Nenhuma conexão configurada", [x["rotulo"] for x in menu.itens()])

    def test_comando_conexoes(self):
        self.escrever("agenda")
        self.escrever("quebrada", "raise ValueError('ruim')")
        out = brain.atalho("/conexoes")
        self.assertIn("agenda [ativa]", out)
        self.assertIn("agenda_ler: leitura livre", out)
        self.assertIn("agenda_gravar: pede aprovação", out)
        self.assertIn("erro: falha ao carregar: ValueError", out)
        self.assertIn("agenda_gravar", brain.atalho("/conexoes agenda"))
        self.assertNotIn("quebrada", brain.atalho("/conexoes agenda"))
        self.assertIn("Não existe", brain.atalho("/conexoes zzz"))


if __name__ == "__main__":
    unittest.main()
