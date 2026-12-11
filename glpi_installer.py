"""Instalação x64 e configuração atômica da chave nativa do GLPI Agent."""
import hashlib
import os
import shutil
import subprocess
import sys
import winreg
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import win32api
import win32con
import win32file
import win32security
import win32service
import win32serviceutil
import win32transaction
import winerror
import pywintypes
import ntsecuritycon
from win32com.shell import shell, shellcon

SYSTEM32 = Path(win32api.GetSystemDirectory())
# Pasta persistente: guarda o MSI usado na instalação (origem de reparos) e a trava de execução.
DATA_DIR = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAM_FILES, 0, 0)) / "InstaladorGLPI-Dados"
# SYSTEM, Administradores, TrustedInstaller e OWNER RIGHTS.
CONTAS_ADMIN = ("S-1-5-18", "S-1-5-32-544",
                "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464", "S-1-3-4")
ALTERACAO = (ntsecuritycon.FILE_WRITE_DATA | ntsecuritycon.FILE_APPEND_DATA | ntsecuritycon.FILE_DELETE_CHILD |
             ntsecuritycon.DELETE | ntsecuritycon.WRITE_DAC | ntsecuritycon.WRITE_OWNER |
             ntsecuritycon.GENERIC_WRITE | ntsecuritycon.GENERIC_ALL)
SERVICE = "glpi-agent"
KEY = r"SOFTWARE\GLPI-Agent"
INVENTORY_TIMEOUT = 120
INVENTORY_PROGRESS_INTERVAL = 15
KEY_SDDL = "D:P(A;CI;KA;;;SY)(A;CI;KA;;;BA)"
PROVISION_LOCK = DATA_DIR / "provisionamento.lock"


def verificar_assinatura_msi(msi, expected):
    with msi.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError("O hash do MSI difere do pacote oficial selecionado.")
    script = (
        "$s=Get-AuthenticodeSignature -LiteralPath $env:_GLPI_MSI_PATH; "
        "if ($s.Status -ne 'Valid' -or "
        "$s.SignerCertificate.GetNameInfo('SimpleName',$false) -ne 'TECLIB SAS') { exit 1 }"
    )
    result = subprocess.run([str(SYSTEM32 / "WindowsPowerShell/v1.0/powershell.exe"),
                             "-NoProfile", "-NonInteractive", "-Command", script],
                            env={**os.environ, "_GLPI_MSI_PATH": str(msi),
                                 "PSModulePath": str(SYSTEM32 / "WindowsPowerShell/v1.0/Modules")}, timeout=60,
                            capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise ValueError("O Windows não confirmou uma assinatura válida de TECLIB SAS no MSI.")


def pasta_administrativa(caminho):
    """Indica se só contas administrativas ou a conta atual podem alterar a pasta."""
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    contas = [win32security.ConvertStringSidToSid(sid) for sid in CONTAS_ADMIN]
    contas.append(win32security.GetTokenInformation(token, win32security.TokenUser)[0])
    try:
        sd = win32security.GetNamedSecurityInfo(
            str(caminho), win32security.SE_FILE_OBJECT,
            win32security.OWNER_SECURITY_INFORMATION | win32security.DACL_SECURITY_INFORMATION)
    except pywintypes.error:
        return False
    dacl = sd.GetSecurityDescriptorDacl()
    if dacl is None or sd.GetSecurityDescriptorOwner() not in contas:
        return False
    for index in range(dacl.GetAceCount()):
        ace = dacl.GetAce(index)
        tipo, flags = ace[0]
        if (tipo == ntsecuritycon.ACCESS_ALLOWED_ACE_TYPE and not flags & ntsecuritycon.INHERIT_ONLY_ACE
                and ace[1] & ALTERACAO and ace[-1] not in contas):
            return False
    return True


def pacote_em_pasta_administrativa():
    if not getattr(sys, "frozen", False):
        return True
    base = Path(sys.executable).resolve().parent
    return all(map(pasta_administrativa, (base.parent, base, Path(sys._MEIPASS))))


def agent_settings(config):
    for name in ("server", "tag", "client_id", "client_secret"):
        value = config.get(name)
        if not isinstance(value, str) or not value.strip() or any(c in value for c in "\x00\r\n,"):
            raise ValueError("Configuração inválida recebida do portal.")
    url = urlsplit(config["server"])
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError("Destino de inventário HTTPS inválido.")
    return {"server": config["server"], "tag": config["tag"], "oauth-client-id": config["client_id"],
            "oauth-client-secret": config["client_secret"], "no-ssl-check": "0", "debug": "0",
            "no-httpd": "1", "delaytime": "10"}


def atributos_de_seguranca(sddl):
    atributos = win32security.SECURITY_ATTRIBUTES()
    atributos.SECURITY_DESCRIPTOR = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        sddl, win32security.SDDL_REVISION_1)
    return atributos


