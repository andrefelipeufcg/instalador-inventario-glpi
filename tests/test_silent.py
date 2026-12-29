import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

if os.name == "nt":
    import main as installer


@unittest.skipUnless(os.name == "nt", "Requer Windows")
class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            cls.app = installer.QApplication([])

    def setUp(self):
        self.janela = installer.MainWindow()
        self.addCleanup(self.janela.close)

    def test_log_always_shows_the_last_message(self):
        self.janela.show()
        self.janela.start.hide()
        self.janela.show_installation_log()
        self.app.processEvents()
        log, barra = self.janela.log, self.janela.log.verticalScrollBar()
        # Com o horário, a linha só cabe sem a barra de rolagem: quando ela aparece, todas quebram e o fim muda de lugar.
        # No término, o botão Sair encurta o log e também muda o fim.
        colunas = log.viewport().width() // log.fontMetrics().averageCharWidth() - len("[00:00:00] ") - 1
        etapas = [lambda: self.janela.show_message(("a " * colunas)[:colunas - 1] + "a")] * 40
        for numero, etapa in enumerate(etapas + [self.janela.finish]):
            etapa()
            self.app.processEvents()
            with self.subTest(etapa=numero):
                self.assertEqual(barra.value(), barra.maximum())
        self.assertGreater(barra.maximum(), 0)

    def test_other_device_shows_the_menu_and_not_the_address(self):
        self.janela.show_code("ABCDE-FGH23", "https://glpi.test/x", "PC-01")
        texto = self.janela.instructions.text()
        self.assertIn("Acesse Configurar > Instalador do inventário.", texto)
        self.assertIn("PC-01", texto)
        self.assertNotIn("https://", texto)


