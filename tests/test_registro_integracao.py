"""Grava no Registro real (HKLM). Execute só em Windows Sandbox ou VM descartável, como administrador:

    set INTEGRACAO_REGISTRO=1
    python -m unittest discover -s tests -p test_registro_integracao.py -v
"""
import os
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

if os.name == "nt":
    import winreg
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "windows"))
    import glpi_installer as installer
    import win32security

HABILITADO = os.name == "nt" and os.environ.get("INTEGRACAO_REGISTRO") == "1"
ACESSO = winreg.KEY_WOW64_64KEY if os.name == "nt" else 0


@unittest.skipUnless(HABILITADO, "Grava no Registro: só em ambiente descartável")
class RegistroIntegracao(unittest.TestCase):
    def setUp(self):
        self.key = rf"SOFTWARE\Instalador-GLPI-Teste-{uuid.uuid4().hex}"
        self.enterContext(patch.object(installer, "KEY", self.key))
        self.addCleanup(self.apagar)
        self.settings = installer.agent_settings({
            "tag": "TESTE-AA", "server": "https://glpi.example.invalid/front/inventory.php",
            "client_id": "id-ficticio", "client_secret": "segredo-ficticio"})

    def apagar(self):
        try:
            installer.win32api.RegDeleteTree(winreg.HKEY_LOCAL_MACHINE, self.key)
        except installer.pywintypes.error as exc:
            if exc.winerror != 2:
                raise

    def criar_chave_herdada(self):
        """Chave com a permissão herdada de HKLM\\SOFTWARE."""
        with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, self.key, 0, winreg.KEY_ALL_ACCESS | ACESSO) as key:
            winreg.SetValueEx(key, "server", 0, winreg.REG_SZ, "https://anterior.example.invalid/")
            winreg.SetValueEx(key, "logfile", 0, winreg.REG_SZ, r"C:\Program Files\GLPI-Agent\logs\glpi-agent.log")
            winreg.SetValueEx(key, "oauth-client-secret", 0, winreg.REG_SZ, "segredo-anterior")
            winreg.SetValueEx(key, "lista", 0, winreg.REG_MULTI_SZ, ["a", "b"])
            winreg.SetValueEx(key, "numero", 0, winreg.REG_DWORD, 7)
            with winreg.CreateKeyEx(key, "Installer", 0, winreg.KEY_ALL_ACCESS) as sub:
                winreg.SetValueEx(sub, "Version", 0, winreg.REG_SZ, "1.21")
            with winreg.CreateKeyEx(key, r"Monitor\Interna", 0, winreg.KEY_ALL_ACCESS) as sub:
                winreg.SetValueEx(sub, "valor", 0, winreg.REG_BINARY, b"\x01\x02")

    def valor(self, nome, subchave=""):
        caminho = rf"{self.key}\{subchave}" if subchave else self.key
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, caminho, 0, winreg.KEY_READ | ACESSO) as key:
            return winreg.QueryValueEx(key, nome)

    def sddl(self, subchave=""):
        caminho = rf"{self.key}\{subchave}" if subchave else self.key
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, caminho, 0, winreg.KEY_READ | ACESSO) as key:
            sd = installer._seguranca(int(key))
        return win32security.ConvertSecurityDescriptorToStringSecurityDescriptor(
            sd, win32security.SDDL_REVISION_1,
            win32security.OWNER_SECURITY_INFORMATION | win32security.DACL_SECURITY_INFORMATION)

    def test_absent_key_is_created_protected_with_settings(self):
        installer.configure_registry(self.settings)
        self.assertTrue(installer._conferir_chave(self.settings))
        self.assertNotIn(";BU)", self.sddl())
        self.assertEqual(self.valor("oauth-client-secret"), ("segredo-ficticio", winreg.REG_SZ))

    def test_preparation_without_settings_only_creates_protected_key(self):
        installer.configure_registry({})
        self.assertTrue(installer._conferir_chave({}))
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, self.key, 0, winreg.KEY_READ | ACESSO) as key:
            self.assertEqual(winreg.QueryInfoKey(key)[:2], (0, 0))

    def test_existing_key_is_recreated_keeping_values_and_subkeys(self):
        self.criar_chave_herdada()
        self.assertIn(";BU)", self.sddl())
        installer.configure_registry(self.settings)
        self.assertTrue(installer._conferir_chave(self.settings))
        self.assertEqual(self.valor("logfile")[0], r"C:\Program Files\GLPI-Agent\logs\glpi-agent.log")
        self.assertEqual(self.valor("lista"), (["a", "b"], winreg.REG_MULTI_SZ))
        self.assertEqual(self.valor("numero"), (7, winreg.REG_DWORD))
        self.assertEqual(self.valor("server")[0], self.settings["server"])
        self.assertEqual(self.valor("oauth-client-secret")[0], "segredo-ficticio")
        self.assertEqual(self.valor("Version", "Installer")[0], "1.21")
        self.assertEqual(self.valor("valor", r"Monitor\Interna"), (b"\x01\x02", winreg.REG_BINARY))
        for subchave in ("", "Installer", r"Monitor\Interna"):
            with self.subTest(subchave=subchave):
                self.assertNotIn(";BU)", self.sddl(subchave))
                self.assertNotIn(";AU)", self.sddl(subchave))

    def test_protected_key_is_kept_without_recreation(self):
        installer.configure_registry(self.settings)
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, self.key, 0, winreg.KEY_READ | ACESSO) as aberta:
            installer.configure_registry({**self.settings, "tag": "TESTE-02"})
            self.assertEqual(winreg.QueryValueEx(aberta, "tag")[0], "TESTE-02")

    def test_failure_before_commit_keeps_previous_state(self):
        self.criar_chave_herdada()
        antes = self.sddl()
        original = installer.win32api.RegSetValueEx

        def falhar(key, nome, *args):
            if nome == "oauth-client-secret":
                raise installer.pywintypes.error(5, "RegSetValueEx", "Acesso negado")
            return original(key, nome, *args)

        with patch.object(installer.win32api, "RegSetValueEx", side_effect=falhar):
            with self.assertRaises(installer.pywintypes.error):
                installer.configure_registry(self.settings)
        self.assertEqual(self.sddl(), antes)
        self.assertEqual(self.valor("oauth-client-secret")[0], "segredo-anterior")
        self.assertEqual(self.valor("server")[0], "https://anterior.example.invalid/")
        with self.assertRaises(FileNotFoundError):
            self.valor("tag")

    def test_unconfirmed_installation_removes_credentials(self):
        with patch.object(installer, "_conferir_chave", return_value=False):
            with self.assertRaisesRegex(ValueError, "não foi confirmada") as erro:
                installer.configure_registry(self.settings)
        self.assertNotIn("segredo-ficticio", str(erro.exception))
        self.assertNotIn("id-ficticio", str(erro.exception))
        for nome in ("oauth-client-id", "oauth-client-secret"):
            with self.subTest(nome=nome), self.assertRaises(FileNotFoundError):
                self.valor(nome)

    def test_apply_mode_keeps_values(self):
        self.criar_chave_herdada()
        installer.aplicar_configuracao(lambda _: None)
        self.assertTrue(installer._conferir_chave({}))
        self.assertEqual(self.valor("oauth-client-secret")[0], "segredo-anterior")
        self.assertEqual(self.valor("Version", "Installer")[0], "1.21")

    def test_apply_mode_does_not_create_the_key(self):
        with self.assertRaises(FileNotFoundError):
            installer.aplicar_configuracao(lambda _: None)
        with self.assertRaises(FileNotFoundError):
            self.valor("server")

    def test_unconfirmed_apply_mode_keeps_credentials(self):
        self.criar_chave_herdada()
        with patch.object(installer, "_conferir_chave", return_value=False):
            with self.assertRaises(installer.ConfiguracaoNaoConfirmada):
                installer.aplicar_configuracao(lambda _: None)
        self.assertEqual(self.valor("oauth-client-secret")[0], "segredo-anterior")