def criar_chave_do_agente():
    """Cria a chave do agente, antes do MSI, com acesso para SYSTEM e Administradores."""
    key, _ = win32api.RegCreateKeyEx(win32con.HKEY_LOCAL_MACHINE, KEY,
                                     win32con.KEY_READ | win32con.KEY_WOW64_64KEY,
                                     SecurityAttributes=atributos_de_seguranca(KEY_SDDL))
    key.Close()


def configure_registry(settings):
    # A mesma transação protege contra mistura de cliente, servidor e TAG num erro.
    tx = win32transaction.CreateTransaction()
    try:
        key = win32api.RegOpenKeyTransacted(win32con.HKEY_LOCAL_MACHINE, KEY,
                                            win32con.KEY_ALL_ACCESS | win32con.KEY_WOW64_64KEY, tx)
        try:
            sd = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
                KEY_SDDL, win32security.SDDL_REVISION_1)
            win32api.RegSetKeySecurity(key, win32security.DACL_SECURITY_INFORMATION |
                                       win32security.PROTECTED_DACL_SECURITY_INFORMATION, sd)
            for name, value in settings.items():
                win32api.RegSetValueEx(key, name, 0, win32con.REG_SZ, value)
        finally:
            key.Close()
        win32transaction.CommitTransaction(tx)
    finally:
        tx.Close()


def service_status():
    try:
        return win32serviceutil.QueryServiceStatus(SERVICE)[1]
    except pywintypes.error as exc:
        if exc.winerror == winerror.ERROR_SERVICE_DOES_NOT_EXIST:
            return None
        raise


def submit_initial_inventory(notify):
    program_files = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAM_FILES, 0, 0))
    agent_dir = program_files / "GLPI-Agent"
    bin_dir = agent_dir / "perl" / "bin"
    launcher, script = bin_dir / "glpi-agent.exe", bin_dir / "glpi-agent"
    if not launcher.is_file() or not script.is_file():
        notify("Execução imediata indisponível. O serviço tentará enviar no próximo ciclo.")
        return
    notify(f"Executando o inventário agora (limite de {INVENTORY_TIMEOUT} segundos).")
    try:
        # Usar o executável do BAT diretamente para encerrar o agente, não apenas o shell.
        with subprocess.Popen([str(launcher), str(script), "--force"], cwd=agent_dir,
                              env={**{k: v for k, v in os.environ.items() if not k.upper().startswith("PERL")},
                                   "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"},
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW) as agent:
            try:
                elapsed = 0
                while elapsed < INVENTORY_TIMEOUT:
                    interval = min(INVENTORY_PROGRESS_INTERVAL, INVENTORY_TIMEOUT - elapsed)
                    try:
                        exit_code = agent.wait(timeout=interval)
                        if exit_code:
                            notify(f"O agente encerrou com código {exit_code}. Confira o log do GLPI Agent.")
                        else:
                            notify("O agente terminou a execução. Confirme no GLPI se o inventário foi recebido.")
                        return
                    except subprocess.TimeoutExpired:
                        elapsed += interval
                        if elapsed < INVENTORY_TIMEOUT:
                            notify(f"Aguardando o agente: {elapsed} de {INVENTORY_TIMEOUT} segundos.")
                notify("Tempo limite atingido. A tentativa imediata será encerrada; o serviço tentará no próximo ciclo.")
            finally:
                if agent.poll() is None:
                    agent.kill()
    except OSError:
        notify("Não foi possível executar o inventário imediato. Confira o log do GLPI Agent.")


