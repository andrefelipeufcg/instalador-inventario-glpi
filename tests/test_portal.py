import json
import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from authlib.integrations.flask_client.apps import FlaskOAuth2App

from portal.app import create_app

ORIGIN = "https://portal.example.test"


class PairingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        env = {"PROVISIONING_URL": ORIGIN, "PROVISION_POLICY": str(self.folder / "policy"),
               "PROVISION_DB": str(self.folder / "db"), "PROVISION_SECRETS_DIR": directory.name,
               "GLPI_SERVER": "https://inventory.example.test/front/inventory.php",
               "GOOGLE_CLIENT_ID": "test", "GOOGLE_WORKSPACE_DOMAIN": "example.test"}
        self.env = self.enterContext(patch.dict(os.environ, env))
        (self.folder / "session-key").write_text("x" * 48)
        (self.folder / "google-client-secret").write_text("fixture")
        (self.folder / "sti.json").write_text('{"client_id":"sti","client_secret":"fake-sti"}')
        (self.folder / "cfp.json").write_text('{"client_id":"cfp","client_secret":"fake-cfp"}')
        self.policy = {"technicians": {"tech": ["STI-SEPLAN", "STI-PRGAF"], "other": ["CFP"]},
                       "destinations": {tag: {"credential": tag.split("-")[0].lower(), "label": tag}
                                        for tag in ("STI-SEPLAN", "STI-PRGAF", "CFP")}}
        (self.folder / "policy").write_text(json.dumps(self.policy))
        self.app = create_app()
        self.client = self.app.test_client()
        self.sign_in("tech")

    def sign_in(self, subject):
        with self.client.session_transaction(base_url=ORIGIN) as session:
            session.update(sub=subject, csrf="fixture")

    def post(self, route, **kwargs):
        return self.client.post(route, base_url=ORIGIN, **kwargs)

    def pair(self):
        res = self.post("/api/requests", json={"machine": "PC-012"})
        self.assertEqual(res.status_code, 201)
        self.assertNotIn("secret", res.get_data(as_text=True))
        return res.json

    def approve(self, pair, tag):
        return self.post("/approve", data={"csrf": "fixture", "code": pair["code"].replace("-", ""), "destination": tag})

    def claim(self, pair):
        return self.app.test_client().post("/api/claim", base_url=ORIGIN,
                                           headers={"Authorization": "Bearer " + pair["device"]})

    def test_three_destinations(self):
        for sub, tag, secret in (("tech", "STI-SEPLAN", "fake-sti"), ("tech", "STI-PRGAF", "fake-sti"),
                                 ("other", "CFP", "fake-cfp")):
            self.sign_in(sub)
            pair = self.pair()
            self.assertEqual(self.claim(pair).status_code, 202)
            review = self.post("/review", data={"code": pair["code"], "csrf": "fixture"})
            self.assertIn("PC-012", review.get_data(as_text=True))
            self.assertEqual(self.approve(pair, tag).status_code, 200)
            res = self.claim(pair)
            self.assertEqual((res.json["tag"], res.json["client_secret"]), (tag, secret))
            self.assertEqual(res.headers["Cache-Control"], "no-store")
            self.assertEqual(self.claim(pair).status_code, 410)

    def test_permission_csrf_and_wrong_device(self):
        pair = self.pair()
        self.assertEqual(self.approve(pair, "CFP").status_code, 403)
        self.assertEqual(self.post("/approve", data={"code": pair["code"], "destination": "STI-SEPLAN"}).status_code, 403)
        self.assertEqual(self.claim({"device": pair["code"]}).status_code, 401)
        self.assertEqual(self.claim({"device": "a" * 43}).status_code, 410)
        self.assertEqual(self.claim(pair).status_code, 202)

    def test_google_callback_checks_workspace_and_verified_identity(self):
        for hosted, verified, expected in (("other.test", True, 403), ("example.test", False, 403),
                                           ("example.test", True, 302)):
            profile = {"sub": "tech", "hd": hosted, "email_verified": verified}
            with patch.object(FlaskOAuth2App, "authorize_access_token", return_value={"userinfo": profile}):
                response = self.client.get("/callback", base_url=ORIGIN)
            self.assertEqual(response.status_code, expected)
            with self.client.session_transaction(base_url=ORIGIN) as session:
                self.assertEqual(session.get("sub"), "tech" if expected == 302 else None)

    def test_expired_and_revoked(self):
        pair = self.pair()
        with closing(sqlite3.connect(self.folder / "db")) as conn, conn:
            conn.execute("UPDATE requests SET expires=0")
        self.assertEqual(self.approve(pair, "STI-PRGAF").status_code, 409)
        self.assertEqual(self.claim(pair).status_code, 410)
        pair = self.pair()
        self.approve(pair, "STI-PRGAF")
        self.policy["technicians"].clear()
        (self.folder / "policy").write_text(json.dumps(self.policy))
        self.assertEqual(self.claim(pair).status_code, 403)

    def test_single_claim_under_concurrency_and_recoverable_missing_secret(self):
        pair = self.pair()
        self.approve(pair, "STI-PRGAF")
        key = self.folder / "sti.json"
        original = key.read_bytes()
        key.unlink()
        self.assertEqual(self.claim(pair).status_code, 503)
        key.write_bytes(original)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.claim(pair).status_code, range(2)))
        self.assertEqual(sorted(results), [200, 410])