@unittest.skipUnless(os.name == "nt", "Requer Windows")
class SilentTests(unittest.TestCase):
    def setUp(self):
        self.log_file = Path(self.enterContext(TemporaryDirectory())) / "execucao.log"
        self.enterContext(patch.object(installer.sys, "argv", [
            "InstaladorGLPI.exe", "--silent", "--log-file", str(self.log_file),
        ]))
        self.ui = self.enterContext(patch.object(installer, "QApplication"))
        self.admin = self.enterContext(patch.object(installer.ctypes.windll.shell32, "IsUserAnAdmin", return_value=1))
        self.msi = Mock()
        self.portal = "https://glpi.test/plugins/instaladorinventarioplugin"
        self.public = self.enterContext(patch.object(installer, "public_config", return_value=(self.portal, self.msi, "hash")))
        self.pair = self.enterContext(patch.object(installer, "obtain_config", return_value={"tag": "AREA-02"}))
        self.install = self.enterContext(patch.object(installer, "install_agent"))
        self.addCleanup(self.ui.assert_not_called)

    def test_silent_uses_the_same_installation_after_authorization(self):
        steps = Mock()
        steps.attach_mock(self.pair, "pair")
        steps.attach_mock(self.install, "install")
        self.assertEqual(installer.main(), 0)
        self.assertEqual([call[0] for call in steps.mock_calls], ["pair", "install"])
        self.assertEqual(self.install.call_args.args[:3], (self.msi, "hash", {"tag": "AREA-02"}))

    def test_without_elevation_does_not_request_authorization(self):
        self.admin.return_value = 0
        self.assertEqual(installer.main(), 2)
        self.public.assert_not_called()
        self.pair.assert_not_called()
        self.install.assert_not_called()

    def test_package_folder_guidance_has_distinct_exit_code(self):
        with patch.object(installer, "pacote_em_pasta_administrativa", return_value=False):
            self.assertEqual(installer.main(), 6)
        self.pair.assert_not_called()
        self.install.assert_not_called()

    def test_desktop_check_blocks_opening(self):
        area = Mock()
        sid = Mock(GetSubAuthorityCount=Mock(return_value=1), GetSubAuthority=Mock(return_value=0x3000))
        with patch.object(installer.win32com.client, "Dispatch") as dispatch, \
                patch.object(installer.win32process, "GetWindowThreadProcessId", return_value=(1, 2)), \
                patch.object(installer.win32api, "OpenProcess"), \
                patch.object(installer.win32security, "OpenProcessToken"), \
                patch.object(installer.win32security, "GetTokenInformation", return_value=(sid, 0)):
            dispatch.return_value.FindWindowSW.return_value = area
            self.assertFalse(installer.abrir_pela_sessao("https://glpi.test/aprove"))
        area._oleobj_.QueryInterface.assert_not_called()

    def test_without_explorer_reports_that_nothing_was_opened(self):
        with patch.object(installer.win32com.client, "Dispatch", side_effect=installer.pythoncom.com_error):
            self.assertFalse(installer.abrir_pela_sessao("https://glpi.test/aprove"))

    @unittest.skipUnless(os.environ.get("INTEGRACAO_SESSAO") == "1", "Abre um processo na área de trabalho")
    def test_portal_opens_in_the_user_session(self):
        # A pasta de self.log_file só aceita o próprio processo; o novo processo grava na pasta temporária do usuário.
        saida = Path(os.environ["TEMP"]) / f"whoami-{os.getpid()}.csv"
        self.addCleanup(saida.unlink, missing_ok=True)
        self.assertTrue(installer.abrir_pela_sessao("cmd.exe", f'/c whoami /groups /fo csv > "{saida}"', 0))
        for _ in range(80):
            if saida.exists() and "S-1-16-" in saida.read_text(encoding="mbcs", errors="replace"):
                break
            installer.Event().wait(0.25)
        texto = saida.read_text(encoding="mbcs", errors="replace")
        self.assertIn("S-1-16-8192", texto)

    def test_frozen_executable_uses_packaged_settings(self):
        with patch.object(installer.sys, "frozen", True, create=True), \
                patch.dict(installer.os.environ, {"SSL_CERT_FILE": "x"}):
            installer.limpar_ambiente()
            self.assertNotIn("SSL_CERT_FILE", installer.os.environ)

    def test_failed_pairing_does_not_install(self):
        self.pair.side_effect = ValueError("Solicitacao expirada")
        self.assertEqual(installer.main(), 3)
        self.install.assert_not_called()

    def test_installation_failure_has_distinct_exit_code(self):
        self.install.side_effect = OSError()
        self.assertEqual(installer.main(), 4)
        self.assertIn("encerrado (código 4)", self.log_file.read_text(encoding="utf-8"))

    def test_silent_log_records_pairing_and_installation_without_credentials(self):
        def pair(portal, notify, cancelled, on_code):
            on_code("ABCDE-FGH23", portal, "PC-TESTE")
            return {"client_id": "fake-client-id", "client_secret": "fake-sensitive"}

        self.pair.side_effect = pair
        self.install.side_effect = lambda msi, checksum, config, notify: notify("Aguardando o agente")
        self.assertEqual(installer.main(), 0)
        log = self.log_file.read_text(encoding="utf-8")
        for event in ("Código de aprovação: ABCDE-FGH23", "Aguardando aprovação", "Autorização recebida",
                      "Aguardando o agente", "encerrado (código 0)"):
            self.assertIn(event, log)
        for sensitive in ("fake-client-id", "fake-sensitive"):
            self.assertNotIn(sensitive, log)

    def test_invalid_approval_code_is_not_logged(self):
        bearer = "x" * 43
        self.pair.side_effect = lambda portal, notify, cancelled, on_code: on_code(bearer, portal, "PC-TESTE")
        self.assertEqual(installer.main(), 3)
        self.assertNotIn(bearer, self.log_file.read_text(encoding="utf-8"))
        self.install.assert_not_called()

    def apply(self, *extra):
        argv = ["InstaladorGLPI.exe", "--aplicar-configuracao", "--log-file", str(self.log_file), *extra]
        with patch.object(installer.sys, "argv", argv):
            return installer.main()

    def test_apply_configuration_does_not_request_authorization(self):
        with patch.object(installer, "aplicar_configuracao") as apply:
            self.assertEqual(self.apply(), 0)
        apply.assert_called_once()
        self.pair.assert_not_called()
        self.install.assert_not_called()

    def test_apply_configuration_without_agent_has_distinct_exit_code(self):
        with patch.object(installer, "aplicar_configuracao", side_effect=FileNotFoundError):
            self.assertEqual(self.apply(), 7)
        self.assertIn("não encontrado", self.log_file.read_text(encoding="utf-8"))

    def test_unconfirmed_configuration_keeps_credentials_with_distinct_exit_code(self):
        erro = installer.ConfiguracaoNaoConfirmada("Nada foi removido.")
        with patch.object(installer, "aplicar_configuracao", side_effect=erro):
            self.assertEqual(self.apply(), 8)
        self.assertIn("credenciais foram mantidas", self.log_file.read_text(encoding="utf-8"))

    def test_apply_configuration_and_silent_are_exclusive(self):
        with patch.object(installer, "aplicar_configuracao") as apply:
            self.assertEqual(self.apply("--silent"), 1)
        apply.assert_not_called()

    def test_existing_log_is_not_overwritten(self):
        self.log_file.write_text("anterior", encoding="utf-8")
        self.assertEqual(installer.main(), 5)
        self.assertEqual(self.log_file.read_text(encoding="utf-8"), "anterior")
        self.pair.assert_not_called()