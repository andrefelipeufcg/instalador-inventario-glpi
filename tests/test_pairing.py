import unittest
from unittest.mock import patch

from pairing import obtain_config


class PairingTests(unittest.TestCase):
    def test_test_address_reports_configuration_without_network_access(self):
        with patch("pairing.build_opener") as opener:
            with self.assertRaisesRegex(ValueError, "endereço fictício de teste"):
                obtain_config("https://teste.example.invalid", lambda _: None, lambda: False)
            opener.assert_not_called()

