import os
import unittest
from unittest.mock import Mock, patch

if os.name == "nt":
    import main as installer


@unittest.skipUnless(os.name == "nt", "Requer Windows")
class SilentTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(installer.sys, "argv", ["InstaladorGLPI.exe", "--silent"]))
        self.ui = self.enterContext(patch.object(installer, "QApplication"))
        self.admin = self.enterContext(patch.object(installer.ctypes.windll.shell32, "IsUserAnAdmin", return_value=1))
        self.msi = Mock()
        self.portal = "https://glpi.test/plugins/instaladorinventarioplugin"
        self.public = self.enterContext(patch.object(installer, "public_config", return_value=(self.portal, self.msi, "hash")))
        self.pair = self.enterContext(patch.object(installer, "obtain_config", return_value={"tag": "STI-BB"}))
        self.install = self.enterContext(patch.object(installer, "install_agent"))
        self.addCleanup(self.ui.assert_not_called)

    def test_silent_uses_the_same_installation_after_authorization(self):
        steps = Mock()
        steps.attach_mock(self.pair, "pair")
        steps.attach_mock(self.install, "install")
        self.assertEqual(installer.main(), 0)
        self.assertEqual([call[0] for call in steps.mock_calls], ["pair", "install"])
        self.assertEqual(self.install.call_args.args[:3], (self.msi, "hash", {"tag": "STI-BB"}))

    def test_without_elevation_does_not_request_authorization(self):
        self.admin.return_value = 0
        self.assertEqual(installer.main(), 2)
        self.public.assert_not_called()
        self.pair.assert_not_called()
        self.install.assert_not_called()

    def test_failed_pairing_does_not_install(self):
        self.pair.side_effect = ValueError("Solicitacao expirada")
        self.assertEqual(installer.main(), 3)
        self.install.assert_not_called()

    def test_installation_failure_has_distinct_exit_code(self):
        self.install.side_effect = OSError()
        self.assertEqual(installer.main(), 4)