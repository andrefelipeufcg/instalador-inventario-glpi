import os
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

if os.name == "nt":
    import glpi_installer as installer


@unittest.skipUnless(os.name == "nt", "Requer Windows")
class WindowsTests(unittest.TestCase):
    def setUp(self):
        self.config = {"tag": "STI-AA", "server": "https://glpi.example.test/front/inventory.php",
                       "client_id": "client", "client_secret": "fake-sensitive"}
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(installer, "DATA_DIR", folder / "dados"))
        self.enterContext(patch.object(installer, "PROVISION_LOCK", folder / "provision.lock"))
        self.create_key = self.enterContext(patch.object(installer, "criar_chave_do_agente"))

    def test_invalid_target(self):
        for bad in ("http://glpi.example.test", "https://u:p@glpi.example.test", "https://a,https://b"):
            with self.assertRaises(ValueError):
                installer.agent_settings({**self.config, "server": bad})

    def test_msi_does_not_receive_credentials(self):
        with patch.object(installer, "service_status", return_value=None), patch.object(installer, "verificar_assinatura_msi"), patch.object(installer.subprocess, "run") as run:
            run.return_value.returncode = 1603
            with self.assertRaisesRegex(ValueError, "1603"):
                installer.install_agent(Path(__file__), "digest", self.config, lambda _: None)
            args = run.call_args.args[0]
            copia = Path(args[2])
            self.assertEqual((copia.name, copia.parent), (Path(__file__).name, installer.DATA_DIR))
            self.assertEqual(list(installer.DATA_DIR.iterdir()), [copia])
            self.create_key.assert_called_once_with()
            self.assertIn("RUNNOW=0", args)
            self.assertFalse(any("fake-sensitive" in arg or "OAUTH" in arg for arg in args))

    def test_unverified_msi_keeps_previous_copy(self):
        installer.DATA_DIR.mkdir()
        previous = installer.DATA_DIR / Path(__file__).name
        previous.write_text("anterior", encoding="utf-8")
        with patch.object(installer, "verificar_assinatura_msi", side_effect=ValueError("hash")):
            with self.assertRaisesRegex(ValueError, "hash"):
                installer.install_agent(Path(__file__), "digest", self.config, lambda _: None)
        self.assertEqual(previous.read_text(encoding="utf-8"), "anterior")
        self.assertEqual(list(installer.DATA_DIR.iterdir()), [previous])

    def test_registry_properties(self):
        pairs = installer.agent_settings(self.config)
        self.assertEqual(pairs["tag"], self.config["tag"])
        self.assertEqual(pairs["oauth-client-secret"], self.config["client_secret"])
        self.assertEqual(pairs["no-ssl-check"], "0")

    def test_one_configuration_at_a_time(self):
        def second_run(*_):
            with self.assertRaisesRegex(ValueError, "em andamento"):
                installer.install_agent(Path(__file__), "digest", self.config, lambda _: None)
            raise ValueError("fim da primeira execução")

        with patch.object(installer, "verificar_assinatura_msi", side_effect=second_run):
            with self.assertRaisesRegex(ValueError, "fim da primeira"):
                installer.install_agent(Path(__file__), "digest", self.config, lambda _: None)
        self.assertFalse(installer.PROVISION_LOCK.exists())

    def test_inventory_timeout_reports_progress_and_stops_agent(self):
        messages = []
        with patch.object(Path, "is_file", return_value=True), patch.object(installer.subprocess, "Popen") as popen:
            agent = popen.return_value.__enter__.return_value
            agent.wait.side_effect = installer.subprocess.TimeoutExpired("agent", 15)
            agent.poll.return_value = None
            installer.submit_initial_inventory(messages.append)

        self.assertEqual(sum(call.kwargs["timeout"] for call in agent.wait.call_args_list), installer.INVENTORY_TIMEOUT)
        self.assertIn("Aguardando o agente", " ".join(messages))
        self.assertIn("Tempo limite", messages[-1])
        agent.kill.assert_called_once_with()
        self.assertEqual(Path(popen.call_args.args[0][0]).name, "glpi-agent.exe")
        self.assertFalse(any(name.upper().startswith("PERL") for name in popen.call_args.kwargs["env"]))

    def test_inventory_exit_does_not_confirm_receipt(self):
        for code, expected in ((0, "Confirme no GLPI"), (1, "código 1")):
            with self.subTest(code=code), patch.object(Path, "is_file", return_value=True), patch.object(installer.subprocess, "Popen") as popen:
                messages = []
                agent = popen.return_value.__enter__.return_value
                agent.wait.return_value = code
                agent.poll.return_value = code
                installer.submit_initial_inventory(messages.append)
                self.assertIn(expected, messages[-1])
                agent.kill.assert_not_called()

    def test_real_transaction_on_disposable_user_key(self):
        import winreg
        name = "Software\\UFCG-GLPI-Test-" + uuid.uuid4().hex
        root = winreg.HKEY_CURRENT_USER
        key = winreg.CreateKeyEx(root, name, 0, winreg.KEY_ALL_ACCESS)
        self.addCleanup(winreg.DeleteKey, root, name)
        self.addCleanup(key.Close)
        dacl = installer.win32security.DACL_SECURITY_INFORMATION
        original_sd = installer.win32api.RegGetKeySecurity(int(key), dacl)
        self.addCleanup(installer.win32api.RegSetKeySecurity, int(key), dacl, original_sd)
        open_transacted = installer.win32api.RegOpenKeyTransacted
        def open_fixture(_root, _path, access, transaction):
            return open_transacted(root, name, access, transaction)
        with patch.object(installer.win32api, "RegOpenKeyTransacted", side_effect=open_fixture):
            installer.configure_registry(installer.agent_settings(self.config))
        self.assertEqual(winreg.QueryValueEx(key, "tag")[0], "STI-AA")
        self.assertEqual(winreg.QueryValueEx(key, "oauth-client-secret")[0], "fake-sensitive")

    def test_program_files_is_administrative_folder(self):
        self.assertTrue(installer.pasta_administrativa(Path(os.environ["ProgramFiles"])))
