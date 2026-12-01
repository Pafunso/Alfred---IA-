"""Testes do /menu (terminal) e da conversa livre. Sem Ollama e sem terminal real. Rodar: python -m unittest test_menu"""
import io
import unittest
from unittest import mock

import alfred
import brain
import menu


def teclas(*seq):
    return iter(seq)


class Catalogo(unittest.TestCase):
    def test_categorias_e_acoes_pedidas(self):
        lista = menu.itens()
        cats = {x["categoria"] for x in lista}
        self.assertTrue({"Conversa", "Sistema", "Agentes", "Status"} <= cats)
        self.assertTrue(any(c.startswith("Agentes: ") for c in cats))
        rotulos = " | ".join(x["rotulo"] for x in lista)
        for esperado in ("Nova conversa", "Trocar de SO", "Estado do computador", "Modelos", "Listar agentes"):
            self.assertIn(esperado, rotulos)
        for x in lista:
            self.assertTrue(x["cmd"][0] in "/@", x)
            self.assertEqual(set(x), {"categoria", "rotulo", "desc", "cmd", "arg"})
        self.assertTrue(all(x["arg"] for x in lista if x["cmd"].startswith("@")))

    def test_trocar_so_mostra_o_outro_sistema(self):
        with mock.patch.object(menu.platform, "system", return_value="Linux"):
            self.assertIn("Windows", [x for x in menu.itens() if x["cmd"] == "/trocar-so"][0]["rotulo"])
        with mock.patch.object(menu.platform, "system", return_value="Windows"):
            self.assertIn("Linux", [x for x in menu.itens() if x["cmd"] == "/trocar-so"][0]["rotulo"])

    def test_filtro_sem_acento_e_varias_palavras(self):
        lista = menu.itens()
        self.assertTrue(any(x["cmd"] == "/limpar" for x in menu.filtrar(lista, "MEMORIA")))
        self.assertEqual([x["cmd"] for x in menu.filtrar(lista, "trocar windows")], ["/trocar-so"] if menu.platform.system() == "Linux" else [])
        self.assertEqual(menu.filtrar(lista, "zzzz"), [])
        self.assertEqual(len(menu.filtrar(lista, "")), len(lista))

    def test_agente_desligado_nao_aparece(self):
        pub = {"departamentos": [{"nome": "Design", "agentes": [
            {"id": "a", "nome": "A", "descricao": "d", "ativo": True}, {"id": "b", "nome": "B", "descricao": "d", "ativo": False}]}]}
        with mock.patch.object(menu.agentes, "publico", return_value=pub):
            cmds = [x["cmd"] for x in menu.itens()]
        self.assertIn("@a ", cmds)
        self.assertNotIn("@b ", cmds)


class Seletor(unittest.TestCase):
    def setUp(self):
        self.lista = [{"categoria": "C1", "rotulo": r, "desc": "", "cmd": c, "arg": False}
                      for r, c in (("Um", "/um"), ("Dois", "/dois"), ("Tres", "/tres"))]

    def abrir(self, *seq):
        return menu.abrir(self.lista, teclas=teclas(*seq), saida=lambda *_: None)

    def test_setas_enter_e_volta_circular(self):
        self.assertEqual(self.abrir("enter")["cmd"], "/um")
        self.assertEqual(self.abrir("baixo", "baixo", "enter")["cmd"], "/tres")
        self.assertEqual(self.abrir("baixo", "baixo", "baixo", "enter")["cmd"], "/um")
        self.assertEqual(self.abrir("cima", "enter")["cmd"], "/tres")

    def test_esc_cancela_e_fim_das_teclas_tambem(self):
        self.assertIsNone(self.abrir("baixo", "esc"))
        self.assertIsNone(self.abrir("baixo"))

    def test_digitar_filtra_e_apagar_restaura(self):
        self.assertEqual(self.abrir("d", "o", "enter")["cmd"], "/dois")
        self.assertEqual(self.abrir("z", "apagar", "baixo", "enter")["cmd"], "/dois")
        self.assertIsNone(self.abrir("z", "enter"))  # sem resultado: Enter nao escolhe nada, sobra so o fim das teclas

    def test_renderizar_destaca_o_selecionado(self):
        quadro = menu.renderizar(self.lista, "", 1)
        self.assertTrue(any("\x1b[7m" in l and "Dois" in l for l in quadro))
        self.assertFalse(any("\x1b[7m" in l and "Um" in l for l in quadro))
        sem = menu.renderizar(self.lista, "", 1, cor=False)
        self.assertTrue(any(l.startswith("* ") and "Dois" in l for l in sem))
        self.assertIn("nenhuma ação", " ".join(menu.renderizar([], "x", 0)))

    def test_janela_rolavel_mantem_o_selecionado_visivel(self):
        grande = [{"categoria": "C", "rotulo": f"Item {i}", "desc": "", "cmd": f"/i{i}", "arg": False} for i in range(40)]
        quadro = "\n".join(menu.renderizar(grande, "", 30))
        self.assertIn("Item 30", quadro)
        self.assertNotIn("Item 0 ", quadro)

    def test_sem_terminal_usa_lista_numerada(self):
        respostas = iter(["tres", "1"])
        with mock.patch.object(menu, "_interativo", return_value=False):
            item = menu.abrir(self.lista, saida=lambda *_: None, entrada=lambda _: next(respostas))
        self.assertEqual(item["cmd"], "/tres")
        with mock.patch.object(menu, "_interativo", return_value=False):
            self.assertIsNone(menu.abrir(self.lista, saida=lambda *_: None, entrada=lambda _: ""))
            self.assertEqual(menu.abrir(self.lista, saida=lambda *_: None, entrada=lambda _: "2")["cmd"], "/dois")


