"""Cliente HTTPS da API. Nunca encaminha o bearer para redirecionamentos."""
import json
import random
import re
import socket
import ssl
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.parse import urlsplit


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


CREATE_ATTEMPTS = 4
POLL_SECONDS = 5
TIMEOUT = 12
SERVER_ERROR_SECONDS = 300
REFUSALS = {
    "queue_full": "A fila de aprovação do GLPI está cheia.",
    "origin_queue_full": "Há muitas solicitações pendentes a partir desta rede.",
    "rate_limit": "Muitas solicitações a partir desta rede em pouco tempo.",
    "busy": "O GLPI está ocupado registrando outras solicitações.",
}


def retry_after(error, default):
    try:
        return max(1, min(600, int(error.headers.get("Retry-After"))))
    except (AttributeError, TypeError, ValueError):
        return default


def refusal_message(error):
    try:
        return REFUSALS[json.loads(error.read(2048))["reason"]]
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        return "O GLPI recusou temporariamente a solicitação."


def wait(seconds, cancelled):
    for _ in range(int(seconds)):
        if cancelled():
            return False
        time.sleep(1)
    return not cancelled()


def agent_settings(config):
    for name in ("server", "tag", "client_id", "client_secret"):
        value = config.get(name)
        if not isinstance(value, str) or not value.strip() or any(c in value for c in "\x00\r\n,"):
            raise ValueError("Configuração inválida recebida do GLPI.")
    url = urlsplit(config["server"])
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError("Destino de inventário HTTPS inválido.")
    return {"server": config["server"], "tag": config["tag"], "oauth-client-id": config["client_id"],
            "oauth-client-secret": config["client_secret"], "no-ssl-check": "0", "debug": "0",
            "no-httpd": "1", "delaytime": "10"}


def approval_code(notify):
    """Mostra o código com as mesmas mensagens no Windows silencioso e no Linux."""
    def show(code, _portal, machine):
        if not isinstance(code, str) or re.fullmatch(r"[A-Z0-9]{5}-[A-Z0-9]{5}", code) is None:
            raise ValueError("Código de aprovação inválido.")
        notify(f"Solicitação enviada. Código de aprovação: {code}. Aguardando aprovação no GLPI.")
        notify("No GLPI, acesse Configurar > Instalador do inventário, informe o código "
               f"e confira se o computador exibido é {machine}.")
    return show


def obtain_config(portal, notify, cancelled, on_code=None, machine=None, uuid=""):
    machine = machine or socket.gethostname()
    requested = {"machine": machine}
    # Sem um UUID que identifique o computador, o GLPI confere só o nome.
    if re.fullmatch(r"[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}", uuid) and uuid.strip("0-"):
        requested["uuid"] = uuid
    address = urlsplit(portal)
    if address.scheme != "https":
        raise ValueError("O endereço do GLPI precisa usar HTTPS.")
    if address.hostname and (address.hostname == "invalid" or address.hostname.endswith(".invalid")):
        raise ValueError(
            "Este instalador foi gerado com um endereço fictício de teste. "
            "Solicite à equipe responsável uma versão configurada com o endereço real do GLPI."
        )
    client = build_opener(NoRedirect())
    def post(path, body, bearer=None):
        headers = {"Content-Type": "application/json"}
        if bearer:
            headers["Authorization"] = "Bearer " + bearer
            # O Apache da homologação descarta Authorization; o plugin lê a chave também do corpo.
            body = {**body, "device": bearer}
        req = Request(portal + path, json.dumps(body).encode(), headers)
        with client.open(req, timeout=TIMEOUT) as response:
            return response.status, json.loads(response.read(16384))

    claiming = False
    try:
        for attempt in range(1, CREATE_ATTEMPTS + 1):
            try:
                _, pending = post("/api/requests", requested)
                break
            except HTTPError as exc:
                if exc.code != 429:
                    raise
                message = refusal_message(exc)
                if attempt == CREATE_ATTEMPTS:
                    raise ValueError(f"{message} Tente novamente mais tarde.") from None
                # A variação aleatória espalha as tentativas de computadores iniciados juntos.
                delay = retry_after(exc, 60) + random.randint(0, 30)
                notify(f"{message} Nova tentativa em {delay} segundos ({attempt} de {CREATE_ATTEMPTS - 1}).")
                if not wait(delay, cancelled):
                    raise ValueError("Autorização encerrada.") from None
        claiming = True
        if on_code:
            on_code(pending['code'], portal, machine)
        else:
            notify(f"Abra {portal} no seu dispositivo. Informe {pending['code']} e confira o nome {machine}.")
        seconds = min(3600, int(pending["expires_in"]))
        notify(f"Aprove a solicitação no GLPI em até {seconds // 60} minutos.")
        deadline = time.monotonic() + seconds
        server_error_since = None
        while time.monotonic() < deadline and not cancelled():
            time.sleep(POLL_SECONDS + random.random())
            if cancelled():
                break
            try:
                status, config = post("/api/claim", {}, pending["device"])
            except HTTPError as exc:
                if exc.code not in (429, 500, 502, 503, 504):
                    raise
                if exc.code != 429:
                    minutes = SERVER_ERROR_SECONDS // 60
                    if server_error_since is None:
                        server_error_since = time.monotonic()
                        notify(f"O GLPI respondeu com erro {exc.code}. Novas tentativas por até {minutes} minutos.")
                    elif time.monotonic() - server_error_since >= SERVER_ERROR_SECONDS:
                        raise ValueError(f"O GLPI respondeu com erro por {minutes} minutos seguidos. "
                                         "Tente novamente mais tarde.") from None
                wait(min(60, retry_after(exc, 15)), cancelled)
                continue
            server_error_since = None
            if status == 200:
                return config
            if status != 202:
                raise ValueError("Resposta inesperada do GLPI.")
    except HTTPError as exc:
        if claiming and exc.code in (403, 410):
            raise ValueError("Solicitação expirada, consumida ou sem permissão. Inicie novamente.") from None
        raise ValueError(f"O GLPI respondeu HTTP {exc.code}. Confira a configuração com a equipe.") from None
    except (URLError, OSError, ssl.CertificateError) as exc:
        reason = getattr(exc, "reason", exc)
        # No Python 3.6 (RHEL 8), a falha de validação é um SSLError comum, e CertificateError não é OSError.
        if isinstance(reason, ssl.CertificateError) or getattr(reason, "reason", None) == "CERTIFICATE_VERIFY_FAILED":
            detail = "Não foi possível validar o certificado TLS."
        elif isinstance(reason, socket.gaierror):
            detail = "Não foi possível resolver o nome do servidor. Confira o DNS e a VPN."
        elif isinstance(reason, (TimeoutError, socket.timeout)):
            detail = (f"Não foi possível abrir a conexão em {TIMEOUT} segundos. Confira a VPN, o firewall e a rota até o servidor."
                      if isinstance(exc, URLError) else
                      f"O servidor aceitou a conexão, mas não respondeu em {TIMEOUT} segundos.")
        elif isinstance(reason, ConnectionRefusedError):
            detail = "O servidor recusou a conexão."
        else:
            detail = "Confira o acesso à rede institucional e ao serviço."
        raise ValueError(f"Falha de conexão com {address.hostname}. {detail}") from None
    raise ValueError("Autorização encerrada. Inicie novamente para obter outro código.")

