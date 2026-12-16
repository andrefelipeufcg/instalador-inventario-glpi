import os
import tempfile
import unittest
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
        self.registry = self.enterContext(patch.object(installer, "configure_registry"))
        # Program Files temporário: os testes do inventário imediato nunca tocam o agente real.
        self.enterContext(patch.object(installer.shell, "SHGetFolderPath", return_value=str(folder)))
        self.estado = folder / "GLPI-Agent" / "var" / "https..__glpi.example.test_front_inventory.php" / "last_state.json"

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
            self.registry.assert_called_once_with({})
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
        self.estado.parent.mkdir(parents=True)
        self.estado.write_text("{}", encoding="utf-8")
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
        self.assertEqual(popen.call_args.args[0][2:], ["--force", "--full"])
        # Interrompido no meio do envio: o estado gravado pelo agente não pode deixar o próximo ciclo parcial.
        self.assertFalse(self.estado.exists())

    def test_inventory_exit_does_not_confirm_receipt(self):
        for code, expected in ((0, "Confirme no GLPI"), (1, "código 1")):
            with self.subTest(code=code), patch.object(Path, "is_file", return_value=True), patch.object(installer.subprocess, "Popen") as popen:
                self.estado.parent.mkdir(parents=True, exist_ok=True)
                self.estado.write_text("{}", encoding="utf-8")
                messages = []
                agent = popen.return_value.__enter__.return_value
                agent.wait.return_value = code
                agent.poll.return_value = code
                installer.submit_initial_inventory(messages.append)
                self.assertIn(expected, messages[-1])
                agent.kill.assert_not_called()
                self.assertFalse(self.estado.exists())

    def test_inventory_without_state_file_or_launch_failure(self):
        messages = []
        with patch.object(Path, "is_file", return_value=True), \
                patch.object(installer.subprocess, "Popen", side_effect=OSError("falha")):
            installer.submit_initial_inventory(messages.append)
        self.assertEqual(messages[-1], "Não foi possível executar o inventário imediato. Confira o log do GLPI Agent.")

    def test_failed_registry_configuration_restarts_previous_service(self):
        self.registry.side_effect = [ValueError("A proteção da configuração do agente não foi confirmada.")]
        conta = (None,) * 7 + ("LocalSystem",)
        with patch.object(installer, "verificar_assinatura_msi"), \
                patch.object(installer, "service_status", return_value=installer.win32service.SERVICE_RUNNING), \
                patch.object(installer.win32service, "OpenSCManager"), patch.object(installer.win32service, "OpenService"), \
                patch.object(installer.win32service, "CloseServiceHandle"), \
                patch.object(installer.win32service, "QueryServiceConfig", return_value=conta), \
                patch.object(installer.winreg, "OpenKey"), patch.object(installer, "win32serviceutil") as servico, \
                patch.object(installer, "submit_initial_inventory") as inventario:
            with self.assertRaisesRegex(ValueError, "não foi confirmada") as erro:
                installer.install_agent(Path(__file__), "digest", self.config, lambda _: None)
        self.assertNotIn("fake-sensitive", str(erro.exception))
        servico.StartService.assert_called_once_with(installer.SERVICE)
        inventario.assert_not_called()

    def test_protected_key_descriptor(self):
        def sd(sddl):
            return installer.win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
                sddl, installer.win32security.SDDL_REVISION_1)
        self.assertTrue(installer.chave_protegida(sd(installer.KEY_SDDL)))
        self.assertTrue(installer.chave_protegida(sd("O:SYD:PAI(A;CI;KA;;;SY)(A;CI;KA;;;BA)")))
        for sddl in ("O:BAD:AI(A;CIID;KR;;;BU)(A;CIID;KA;;;BA)(A;CIID;KA;;;SY)",
                     "O:BAD:(A;CI;KA;;;SY)(A;CI;KA;;;BA)",
                     "O:BUD:P(A;CI;KA;;;SY)(A;CI;KA;;;BA)",
                     "O:BAD:P(A;CI;KA;;;SY)(A;CI;KA;;;BA)(A;;KR;;;AU)",
                     "O:BAD:P(D;;KA;;;BU)(A;CI;KA;;;SY)(A;CI;KA;;;BA)",
                     "O:BAD:P(A;CI;KA;;;BA)",
                     "O:BAD:P(A;CIIO;KA;;;SY)(A;CI;KA;;;BA)",
                     "O:BA"):
            with self.subTest(sddl=sddl):
                self.assertFalse(installer.chave_protegida(sd(sddl)))

    def test_program_files_is_administrative_folder(self):
        self.assertTrue(installer.pasta_administrativa(Path(os.environ["ProgramFiles"])))


@unittest.skipUnless(os.name == "nt", "Requer Windows")
class ConferenciaTests(unittest.TestCase):
    def configurar(self, **kwargs):
        with patch.object(installer, "_proteger_chave"), patch.object(installer, "_seguranca"), \
                patch.object(installer, "win32transaction"), \
                patch.object(installer.win32api, "RegOpenKeyTransacted"), \
                patch.object(installer.win32api, "RegSetValueEx"), \
                patch.object(installer, "chave_protegida", return_value=True), \
                patch.object(installer, "_conferir_chave", return_value=False), \
                patch.object(installer, "_remover_credenciais") as remover:
            with self.assertRaises(installer.ConfiguracaoNaoConfirmada):
                installer.configure_registry({"tag": "STI-AA"}, **kwargs)
        return remover

    def test_unconfirmed_installation_removes_credentials(self):
        self.configurar().assert_called_once()

    def test_unconfirmed_apply_mode_keeps_credentials(self):
        self.configurar(remover_se_falhar=False).assert_not_called()
