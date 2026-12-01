"""Testes de trocar_so (dual boot). Tudo mockado: nenhum comando real e nenhum reinício. Rodar: python -m unittest test_trocar_so"""
import subprocess
import unittest
from types import SimpleNamespace
from unittest import mock

import aprovacao
import config
import tools

GUID = "{1d3a9c5e-6b1f-4b7a-9c3d-0a1b2c3d4e5f}"


def ok(*a, **k):
    return SimpleNamespace(returncode=0, stdout="", stderr="")


class Base(unittest.TestCase):
    def setUp(self):
        self.cfg = mock.patch.multiple(config, BOOT_WINDOWS_ID="0000", BOOT_LINUX_ID=GUID, BOOT_METODO_LINUX="auto")
        self.cfg.start()
        self.addCleanup(self.cfg.stop)

    def linux(self, root=False, efi=True, bins=("efibootmgr", "grub-reboot"), aprova=True, run=ok):
        """Contexto Linux mockado; devolve (stack, mocks)."""
        from contextlib import ExitStack
        st = ExitStack()
        self.addCleanup(st.close)
        st.enter_context(mock.patch.object(tools.platform, "system", return_value="Linux"))
        st.enter_context(mock.patch.object(tools.os, "geteuid", return_value=0 if root else 1000, create=True))
        st.enter_context(mock.patch.object(tools, "_uefi", return_value=efi))
        st.enter_context(mock.patch.object(tools.shutil, "which", side_effect=lambda n: "/usr/bin/" + n if n in bins else None))
        self.pedir = st.enter_context(mock.patch.object(aprovacao, "pedir", return_value=aprova))
        self.run = st.enter_context(mock.patch.object(tools.subprocess, "run", side_effect=run))

    def windows(self, admin=True, aprova=True, run=ok):
        from contextlib import ExitStack
        st = ExitStack()
        self.addCleanup(st.close)
        st.enter_context(mock.patch.object(tools.platform, "system", return_value="Windows"))
        st.enter_context(mock.patch.object(tools, "_admin_windows", return_value=admin))
        self.pedir = st.enter_context(mock.patch.object(aprovacao, "pedir", return_value=aprova))
        self.run = st.enter_context(mock.patch.object(tools.subprocess, "run", side_effect=run))

    def cmds(self):
        return [c.args[0] for c in self.run.call_args_list]


class Validacao(Base):
    def test_so_nao_suportado(self):
        with mock.patch.object(tools.platform, "system", return_value="Darwin"), \
             mock.patch.object(tools.subprocess, "run") as r:
            self.assertIn("só está disponível em Linux e Windows", tools.trocar_so())
            r.assert_not_called()

    def test_destino_invalido_e_igual_ao_atual(self):
        self.linux()
        self.assertIn("inválido", tools.trocar_so("macos"))
        self.assertIn("Já estamos no Linux", tools.trocar_so("Linux"))
        self.pedir.assert_not_called()
        self.run.assert_not_called()

    def test_destino_explicito_ou_vazio(self):
        self.linux()
        self.assertEqual(tools.trocar_so("WINDOWS"), "Reiniciando agora no Windows.")
        self.assertEqual(tools.trocar_so(), "Reiniciando agora no Windows.")

    def test_registrada_e_bloqueada_com_conteudo_externo(self):
        self.assertIn("trocar_so", tools.FERRAMENTAS)
        self.assertIn("trocar_so", [s["function"]["name"] for s in tools.SCHEMAS])
        self.assertNotIn("trocar_so", tools.PERMITIDAS_COM_EXTERNO)
        self.assertNotIn("trocar_so", [s["function"]["name"] for s in tools.SCHEMAS_EXTERNO])


