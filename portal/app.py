"""Portal de autorização de instalações. As credenciais ficam montadas no servidor."""
import hashlib
import json
import logging
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from authlib.integrations.flask_client import OAuth
from authlib.integrations.base_client.errors import OAuthError
from flask import Flask, abort, redirect, render_template, request, session, url_for

TTL = 600
SESSION_MAX_AGE = 8 * 3600
ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def clean_code(value):
    value = (value or "").upper().replace("-", "").strip()
    return value if re.fullmatch(r"[A-Z0-9]{10}", value) else ""


def create_app():
    app = Flask(__name__)
    app.logger.setLevel(logging.INFO)
    folder = Path(os.environ["PROVISION_SECRETS_DIR"])
    def read_secret(name):
        return (folder / name).read_text(encoding="utf-8-sig").strip()

    origin = os.environ["PROVISIONING_URL"].rstrip("/")
    url = urlsplit(origin)
    if url.scheme != "https" or not url.hostname or url.path or url.query or url.fragment or url.username:
        raise ValueError("PROVISIONING_URL precisa ser uma origem HTTPS.")
    app.secret_key = read_secret("session-key")
    if len(app.secret_key) < 32:
        raise ValueError("Use uma chave aleatória de pelo menos 32 caracteres.")
    app.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SAMESITE="Lax", PERMANENT_SESSION_LIFETIME=timedelta(minutes=30),
                      MAX_CONTENT_LENGTH=4096, TRUSTED_HOSTS=[url.hostname])
    domain = os.environ["GOOGLE_WORKSPACE_DOMAIN"].lower()
    policy_path = Path(os.environ["PROVISION_POLICY"])
    db_path = Path(os.environ["PROVISION_DB"])
    oauth = OAuth(app)
    google = oauth.register("google", client_id=os.environ["GOOGLE_CLIENT_ID"],
                            client_secret=read_secret("google-client-secret"),
                            server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
                            client_kwargs={"scope": "openid email"})
    def database():
        conn = sqlite3.connect(db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    with closing(database()) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS requests (
            device_hash TEXT PRIMARY KEY, code TEXT NOT NULL UNIQUE, machine TEXT NOT NULL,
            expires INTEGER NOT NULL, destination TEXT, technician TEXT)""")

    def permissions(subject):
        policy = json.loads(policy_path.read_text(encoding="utf-8-sig"))
        authorized = set(policy["technicians"].get(subject, []))
        choices = {}
        for area, item in policy["destinations"].items():
            for tag, leaf in item.get("blocks", {area: item}).items():
                if tag in authorized:
                    if tag in choices or ("blocks" in item and tag in policy["destinations"]):
                        raise ValueError("Etiqueta de inventário duplicada na política.")
                    choices[tag] = {**leaf, "area": area, "area_label": item["label"]}
        return choices

    def validate_form():
        if not session.get("csrf") or not secrets.compare_digest(session["csrf"], request.form.get("csrf", "")):
            abort(403)

    @app.before_request
    def limit_session_age():
        if "sub" in session and time.time() - session.get("login_at", 0) > SESSION_MAX_AGE:
            session.clear()

    @app.after_request
    def security_headers(response):
        response.headers.update({"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                                 "Content-Security-Policy": "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'",
                                 "X-Content-Type-Options": "nosniff"})
        return response

    @app.get("/login")
    def login():
        session["next_code"] = clean_code(request.args.get("codigo"))
        return google.authorize_redirect(origin + "/callback", hd=domain, prompt="select_account")

    @app.get("/callback")
    def callback():
        try:
            token = google.authorize_access_token()
        except OAuthError:
            abort(403)
        # Authlib checks the signed ID token, issuer, audience, nonce and expiration.
        user = token.get("userinfo", {})
        next_code = session.get("next_code")
        session.clear()
        if user.get("hd", "").lower() != domain or user.get("email_verified") is not True or not user.get("sub"):
            abort(403)
        session.permanent = True
        session.update(sub=user["sub"], csrf=secrets.token_urlsafe(32), login_at=int(time.time()))
        return redirect(url_for("home", codigo=clean_code(next_code) or None))

    @app.post("/logout")
    def logout():
        validate_form()
        session.clear()
        return redirect(url_for("home"))

    @app.get("/aprove")
    @app.get("/")
    def home():
        code = clean_code(request.args.get("codigo"))
        if not session.get("sub"):
            return render_template("portal.html", destinations={}, code=code)
        choices = permissions(session["sub"])
        if choices and code:
            return pending_view(choices, code, None)
        return render_template("portal.html", destinations=choices)

    def pending_view(choices, code, area):
        with closing(database()) as conn:
            row = conn.execute("SELECT machine,code FROM requests WHERE code=? AND expires>? AND destination IS NULL",
                               (clean_code(code), time.time())).fetchone()
        if row is None:
            return render_template("portal.html", destinations=choices, message="Código inválido, aprovado ou expirado."), 404
        areas = {item["area"]: item["area_label"] for item in choices.values()}
        if area is not None and area not in areas:
            abort(403)
        leaves = {tag: item for tag, item in choices.items() if item["area"] == area}
        return render_template("portal.html", destinations=choices, pending=row,
                               areas=areas, area=area, leaves=leaves)

    @app.post("/review")
    def review():
        validate_form()
        choices = permissions(session.get("sub"))
        if not choices:
            abort(403)
        return pending_view(choices, request.form.get("code", ""), request.form.get("area"))

    @app.post("/aprove")
    def aprove():
        validate_form()
        choices = permissions(session.get("sub"))
        tag = request.form.get("destination", "")
        if tag not in choices:
            abort(403)
        with closing(database()) as conn, conn:
            changed = conn.execute("""UPDATE requests SET destination=?, technician=?
                                      WHERE code=? AND expires>? AND destination IS NULL""",
                                   (tag, session["sub"], request.form.get("code"), time.time())).rowcount
            if not changed:
                abort(409)
        app.logger.info("Instalação aprovada por %s para %s", session["sub"], tag)
        return render_template("portal.html", destinations=choices, message="Autorização registrada. Volte ao computador.")

    @app.post("/api/requests")
    def create_request():
        data = request.get_json()
        machine = data.get("machine") if isinstance(data, dict) else None
        if not isinstance(machine, str) or not re.fullmatch(r"[\w.\-]{1,64}", machine):
            abort(400)
        device = secrets.token_urlsafe(32)
        code = "".join(secrets.choice(ALPHABET) for _ in range(10))
        now = int(time.time())
        with closing(database()) as conn, conn:
            conn.execute("DELETE FROM requests WHERE expires<=?", (now,))
            if conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0] >= 2000:
                abort(429)
            conn.execute("INSERT INTO requests(device_hash,code,machine,expires) VALUES(?,?,?,?)",
                         (digest(device), code, machine, now + TTL))
        return {"device": device, "code": code[:5] + "-" + code[5:], "expires_in": TTL}, 201

    @app.post("/api/claim")
    def claim():
        auth = request.headers.get("Authorization", "")
        if not re.fullmatch(r"Bearer [A-Za-z0-9_-]{43}", auth):
            abort(401)
        device_hash = digest(auth[7:])
        with closing(database()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM requests WHERE device_hash=? AND expires>?",
                               (device_hash, time.time())).fetchone()
            if row is None:
                abort(410)
            tag = row["destination"]
            if tag is None:
                return {"status": "pending"}, 202
            choices = permissions(row["technician"])
            if tag not in choices:
                abort(403)
            name = choices[tag]["credential"]
            if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
                abort(503)
            try:
                pair = json.loads(read_secret(name + ".json"))
                config = {"server": os.environ["GLPI_SERVER"], "tag": tag,
                          "client_id": pair["client_id"], "client_secret": pair["client_secret"]}
                if any(not isinstance(v, str) or not v.strip() for v in config.values()):
                    abort(503)
            except (OSError, ValueError, KeyError):
                abort(503)
            conn.execute("DELETE FROM requests WHERE device_hash=?", (device_hash,))
        return config

    return app

