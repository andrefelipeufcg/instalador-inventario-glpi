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

    def test_claim_sends_device_key_in_body_and_header(self):
        def reply(payload, status):
            response = MagicMock()
            response.__enter__.return_value.status = status
            response.__enter__.return_value.read.return_value = payload
            return response
        created = reply(b'{"device":"KEY","code":"ABCDE-FGH23","expires_in":600}', 201)
        claimed = reply(b'{"server":"s","tag":"t","client_id":"c","client_secret":"x"}', 200)
        with patch("pairing.build_opener") as opener, patch("pairing.time.sleep"):
            opener.return_value.open.side_effect = [created, claimed]
            config = obtain_config("https://glpi.test/plugins/instaladorinventario", lambda _: None, lambda: False)
        request = opener.return_value.open.call_args_list[1].args[0]
        self.assertEqual(config["tag"], "t")
        self.assertIn(b'"device": "KEY"', request.data)
        self.assertEqual(request.get_header("Authorization"), "Bearer KEY")

    def test_http_410_while_waiting_means_expired(self):
        created = MagicMock()
        created.__enter__.return_value.status = 201
        created.__enter__.return_value.read.return_value = b'{"device":"d","code":"ABCDE-FGH23","expires_in":600}'
        gone = HTTPError("https://glpi.test/api/claim", 410, "Gone", {}, None)
        with patch("pairing.build_opener") as opener, patch("pairing.time.sleep"):
            opener.return_value.open.side_effect = [created, gone]
            with self.assertRaisesRegex(ValueError, "expirada"):
                obtain_config("https://glpi.test/plugins/instaladorinventario", lambda _: None, lambda: False)