class Terminal(unittest.TestCase):
    """alfred.main com tudo mockado: conversa livre nunca passa pelo menu nem pelo atalho."""

    def rodar(self, entradas, item=None):
        it = iter(entradas)

        def ler(prompt=""):
            try:
                return next(it)
            except StopIteration:
                raise EOFError
        self.turnos, self.atalhos = [], []

        def turno(hist, texto):
            self.turnos.append(texto)
            yield ("texto", "ok")
        with mock.patch("builtins.input", ler), mock.patch("builtins.print"), \
             mock.patch.object(alfred.brain, "carregar_memoria", return_value=[]), \
             mock.patch.object(alfred.tools, "iniciar_vigia"), \
             mock.patch.object(alfred.brain, "turno", turno), \
             mock.patch.object(alfred.brain, "atalho", side_effect=lambda e: self.atalhos.append(e) or "saida") as at, \
             mock.patch.object(alfred.menu, "abrir", return_value=item) as ab:
            alfred.main()
        self.abrir = ab

    def test_conversa_livre_vai_direto_ao_chat(self):
        self.rodar(["oi, tudo bem?", "@designer-ui faça algo", "menu da pizzaria", "barra / no meio"])
        self.assertEqual(self.turnos, ["oi, tudo bem?", "@designer-ui faça algo", "menu da pizzaria", "barra / no meio"])
        self.assertEqual(self.atalhos, [])
        self.abrir.assert_not_called()

    def test_menu_executa_o_comando_escolhido(self):
        self.rodar(["/menu"], {"cmd": "/sistema", "arg": False})
        self.assertEqual(self.atalhos, ["/sistema"])
        self.assertEqual(self.turnos, [])

    def test_barra_sozinha_tambem_abre_o_menu(self):
        self.rodar(["/"], {"cmd": "/modelos", "arg": False})
        self.assertEqual(self.atalhos, ["/modelos"])

    def test_item_com_complemento(self):
        self.rodar(["/menu", "refaça a tela"], {"cmd": "@designer-ui ", "arg": True})
        self.assertEqual(self.turnos, ["@designer-ui refaça a tela"])
        self.rodar(["/menu", ""], {"cmd": "@designer-ui ", "arg": True})  # complemento vazio: nada acontece
        self.assertEqual(self.turnos, [])

    def test_menu_cancelado_nao_faz_nada(self):
        self.rodar(["/menu"], None)
        self.assertEqual((self.turnos, self.atalhos), ([], []))

    def test_trocar_so_vai_para_o_turno_e_nao_para_o_atalho(self):
        self.rodar(["/menu"], {"cmd": "/trocar-so", "arg": False})
        self.assertEqual(self.turnos, ["/trocar-so"])
        self.rodar(["/trocar-so linux"])
        self.assertEqual((self.turnos, self.atalhos), (["/trocar-so linux"], []))

    def test_comando_desconhecido_continua_como_antes(self):
        self.rodar(["/xyz"])
        self.assertEqual(self.atalhos, ["/xyz"])


class TrocarSoNoTurno(unittest.TestCase):
    def rodar(self, entrada):
        eventos = []
        t = mock.Mock(return_value="Reiniciando agora no Windows.")
        t.__name__ = "trocar_so"
        with mock.patch.dict(brain.tools.FERRAMENTAS, {"trocar_so": t}):
            g = brain.turno([], entrada)
            try:
                while True:
                    eventos.append(next(g))
            except StopIteration as fim:
                return eventos, t, fim.value

    def test_chama_a_ferramenta_com_o_destino(self):
        ev, t, ret = self.rodar("/trocar-so windows")
        t.assert_called_once_with(destino="windows")
        self.assertIn(("texto", "Reiniciando agora no Windows."), ev)
        self.assertEqual(ret, "Reiniciando agora no Windows.")

    def test_sem_destino(self):
        _, t, _ = self.rodar("/trocar-so")
        t.assert_called_once_with(destino="")


if __name__ == "__main__":
    unittest.main()
