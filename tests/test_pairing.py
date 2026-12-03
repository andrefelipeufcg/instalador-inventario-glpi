import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from pairing import obtain_config


class PairingTests(unittest.TestCase):
    def test_test_address_reports_configuration_without_network_access(self):
        with patch("pairing.build_opener") as opener:
            with self.assertRaisesRegex(ValueError, "endereço fictício de teste"):
                obtain_config("https://teste.example.invalid", lambda _: None, lambda: False)
            opener.assert_not_called()

    def test_http_403_on_request_creation_is_not_reported_as_expired(self):
        error = HTTPError("https://glpi.test/api/requests", 403, "Forbidden", {}, None)
        with patch("pairing.build_opener") as opener:
            opener.return_value.open.side_effect = error
            with self.assertRaisesRegex(ValueError, "HTTP 403"):
                obtain_config("https://glpi.test/plugins/instaladorinventario", lambda _: None, lambda: False)

    def test_http_410_while_waiting_means_expired(self):
        created = MagicMock()
        created.__enter__.return_value.status = 201
        created.__enter__.return_value.read.return_value = b'{"device":"d","code":"ABCDE-FGH23","expires_in":600}'
        gone = HTTPError("https://glpi.test/api/claim", 410, "Gone", {}, None)
        with patch("pairing.build_opener") as opener, patch("pairing.time.sleep"):
            opener.return_value.open.side_effect = [created, gone]
            with self.assertRaisesRegex(ValueError, "expirada"):
                obtain_config("https://glpi.test/plugins/instaladorinventario", lambda _: None, lambda: False)