class LinuxParaWindows(Base):
    def test_efibootmgr_com_sudo(self):
        self.linux()
        self.assertEqual(tools.trocar_so("windows"), "Reiniciando agora no Windows.")
        self.assertEqual(self.cmds(), [["sudo", "-n", "efibootmgr", "--bootnext", "0000"], ["systemctl", "reboot"]])
        titulo, detalhe = self.pedir.call_args.args
        self.assertEqual(titulo, "Reiniciar no Windows")
        self.assertIn("efibootmgr --bootnext 0000", detalhe)
        self.assertIn("Salve seu trabalho", detalhe)

    def test_root_sem_sudo_e_id_em_maiusculas(self):
        self.linux(root=True)
        with mock.patch.object(config, "BOOT_WINDOWS_ID", "00ab"):
            tools.trocar_so()
        self.assertEqual(self.cmds()[0], ["efibootmgr", "--bootnext", "00AB"])

    def test_grub_reboot(self):
        self.linux(bins=("grub-reboot",), efi=False)
        with mock.patch.object(config, "BOOT_WINDOWS_ID", "Windows Boot Manager (on /dev/sda1)"):
            tools.trocar_so()
        self.assertEqual(self.cmds(), [["sudo", "-n", "grub-reboot", "Windows Boot Manager (on /dev/sda1)"], ["systemctl", "reboot"]])

    def test_grub2_reboot_em_distros_rpm(self):
        self.linux(bins=("grub2-reboot",), efi=False)
        tools.trocar_so()
        self.assertEqual(self.cmds()[0][2], "grub2-reboot")

    def test_metodo_forcado_grub_mesmo_com_uefi(self):
        self.linux()
        with mock.patch.object(config, "BOOT_METODO_LINUX", "grub"):
            tools.trocar_so()
        self.assertEqual(self.cmds()[0][2], "grub-reboot")

    def test_sem_configuracao_explica_como_descobrir(self):
        self.linux()
        with mock.patch.object(config, "BOOT_WINDOWS_ID", ""):
            msg = tools.trocar_so()
        self.assertIn("BOOT_WINDOWS_ID", msg)
        self.assertIn("efibootmgr", msg)
        self.pedir.assert_not_called()
        self.run.assert_not_called()

    def test_id_invalido_nao_chega_ao_subprocess(self):
        self.linux()
        for ruim in ("0000; rm -rf /", "ZZZZ", "00001"):
            with mock.patch.object(config, "BOOT_WINDOWS_ID", ruim):
                self.assertIn("não parece um número do efibootmgr", tools.trocar_so())
        with mock.patch.object(config, "BOOT_WINDOWS_ID", "x\ny"), mock.patch.object(config, "BOOT_METODO_LINUX", "grub"):
            self.assertIn("inválidos", tools.trocar_so())
        self.run.assert_not_called()

    def test_metodo_invalido_e_ferramentas_ausentes(self):
        self.linux()
        with mock.patch.object(config, "BOOT_METODO_LINUX", "xyz"):
            self.assertIn("inválido", tools.trocar_so())
        self.linux(bins=())
        self.assertIn("Nem efibootmgr nem grub-reboot", tools.trocar_so())
        self.run.assert_not_called()


class AprovacaoObrigatoria(Base):
    def test_negado_nao_executa_nada(self):
        self.linux(aprova=False)
        self.assertIn("não aprovou", tools.trocar_so())
        self.run.assert_not_called()

    def test_sem_interface_nega_por_padrao(self):
        # aprovacao.pedir real, sem contexto de emissao (modo terminal): nega e nada roda
        with mock.patch.object(tools.platform, "system", return_value="Linux"), \
             mock.patch.object(tools.os, "geteuid", return_value=0, create=True), \
             mock.patch.object(tools, "_uefi", return_value=True), \
             mock.patch.object(tools.shutil, "which", return_value="/usr/bin/efibootmgr"), \
             mock.patch.object(tools.subprocess, "run") as r:
            self.assertIn("não aprovou", tools.trocar_so())
            r.assert_not_called()

    def test_cartao_emitido_e_comando_so_apos_aprovar(self):
        import internet
        ordem = []

        def emitir(ev):
            if ev[0] == "aprovacao":
                ordem.append("cartao")
                self.assertEqual(ev[1]["titulo"], "Reiniciar no Windows")
                self.assertEqual(self.run.call_count, 0)  # nada rodou antes da decisao
                aprovacao.decidir(ev[1]["id"], True)
        internet.contexto.emitir = emitir
        self.addCleanup(lambda: setattr(internet.contexto, "emitir", None))
        with mock.patch.object(tools.platform, "system", return_value="Linux"), \
             mock.patch.object(tools.os, "geteuid", return_value=0, create=True), \
             mock.patch.object(tools, "_uefi", return_value=True), \
             mock.patch.object(tools.shutil, "which", return_value="/usr/bin/efibootmgr"), \
             mock.patch.object(tools.subprocess, "run", side_effect=ok) as run:
            self.run = run
            self.assertEqual(tools.trocar_so(), "Reiniciando agora no Windows.")
        self.assertEqual(ordem, ["cartao"])
        self.assertEqual(run.call_count, 2)


