"""Portal local SOMENTE para testes: HTTPS autoassinado e login simulado, sem Google.

Uso (na raiz do repositório):
    python portal/dev_local.py [--port 8443] [--glpi-server https://glpi-hom/front/inventory.php]
Não faz parte da imagem Docker e nunca deve ser exposto em rede.
"""
import argparse
import datetime
import ipaddress
import json
import os
import secrets
import shutil
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from flask import abort, redirect, request, session, url_for

ROOT = Path(__file__).resolve().parent.parent
DEV = ROOT / "private-dev"
TECHNICIANS = {"dev-sti": "STI", "dev-cfp": "CFP", "dev-ch": "CH", "dev-ces": "CES"}


def ensure_certificate():
    cert_path, key_path = DEV / "localhost.crt", DEV / "localhost.key"
    if cert_path.exists() and key_path.exists():
        return cert_path, key_path
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"),
                                                        x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
            .sign(key, hashes.SHA256()))
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    return cert_path, key_path


def ensure_files():
    secrets_dir = DEV / "secrets"
    secrets_dir.mkdir(parents=True, exist_ok=True)
    example = json.loads((ROOT / "portal" / "policy.example.json").read_text(encoding="utf-8"))
    policy = {"destinations": example["destinations"], "technicians": {}}
    for sub, area in TECHNICIANS.items():
        item = policy["destinations"][area]
        policy["technicians"][sub] = list(item.get("blocks", {area: item}))
    policy_path = DEV / "policy.json"
    if not policy_path.exists():
        policy_path.write_text(json.dumps(policy, indent=2), encoding="utf-8")
    for fixed, value in (("session-key", secrets.token_hex(32)), ("google-client-secret", "nao-usado-em-dev")):
        if not (secrets_dir / fixed).exists():
            (secrets_dir / fixed).write_text(value)
    # Credenciais fictícias; substitua o arquivo para testar contra um GLPI de homologação.
    for area in json.loads(policy_path.read_text(encoding="utf-8"))["destinations"].values():
        for leaf in area.get("blocks", {None: area}).values():
            path = secrets_dir / (leaf["credential"] + ".json")
            if not path.exists():
                path.write_text(json.dumps({"client_id": "dev-" + leaf["credential"],
                                            "client_secret": "dev-secret-" + leaf["credential"]}))
    return policy_path, secrets_dir


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8443)
    parser.add_argument("--glpi-server", default="https://glpi-hom.example.invalid/front/inventory.php")
    parser.add_argument("--reset", action="store_true", help="apaga private-dev/ antes de iniciar")
    args = parser.parse_args()
    if args.reset:
        shutil.rmtree(DEV, ignore_errors=True)
    DEV.mkdir(exist_ok=True)
    cert, key = ensure_certificate()
    policy_path, secrets_dir = ensure_files()
    origin = f"https://localhost:{args.port}"
    os.environ.update(PROVISIONING_URL=origin, GOOGLE_CLIENT_ID="dev", GOOGLE_WORKSPACE_DOMAIN="dev.local",
                      GLPI_SERVER=args.glpi_server, PROVISION_SECRETS_DIR=str(secrets_dir),
                      PROVISION_POLICY=str(policy_path), PROVISION_DB=str(DEV / "requests.sqlite"))
    sys.path.insert(0, str(ROOT))
    from portal.app import clean_code, create_app
    app = create_app()

    @app.get("/dev-login/<sub>")
    def dev_login(sub):
        if sub not in TECHNICIANS:
            abort(404)
        session.clear()
        session.permanent = True
        session.update(sub=sub, csrf=secrets.token_urlsafe(32))
        return redirect(url_for("home", codigo=clean_code(request.args.get("codigo")) or None))

    @app.before_request
    def fake_google_login():
        # Sem Google no teste: "Entrar com Google" vira login do técnico STI, mantendo o código.
        if request.path == "/login":
            return redirect(url_for("dev_login", sub="dev-sti", codigo=clean_code(request.args.get("codigo")) or None))

    print(f"\nPortal de teste: {origin}")
    for sub in TECHNICIANS:
        print(f"  entrar como técnico: {origin}/dev-login/{sub}")
    print(f"Certificado a confiar no Windows: {cert}")
    print(f"Credenciais fictícias em {secrets_dir} (substitua para usar um GLPI de homologação)\n")
    app.run(host="127.0.0.1", port=args.port, ssl_context=(str(cert), str(key)))


if __name__ == "__main__":
    main()
