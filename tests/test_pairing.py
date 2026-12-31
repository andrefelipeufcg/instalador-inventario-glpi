import ast
import io
import json
import socket
import ssl
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

from pairing import agent_settings, obtain_config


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

    def failure(self, error):
        with patch("pairing.build_opener") as opener:
            opener.return_value.open.side_effect = error
            with self.assertRaises(ValueError) as raised:
                obtain_config("https://glpi.test/plugins/x", lambda _: None, lambda: False)
        return str(raised.exception)

    def test_certificate_failure_has_the_same_message_on_every_system(self):
        antigo = ssl.SSLError(1, "certificate verify failed")  # Python 3.6 não tem SSLCertVerificationError.
        antigo.reason = "CERTIFICATE_VERIFY_FAILED"
        for error in (URLError(antigo), URLError(ssl.CertificateError("nome diferente")), ssl.CertificateError("nome diferente")):
            with self.subTest(error=error):
                message = self.failure(error)
                self.assertIn("Não foi possível validar o certificado TLS.", message)
                self.assertNotIn("Windows", message)

    def test_connection_timeout_differs_from_response_timeout(self):
        # O urllib só envolve em URLError a falha ao conectar; a espera pela resposta gera o timeout direto.
        conexao = self.failure(URLError(socket.timeout("timed out")))
        self.assertIn("Não foi possível abrir a conexão em 12 segundos", conexao)
        self.assertIn("firewall", conexao)
        self.assertIn("não respondeu em 12 segundos", self.failure(socket.timeout("timed out")))

    def test_informed_machine_name_is_sent_and_shown(self):
        created = self.reply(b'{"device":"d","code":"ABCDE-FGH23","expires_in":600}', 201)
        shown = []
        with patch("pairing.build_opener") as opener, patch("pairing.time.sleep"):
            opener.return_value.open.side_effect = [created, self.reply(b'{"tag":"t"}', 200)]
            obtain_config("https://glpi.test/plugins/x", lambda _: None, lambda: False, lambda *args: shown.append(args), "servidor-01")
        self.assertEqual(json.loads(opener.return_value.open.call_args_list[0].args[0].data), {"machine": "servidor-01"})
        self.assertEqual(shown, [("ABCDE-FGH23", "https://glpi.test/plugins/x", "servidor-01")])

    def test_computer_uuid_is_sent_only_when_it_identifies_the_computer(self):
        valid = "4C4C4544-0000-4000-8000-000000000001"
        for uuid, sent in ((valid, {"uuid": valid}), ("", {}), ("Not Specified", {}), (valid + "\n", {}),
                           ("00000000-0000-0000-0000-000000000000", {})):
            with self.subTest(uuid=uuid), patch("pairing.build_opener") as opener, patch("pairing.time.sleep"):
                opener.return_value.open.side_effect = [
                    self.reply(b'{"device":"d","code":"ABCDE-FGH23","expires_in":600}', 201), self.reply(b'{"tag":"t"}', 200)]
                obtain_config("https://glpi.test/plugins/x", lambda _: None, lambda: False, machine="PC-01", uuid=uuid)
                self.assertEqual(json.loads(opener.return_value.open.call_args_list[0].args[0].data), {"machine": "PC-01", **sent})

    def test_shared_code_keeps_the_syntax_of_python_3_6(self):
        for name in ("pairing.py", "linux/instalador.py"):
            source = (Path(__file__).resolve().parent.parent / name).read_text(encoding="utf-8")
            ast.parse(source, name, feature_version=(3, 6))

    def test_configuration_from_glpi_is_validated(self):
        config = {"server": "https://glpi.test/front/inventory.php", "tag": "1", "client_id": "c", "client_secret": "s"}
        self.assertEqual(agent_settings(config)["oauth-client-secret"], "s")
        for name, value in (("server", "http://glpi.test"), ("tag", " "), ("client_id", "a,b"), ("client_secret", "a\nb"), ("tag", None)):
            with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                agent_settings({**config, name: value})

    def reply(self, payload, status):
        response = MagicMock()
        response.__enter__.return_value.status = status
        response.__enter__.return_value.read.return_value = payload
        return response

    def refused(self, reason, retry="30"):
        body = io.BytesIO(('{"error":429,"reason":"%s"}' % reason).encode())
        return HTTPError("https://glpi.test/api/requests", 429, "Too Many Requests", {"Retry-After": retry}, body)

    def run_pairing(self, replies, messages):
        with patch("pairing.build_opener") as opener, patch("pairing.time.sleep") as sleep:
            opener.return_value.open.side_effect = replies
            try:
                return obtain_config("https://glpi.test/plugins/x", messages.append, lambda: False)
            finally:
                self.calls = opener.return_value.open.call_count
                self.slept = sum(call.args[0] for call in sleep.call_args_list)

    def test_refused_request_waits_and_retries(self):
        messages = []
        created = self.reply(b'{"device":"d","code":"ABCDE-FGH23","expires_in":1800}', 201)
        claimed = self.reply(b'{"tag":"t"}', 200)
        config = self.run_pairing([self.refused("rate_limit"), created, claimed], messages)
        self.assertEqual((config["tag"], self.calls), ("t", 3))
        self.assertGreaterEqual(self.slept, 30)
        self.assertIn("Nova tentativa", messages[0])
        self.assertIn("30 minutos", " ".join(messages))

    def test_retries_are_limited_and_report_the_reason(self):
        with self.assertRaisesRegex(ValueError, "fila de aprovação do GLPI está cheia"):
            self.run_pairing([self.refused("queue_full") for _ in range(4)], [])
        self.assertEqual(self.calls, 4)

    def test_busy_server_while_waiting_does_not_end_the_request(self):
        created = self.reply(b'{"device":"d","code":"ABCDE-FGH23","expires_in":600}', 201)
        claimed = self.reply(b'{"tag":"t"}', 200)
        config = self.run_pairing([created, self.refused("rate_limit", "5"), claimed], [])
        self.assertEqual((config["tag"], self.calls), ("t", 3))

    def test_temporary_server_errors_while_waiting_do_not_end_the_request(self):
        created = self.reply(b'{"device":"d","code":"ABCDE-FGH23","expires_in":600}', 201)
        claimed = self.reply(b'{"tag":"t"}', 200)
        errors = [HTTPError("https://glpi.test/api/claim", code, "Erro", {}, None) for code in (500, 503)]
        config = self.run_pairing([created, *errors, claimed], [])
        self.assertEqual((config["tag"], self.calls), ("t", 4))

    def test_persistent_server_error_ends_the_wait_within_minutes(self):
        created = self.reply(b'{"device":"d","code":"ABCDE-FGH23","expires_in":3600}', 201)
        errors = [HTTPError("https://glpi.test/api/claim", 500, "Erro", {}, None) for _ in range(200)]
        clock, messages = [0.0], []

        def sleep(seconds):
            clock[0] += seconds

        with patch("pairing.build_opener") as opener, patch("pairing.time.sleep", side_effect=sleep), \
                patch("pairing.time.monotonic", side_effect=lambda: clock[0]):
            opener.return_value.open.side_effect = [created, *errors]
            with self.assertRaisesRegex(ValueError, "5 minutos seguidos"):
                obtain_config("https://glpi.test/plugins/x", messages.append, lambda: False)
        self.assertLess(clock[0], 400)
        self.assertEqual(sum("erro 500" in m for m in messages), 1)