class Falhas(Base):
    def test_primeiro_comando_falha_nao_reinicia(self):
        def run(cmd, **k):
            return SimpleNamespace(returncode=1, stdout="", stderr="sudo: a password is required")
        self.linux(run=run)
        msg = tools.trocar_so()
        self.assertIn("não foi reiniciado", msg)
        self.assertIn("sudoers", msg)
        self.assertEqual(len(self.cmds()), 1)

    def test_comando_ausente_e_timeout(self):
        self.linux(run=mock.Mock(side_effect=FileNotFoundError))
        self.assertIn("Comando não encontrado", tools.trocar_so())
        self.linux(run=mock.Mock(side_effect=subprocess.TimeoutExpired("x", 20)))
        self.assertIn("demorou demais", tools.trocar_so())

    def test_reinicio_falha_depois_de_definir_boot(self):
        resp = iter([SimpleNamespace(returncode=0, stdout="", stderr=""), SimpleNamespace(returncode=1, stdout="", stderr="Access denied")])
        self.linux(run=lambda *a, **k: next(resp))
        self.assertIn("comando de reinício falhou", tools.trocar_so())


class WindowsParaLinux(Base):
    def test_bcdedit_e_shutdown(self):
        self.windows()
        self.assertEqual(tools.trocar_so("linux"), "Reiniciando agora no Linux.")
        self.assertEqual(self.cmds(), [["bcdedit", "/set", "{fwbootmgr}", "bootsequence", GUID, "/addfirst"],
                                       ["shutdown", "/r", "/t", "0"]])
        self.assertEqual(self.pedir.call_args.args[0], "Reiniciar no Linux")
        for c in self.run.call_args_list:  # nunca via shell
            self.assertFalse(c.kwargs.get("shell"))

    def test_destino_windows_no_windows(self):
        self.windows()
        self.assertIn("Já estamos no Windows", tools.trocar_so("windows"))
        self.run.assert_not_called()

    def test_sem_guid_guid_invalido_e_sem_admin(self):
        self.windows()
        with mock.patch.object(config, "BOOT_LINUX_ID", ""):
            self.assertIn("bcdedit /enum firmware", tools.trocar_so())
        with mock.patch.object(config, "BOOT_LINUX_ID", "{abc} & calc"):
            self.assertIn("GUID", tools.trocar_so())
        self.windows(admin=False)
        self.assertIn("administrador", tools.trocar_so())
        self.run.assert_not_called()
        self.pedir.assert_not_called()

    def test_negado(self):
        self.windows(aprova=False)
        self.assertIn("não aprovou", tools.trocar_so())
        self.run.assert_not_called()

    def test_executar_passa_pelo_despachante(self):
        self.windows()
        self.assertEqual(tools.executar("trocar_so", {"destino": "linux"}), "Reiniciando agora no Linux.")
        self.assertIn("Argumentos inválidos", tools.executar("trocar_so", {"x": 1}))


if __name__ == "__main__":
    unittest.main()