def install_agent(msi, checksum, config, notify):
    settings = agent_settings(config)
    DATA_DIR.mkdir(exist_ok=True)
    try:
        # Aberto sem compartilhamento: uma execução por vez; o arquivo é removido ao fechar.
        trava = win32file.CreateFile(str(PROVISION_LOCK), win32con.GENERIC_WRITE, 0,
                                     atributos_de_seguranca("D:P(A;;FA;;;SY)(A;;FA;;;BA)"),
                                     win32con.OPEN_ALWAYS, win32con.FILE_FLAG_DELETE_ON_CLOSE, None)
    except pywintypes.error as exc:
        if exc.winerror != winerror.ERROR_SHARING_VIOLATION:
            raise
        raise ValueError("Outra configuração do agente está em andamento.") from exc
    else:
        try:
            notify("Verificando a integridade e o editor do MSI.")
            # O MSI é verificado numa pasta temporária restrita e só então vai para a cópia persistente.
            with TemporaryDirectory(prefix="verificacao-", dir=DATA_DIR, ignore_cleanup_errors=True) as pasta:
                copia = Path(shutil.copy(msi, pasta))
                verificar_assinatura_msi(copia, checksum)
                msi = Path(shutil.copyfile(copia, DATA_DIR / copia.name))
            if service_status() is None:
                criar_chave_do_agente()
                notify("Instalando o serviço do GLPI Agent.")
                result = subprocess.run([str(SYSTEM32 / "msiexec.exe"), "/i", str(msi), "/qn", "/norestart",
                                         "EXECMODE=1", "RUNNOW=0", "NO_HTTPD=1", "NO_SSL_CHECK=0",
                                         "ADD_FIREWALL_EXCEPTION=0", "AGENTMONITOR=1",
                                         "AGENTMONITOR_NEWTICKET_SCREENSHOT=0"],
                                        creationflags=subprocess.CREATE_NO_WINDOW)
                if result.returncode not in (0, 3010):
                    raise ValueError(f"O MSI retornou o código {result.returncode}.")
                if result.returncode == 3010:
                    notify("O MSI solicitou reinicialização do Windows.")
            else:
                notify("GLPI Agent já instalado. A configuração existente será atualizada.")
            # O serviço MSI oficial x64 usa LocalSystem. Não alterar ACL de conta customizada.
            scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
            try:
                svc = win32service.OpenService(scm, SERVICE, win32service.SERVICE_QUERY_CONFIG)
                try:
                    account = win32service.QueryServiceConfig(svc)[7]
                finally:
                    win32service.CloseServiceHandle(svc)
            finally:
                win32service.CloseServiceHandle(scm)
            if account.lower() not in ("localsystem", r"nt authority\system"):
                raise ValueError("Conta de serviço personalizada. Solicite configuração das permissões à Infra.")
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY):
                pass  # Verificar a instalação x64 antes de interromper o serviço.
            was_running = service_status() != win32service.SERVICE_STOPPED
            if was_running:
                notify("Parando o serviço para aplicar a configuração.")
                if service_status() != win32service.SERVICE_STOP_PENDING:
                    win32serviceutil.StopService(SERVICE)
                win32serviceutil.WaitForServiceStatus(SERVICE, win32service.SERVICE_STOPPED, 60)
            try:
                notify("Aplicando a configuração autorizada ao agente.")
                configure_registry(settings)
            except Exception:
                if was_running:
                    win32serviceutil.StartService(SERVICE)
                raise
            try:
                submit_initial_inventory(notify)
            finally:
                notify("Iniciando o serviço para manter os inventários agendados.")
                win32serviceutil.StartService(SERVICE)
            win32serviceutil.WaitForServiceStatus(SERVICE, win32service.SERVICE_RUNNING, 60)
            notify(f"Serviço em execução com a etiqueta {settings['tag']}. Confira o horário do inventário e a entidade no GLPI.")
        finally:
            trava.Close()

