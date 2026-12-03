import os
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

if os.name == "nt":
    import glpi_installer as installer


@unittest.skipUnless(os.name == "nt", "Requer Windows")
class WindowsTests(unittest.TestCase):
    def setUp(self):
        self.config = {"tag": "STI-SEPLAN", "server": "https://glpi.example.test/front/inventory.php",
                       "client_id": "client", "client_secret": "fake-sensitive"}

    def test_invalid_target(self):
        for bad in ("http://glpi.example.test", "https://u:p@glpi.example.test", "https://a,https://b"):
            with self.assertRaises(ValueError):
                installer.agent_settings({**self.config, "server": bad})

    def test_msi_does_not_receive_credentials(self):
        with patch.object(installer, "service_status", return_value=None), patch.object(installer, "verificar_assinatura_msi"), patch.object(installer.subprocess, "run") as run:
            run.return_value.returncode = 1603
            with self.assertRaisesRegex(ValueError, "1603"):
                installer.install_agent(Path("sample.msi"), "digest", self.config, lambda _: None)
            args = run.call_args.args[0]
            self.assertIn("RUNNOW=0", args)
            self.assertFalse(any("fake-sensitive" in arg or "OAUTH" in arg for arg in args))

    def test_registry_properties(self):
        pairs = installer.agent_settings(self.config)
        self.assertEqual(pairs["tag"], self.config["tag"])
        self.assertEqual(pairs["oauth-client-secret"], self.config["client_secret"])
        self.assertEqual(pairs["no-ssl-check"], "0")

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
        self.assertEqual(winreg.QueryValueEx(key, "tag")[0], "STI-SEPLAN")
        self.assertEqual(winreg.QueryValueEx(key, "oauth-client-secret")[0], "fake-sensitive")

