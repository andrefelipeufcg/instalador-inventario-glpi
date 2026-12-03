"""Cliente HTTPS da API. Nunca encaminha o bearer para redirecionamentos."""
import json
import socket
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.parse import urlsplit


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def obtain_config(portal, notify, cancelled):
    address = urlsplit(portal)
    if address.scheme != "https":
        raise ValueError("Portal precisa usar HTTPS.")
    if address.hostname and (address.hostname == "invalid" or address.hostname.endswith(".invalid")):
        raise ValueError(
            "Este instalador foi gerado com um endereço fictício de teste. "
            "Solicite à equipe responsável uma versão configurada com o endereço real do portal."
        )
    client = build_opener(NoRedirect())
    def post(path, body, bearer=None):
        headers = {"Content-Type": "application/json"}
        if bearer:
            headers["Authorization"] = "Bearer " + bearer
        req = Request(portal + path, json.dumps(body).encode(), headers)
        with client.open(req, timeout=12) as response:
            return response.status, json.loads(response.read(16384))

    try:
        _, pending = post("/api/requests", {"machine": socket.gethostname()})
        notify(f"Abra {portal} no seu dispositivo. Informe {pending['code']} e confira o nome {socket.gethostname()}.")
        deadline = time.monotonic() + min(600, int(pending["expires_in"]))
        while time.monotonic() < deadline and not cancelled():
            time.sleep(3)
            if cancelled():
                break
            status, config = post("/api/claim", {}, pending["device"])
            if status == 200:
                return config
            if status != 202:
                raise ValueError("Resposta inesperada do portal.")
    except HTTPError as exc:
        if exc.code in (403, 410):
            raise ValueError("Solicitação expirada, consumida ou sem permissão. Inicie novamente.") from None
        raise ValueError(f"O portal respondeu HTTP {exc.code}. Confira a configuração com a equipe.") from None
    except (URLError, TimeoutError):
        raise ValueError("Falha na conexão HTTPS com o portal. Confira rede, VPN e certificado.") from None
    raise ValueError("Autorização encerrada. Inicie novamente para obter outro código.")

