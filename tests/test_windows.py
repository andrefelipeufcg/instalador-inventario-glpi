import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import Mock, patch

if os.name == "nt":
    import winreg
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "windows"))
    import glpi_installer as installer


@unittest.skipUnless(os.name == "nt", "Requer Windows")
class WindowsTests(unittest.TestCase):
    def setUp(self):
        self.config = {"tag": "AREA-01", "server": "https://glpi.example.test/front/inventory.php",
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
            self.assertEqual([arg for arg in args if "MONITOR" in str(arg)], ["AGENTMONITOR=0"])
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

    def monitor(self):
        """Monitor instalado em HKCU e pastas temporárias: o teste nunca toca o agente nem o Registro reais."""
        base = rf"Software\Instalador-GLPI-Teste-{uuid.uuid4().hex}"
        self.addCleanup(installer.win32api.RegDeleteTree, winreg.HKEY_CURRENT_USER, base)
        self.enterContext(patch.object(installer.winreg, "HKEY_LOCAL_MACHINE", winreg.HKEY_CURRENT_USER))
        self.enterContext(patch.object(installer, "KEY", rf"{base}\GLPI-Agent"))
        self.enterContext(patch.object(installer, "RUN_KEY", rf"{base}\Run"))
        self.processos = self.enterContext(patch.object(installer.win32ts, "WTSEnumerateProcesses", return_value=()))
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{base}\Run") as run:
            winreg.SetValueEx(run, "GLPI-AgentMonitor", 0, winreg.REG_SZ, "monitor.exe")
            winreg.SetValueEx(run, "Outro", 0, winreg.REG_SZ, "mantido")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{base}\GLPI-Agent\Installer") as key:
            winreg.SetValueEx(key, "AgentMonitor", 0, winreg.REG_SZ, "1")
        pasta = Path(installer.shell.SHGetFolderPath(0, 0, 0, 0))
        self.exe = pasta / "GLPI-Agent" / "perl" / "bin" / "GLPI-AgentMonitor-x64.exe"
        self.exe.parent.mkdir(parents=True)
        self.exe.write_bytes(b"monitor")
        self.agente = self.exe.with_name("glpi-agent.exe")
        self.agente.write_bytes(b"agente")
        self.atalho = pasta / "GLPI Agent Monitor.lnk"
        self.atalho.write_bytes(b"atalho")

    def valor(self, chave, nome):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, chave) as key:
                return winreg.QueryValueEx(key, nome)
        except FileNotFoundError:
            return None

    def test_monitor_is_removed_and_a_second_run_changes_nothing(self):
        self.monitor()
        for mensagens in (["GLPI Agent Monitor removido deste computador."], []):
            recebidas = []
            installer.remover_monitor(recebidas.append)
            self.assertEqual(recebidas, mensagens)
            self.assertIsNone(self.valor(installer.RUN_KEY, "GLPI-AgentMonitor"))
            self.assertEqual(self.valor(installer.RUN_KEY, "Outro")[0], "mantido")
            self.assertEqual(self.valor(rf"{installer.KEY}\Installer", "AgentMonitor"), ("0", winreg.REG_SZ))
            self.assertFalse(self.exe.exists() or self.atalho.exists())
            self.assertTrue(self.agente.exists())

    def test_computer_without_monitor_has_nothing_to_remove(self):
        mensagens = []
        with patch.object(installer.winreg, "OpenKey", side_effect=FileNotFoundError), \
                patch.object(installer.win32ts, "WTSEnumerateProcesses", return_value=()):
            installer.remover_monitor(mensagens.append)
        self.assertEqual(mensagens, [])

    def test_only_the_monitor_of_the_official_folder_is_closed(self):
        self.monitor()
        outro = r"C:\Outra pasta\GLPI-AgentMonitor-x64.exe"
        self.processos.return_value = ((1, 10, "explorer.exe", None), (1, 20, self.exe.name, None), (2, 30, self.exe.name, None))
        caminhos = {20: str(self.exe).upper(), 30: outro}
        with patch.object(installer.win32security, "AdjustTokenPrivileges"), \
                patch.object(installer.win32api, "OpenProcess", side_effect=lambda _a, _h, pid: Mock(pid=pid)) as abrir, \
                patch.object(installer.win32process, "GetModuleFileNameEx", side_effect=lambda p, _m: caminhos[p.pid]), \
                patch.object(installer.win32event, "WaitForSingleObject"), \
                patch.object(installer.win32api, "TerminateProcess") as encerrar:
            installer.remover_monitor(lambda _: None)
        self.assertEqual([call.args[2] for call in abrir.call_args_list], [20, 30])
        self.assertEqual([call.args[0].pid for call in encerrar.call_args_list], [20])

    def test_partial_failure_is_reported_and_the_other_items_are_removed(self):
        self.monitor()
        original = Path.unlink

        def em_uso(caminho, *args, **kwargs):
            if caminho == self.exe:
                raise PermissionError(13, "em uso", str(caminho), 32)
            return original(caminho, *args, **kwargs)

        mensagens = []
        with patch.object(Path, "unlink", em_uso):
            installer.remover_monitor(mensagens.append)
        self.assertEqual(len(mensagens), 1)
        self.assertIn("executável do GLPI Agent Monitor (código 32)", mensagens[0])
        self.assertIsNone(self.valor(installer.RUN_KEY, "GLPI-AgentMonitor"))
        self.assertFalse(self.atalho.exists())

    def test_apply_configuration_also_removes_the_monitor(self):
        self.monitor()
        installer.aplicar_configuracao(lambda _: None)
        self.registry.assert_called_once_with({}, remover_se_falhar=False)
        self.assertFalse(self.exe.exists())

    def reconfigurar(self, mensagens, erro_ao_iniciar=None):
        """Reexecução com o agente já instalado e o serviço ativo, sem serviço nem MSI reais."""
        self.enterContext(patch.object(installer, "verificar_assinatura_msi"))
        self.enterContext(patch.object(installer, "service_status", return_value=installer.win32service.SERVICE_RUNNING))
        self.enterContext(patch.object(installer, "submit_initial_inventory"))
        scm = self.enterContext(patch.object(installer, "win32service", wraps=installer.win32service))
        scm.OpenSCManager = scm.OpenService = scm.CloseServiceHandle = Mock()
        scm.QueryServiceConfig = Mock(return_value=(None,) * 7 + ("LocalSystem",))
        self.servico = self.enterContext(patch.object(installer, "win32serviceutil"))
        self.servico.StartService.side_effect = erro_ao_iniciar
        self.enterContext(patch.object(installer.subprocess, "run", side_effect=AssertionError("MSI não deveria rodar")))
        installer.install_agent(Path(__file__), "digest", self.config, mensagens.append)

    def test_running_again_with_the_agent_installed_removes_the_monitor(self):
        self.monitor()
        mensagens = []
        self.reconfigurar(mensagens)
        self.assertFalse(self.exe.exists())
        self.assertIn("removido", " ".join(mensagens))
        self.servico.StartService.assert_called_once_with(installer.SERVICE)

    def test_monitor_failure_keeps_the_configuration_and_the_service(self):
        self.monitor()
        mensagens = []
        with patch.object(Path, "unlink", side_effect=PermissionError(13, "em uso", "x", 32)):
            self.reconfigurar(mensagens)
        self.registry.assert_called_once()
        self.servico.StartService.assert_called_once_with(installer.SERVICE)
        self.assertIn("Não foi possível remover", " ".join(mensagens))
        self.assertIn("Serviço em execução", mensagens[-1])

    def test_configuration_failure_restarts_the_service(self):
        self.monitor()
        self.registry.side_effect = ValueError("não confirmada")
        with self.assertRaisesRegex(ValueError, "não confirmada"):
            self.reconfigurar([])
        self.servico.StartService.assert_called_once_with(installer.SERVICE)

    def test_service_that_does_not_restart_keeps_the_configuration_error(self):
        self.monitor()
        self.registry.side_effect = ValueError("não confirmada")
        mensagens = []
        with self.assertRaisesRegex(ValueError, "não confirmada"):
            self.reconfigurar(mensagens, installer.pywintypes.error(1058, "StartService", "desativado"))
        self.assertIn("está parado (código 1058)", mensagens[-1])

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
        self.assertEqual(popen.call_args.args[0][2:], ["--force", "--full", "--logger=stderr"])
        # Interrompido no meio do envio: o estado gravado pelo agente não pode deixar o próximo ciclo parcial.
        self.assertFalse(self.estado.exists())

    def test_inventory_exit_does_not_confirm_receipt(self):
        popen = installer.subprocess.Popen
        sent = "[info] running task Inventory\n"
        for code, output, expected in ((0, sent, "Confirme no GLPI"), (1, sent, "código 1"),
                                       (0, sent + "[error] [http client] server error", "não foi confirmado"),
                                       (0, "[info] sending contact request", "não foi confirmado")):
            # Um processo real no lugar do agente, que termina com código 0 mesmo quando o envio falha.
            script = f"import sys; sys.stderr.write({output!r}); sys.exit({code})"
            with self.subTest(code=code, output=output), patch.object(Path, "is_file", return_value=True), \
                    patch.object(installer.subprocess, "Popen",
                                 side_effect=lambda _, **kwargs: popen([sys.executable, "-c", script], **kwargs)):
                self.estado.parent.mkdir(parents=True, exist_ok=True)
                self.estado.write_text("{}", encoding="utf-8")
                messages = []
                installer.submit_initial_inventory(messages.append)
                self.assertIn(expected, messages[-1])
                self.assertNotIn("server error", " ".join(messages))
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
                installer.configure_registry({"tag": "AREA-01"}, **kwargs)
        return remover

    def test_unconfirmed_installation_removes_credentials(self):
        self.configurar().assert_called_once()

    def test_unconfirmed_apply_mode_keeps_credentials(self):
        self.configurar(remover_se_falhar=False).assert_not_called()
