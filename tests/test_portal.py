import json
import os
import sqlite3
import tempfile
import time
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
        for name in ("sti-aa", "sti-ab", "cfp"):
            (self.folder / f"{name}.json").write_text(json.dumps({"client_id": name, "client_secret": "fake-" + name}))
        self.policy = {"technicians": {"tech": ["STI-AA", "STI-AB"], "other": ["CFP"]},
                       "destinations": {"STI": {"label": "STI", "blocks": {
                           "STI-AA": {"label": "Bloco AA", "credential": "sti-aa"},
                           "STI-AB": {"label": "Bloco AB", "credential": "sti-ab"}}},
                           "CFP": {"label": "CFP", "credential": "cfp"}}}
        (self.folder / "policy").write_text(json.dumps(self.policy))
        self.app = create_app()
        self.client = self.app.test_client()
        self.sign_in("tech")

    def sign_in(self, subject):
        with self.client.session_transaction(base_url=ORIGIN) as session:
            session.update(sub=subject, csrf="fixture", login_at=time.time())

    def post(self, route, **kwargs):
        return self.client.post(route, base_url=ORIGIN, **kwargs)

    def pair(self):
        res = self.post("/api/requests", json={"machine": "PC-012"})
        self.assertEqual(res.status_code, 201)
        self.assertNotIn("secret", res.get_data(as_text=True))
        return res.json

    def aprove(self, pair, tag):
        return self.post("/aprove", data={"csrf": "fixture", "code": pair["code"].replace("-", ""), "destination": tag})

    def review(self, pair, **extra):
        return self.post("/review", data={"code": pair["code"], "csrf": "fixture", **extra})

    def claim(self, pair):
        return self.app.test_client().post("/api/claim", base_url=ORIGIN,
                                           headers={"Authorization": "Bearer " + pair["device"]})

    def test_three_destinations(self):
        for sub, tag, secret in (("tech", "STI-AA", "fake-sti-aa"), ("tech", "STI-AB", "fake-sti-ab"),
                                 ("other", "CFP", "fake-cfp")):
            self.sign_in(sub)
            pair = self.pair()
            self.assertEqual(self.claim(pair).status_code, 202)
            review = self.post("/review", data={"code": pair["code"], "csrf": "fixture"})
            self.assertIn("PC-012", review.get_data(as_text=True))
            self.assertEqual(self.aprove(pair, tag).status_code, 200)
            res = self.claim(pair)
            self.assertEqual((res.json["tag"], res.json["client_secret"]), (tag, secret))
            self.assertEqual(res.headers["Cache-Control"], "no-store")
            self.assertEqual(self.claim(pair).status_code, 410)

    def test_permission_csrf_and_wrong_device(self):
        pair = self.pair()
        self.assertEqual(self.aprove(pair, "CFP").status_code, 403)
        self.assertEqual(self.post("/aprove", data={"code": pair["code"], "destination": "STI-AA"}).status_code, 403)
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
        self.assertEqual(self.aprove(pair, "STI-AB").status_code, 409)
        self.assertEqual(self.claim(pair).status_code, 410)
        pair = self.pair()
        self.aprove(pair, "STI-AB")
        self.policy["technicians"].clear()
        (self.folder / "policy").write_text(json.dumps(self.policy))
        self.assertEqual(self.claim(pair).status_code, 403)

    def test_single_claim_under_concurrency_and_recoverable_missing_secret(self):
        pair = self.pair()
        self.aprove(pair, "STI-AB")
        key = self.folder / "sti-ab.json"
        original = key.read_bytes()
        key.unlink()
        self.assertEqual(self.claim(pair).status_code, 503)
        key.write_bytes(original)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.claim(pair).status_code, range(2)))
        self.assertEqual(sorted(results), [200, 410])



    def test_logout_ends_session(self):
        self.assertEqual(self.post("/logout", data={"csrf": "fixture"}).status_code, 302)
        page = self.client.get("/", base_url=ORIGIN).get_data(as_text=True)
        self.assertIn("/login", page)

    def test_session_has_maximum_age(self):
        with self.client.session_transaction(base_url=ORIGIN) as session:
            session["login_at"] = time.time() - 9 * 3600
        page = self.client.get("/", base_url=ORIGIN).get_data(as_text=True)
        self.assertIn("/login", page)

    def test_area_then_block_selection(self):
        pair = self.pair()
        page = self.review(pair).get_data(as_text=True)
        self.assertIn('name="area"', page)
        page = self.review(pair, area="STI").get_data(as_text=True)
        self.assertIn("STI-AA", page)
        self.assertIn("STI-AB", page)
        self.assertEqual(self.review(pair, area="CFP").status_code, 403)
        self.sign_in("other")
        page = self.review(pair, area="CFP").get_data(as_text=True)
        self.assertIn('name="destination" value="CFP"', page)

    def test_area_name_is_not_a_destination_and_blocks_are_isolated(self):
        pair = self.pair()
        self.assertEqual(self.aprove(pair, "STI").status_code, 403)
        self.policy["technicians"]["tech"] = ["STI-AA"]
        (self.folder / "policy").write_text(json.dumps(self.policy))
        self.assertEqual(self.aprove(pair, "STI-AB").status_code, 403)
        self.assertEqual(self.aprove(pair, "STI-AA").status_code, 200)
        self.assertEqual(self.claim(pair).json["client_secret"], "fake-sti-aa")

    def test_legacy_flat_destinations_still_work(self):
        self.policy["destinations"] = {"CFP": {"label": "CFP", "credential": "cfp"}}
        self.policy["technicians"]["tech"] = ["CFP"]
        (self.folder / "policy").write_text(json.dumps(self.policy))
        pair = self.pair()
        self.assertEqual(self.aprove(pair, "CFP").status_code, 200)
        self.assertEqual(self.claim(pair).json["client_secret"], "fake-cfp")


    def test_link_with_code_opens_area_selection_without_changing_state(self):
        pair = self.pair()
        code = pair["code"]
        for path in ("/aprove", "/"):
            with self.subTest(path=path):
                page = self.client.get(path, query_string={"codigo": code}, base_url=ORIGIN).get_data(as_text=True)
                self.assertIn("PC-012", page)
                self.assertIn('name="area"', page)
        self.assertEqual(self.claim(pair).status_code, 202)
        bad = self.client.get("/?codigo=<script>", base_url=ORIGIN)
        self.assertEqual(bad.status_code, 200)
        self.assertNotIn("PC-012", bad.get_data(as_text=True))
        unknown = self.client.get("/?codigo=AAAAA-AAAAA", base_url=ORIGIN)
        self.assertEqual(unknown.status_code, 404)

    def test_signed_out_link_keeps_code_through_login(self):
        with self.client.session_transaction(base_url=ORIGIN) as session:
            session.clear()
        page = self.client.get("/?codigo=ABCDE-FGH23", base_url=ORIGIN).get_data(as_text=True)
        self.assertIn("/login?codigo=ABCDEFGH23", page)
        profile = {"sub": "tech", "hd": "example.test", "email_verified": True}
        self.client.get("/login?codigo=ABCDE-FGH23", base_url=ORIGIN)
        with patch.object(FlaskOAuth2App, "authorize_access_token", return_value={"userinfo": profile}):
            response = self.client.get("/callback", base_url=ORIGIN)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/?codigo=ABCDEFGH23"))
