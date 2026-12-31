"""Instalação x64 e configuração atômica da chave nativa do GLPI Agent."""
import hashlib
import os
import shutil
import subprocess
import sys
import winreg
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile

import win32api
import win32con
import win32event
import win32file
import win32process
import win32security
import win32service
import win32serviceutil
import win32transaction
import win32ts
import winerror
import pywintypes
import ntsecuritycon
from win32com.shell import shell, shellcon

from pairing import agent_settings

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
RUN_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run"
INVENTORY_TIMEOUT = 300
INVENTORY_PROGRESS_INTERVAL = 15
KEY_SDDL = "O:BAD:P(A;CI;KA;;;SY)(A;CI;KA;;;BA)"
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


def atributos_de_seguranca(sddl):
    atributos = win32security.SECURITY_ATTRIBUTES()
    atributos.SECURITY_DESCRIPTOR = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        sddl, win32security.SDDL_REVISION_1)
    return atributos


def chave_protegida(sd):
    """Dono SYSTEM ou Administradores e DACL protegida que só concede acesso a SYSTEM e Administradores."""
    contas = [win32security.ConvertStringSidToSid(sid) for sid in CONTAS_ADMIN[:2]]
    dacl = sd.GetSecurityDescriptorDacl()
    if (dacl is None or sd.GetSecurityDescriptorOwner() not in contas
            or not sd.GetSecurityDescriptorControl()[0] & win32security.SE_DACL_PROTECTED):
        return False
    aces = [dacl.GetAce(index) for index in range(dacl.GetAceCount())]
    leitura_do_sistema = any(ace[-1] == contas[0] and ace[1] & win32con.KEY_READ == win32con.KEY_READ
                             and not ace[0][1] & ntsecuritycon.INHERIT_ONLY_ACE for ace in aces)
    return leitura_do_sistema and all(ace[0][0] == ntsecuritycon.ACCESS_ALLOWED_ACE_TYPE and ace[-1] in contas
                                      for ace in aces)


def _seguranca(key):
    return win32api.RegGetKeySecurity(key, win32security.OWNER_SECURITY_INFORMATION |
                                      win32security.DACL_SECURITY_INFORMATION)


def _ler_arvore(key):
    """Valores e subchaves de uma chave aberta, para recriá-la."""
    subchaves, valores, _ = win32api.RegQueryInfoKey(key)
    filhos = {}
    for nome in [win32api.RegEnumKey(key, index) for index in range(subchaves)]:
        filho = win32api.RegOpenKeyEx(key, nome, 0, win32con.KEY_READ)
        try:
            filhos[nome] = _ler_arvore(filho)
        finally:
            filho.Close()
    return [win32api.RegEnumValue(key, index) for index in range(valores)], filhos


def _apagar_arvore(caminho, arvore, tx):
    for nome, filho in arvore[1].items():
        _apagar_arvore(rf"{caminho}\{nome}", filho, tx)
    win32api.RegDeleteKeyEx(win32con.HKEY_LOCAL_MACHINE, caminho, win32con.KEY_WOW64_64KEY, Transaction=tx)


def _criar_arvore(caminho, arvore, tx, atributos=None):
    """Subchaves recriadas herdam a DACL da chave do agente."""
    key, _ = win32api.RegCreateKeyEx(win32con.HKEY_LOCAL_MACHINE, caminho,
                                     win32con.KEY_ALL_ACCESS | win32con.KEY_WOW64_64KEY,
                                     SecurityAttributes=atributos, Transaction=tx)
    try:
        for nome, valor, tipo in arvore[0]:
            win32api.RegSetValueEx(key, nome, 0, tipo, valor)
    finally:
        key.Close()
    for nome, filho in arvore[1].items():
        _criar_arvore(rf"{caminho}\{nome}", filho, tx)


def _proteger_chave(tx):
    """Cria a chave com a DACL restrita ou, se a atual for outra, recria a árvore com os mesmos valores."""
    try:
        atual = win32api.RegOpenKeyTransacted(win32con.HKEY_LOCAL_MACHINE, KEY,
                                              win32con.KEY_READ | win32con.KEY_WOW64_64KEY, tx)
    except pywintypes.error as exc:
        if exc.winerror != winerror.ERROR_FILE_NOT_FOUND:
            raise
        arvore = [], {}
    else:
        try:
            if chave_protegida(_seguranca(atual)):
                return
            arvore = _ler_arvore(atual)
        finally:
            atual.Close()
        _apagar_arvore(KEY, arvore, tx)
    _criar_arvore(KEY, arvore, tx, atributos_de_seguranca(KEY_SDDL))


def _conferir_chave(settings):
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
        if not chave_protegida(_seguranca(int(key))):
            return False
        return all(winreg.QueryValueEx(key, nome) == (valor, winreg.REG_SZ) for nome, valor in settings.items())


def _remover_credenciais():
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, KEY, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as key:
            for nome in ("oauth-client-id", "oauth-client-secret"):
                try:
                    winreg.DeleteValue(key, nome)
                except FileNotFoundError:
                    pass
    except OSError:
        pass


class ConfiguracaoNaoConfirmada(ValueError):
    pass


def configure_registry(settings, remover_se_falhar=True):
    """Protege a chave do agente e grava a configuração numa única transação; confere o resultado.

    Sem settings, só prepara a chave protegida (antes do MSI)."""
    tx = win32transaction.CreateTransaction()
    try:
        _proteger_chave(tx)
        key = win32api.RegOpenKeyTransacted(win32con.HKEY_LOCAL_MACHINE, KEY,
                                            win32con.KEY_READ | win32con.KEY_SET_VALUE | win32con.KEY_WOW64_64KEY, tx)
        try:
            if not chave_protegida(_seguranca(key)):
                raise ValueError("Não foi possível restringir o acesso à configuração do agente. Nada foi gravado.")
            for name, value in settings.items():
                win32api.RegSetValueEx(key, name, 0, win32con.REG_SZ, value)
        finally:
            key.Close()
        win32transaction.CommitTransaction(tx)
    finally:
        tx.Close()
    try:
        conferida = _conferir_chave(settings)
    except OSError:
        conferida = False
    if not conferida:
        if not remover_se_falhar:
            raise ConfiguracaoNaoConfirmada("A configuração do agente não foi confirmada. Nada foi removido.")
        _remover_credenciais()
        raise ConfiguracaoNaoConfirmada(
            "A proteção da configuração do agente não foi confirmada. As credenciais foram removidas.")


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
        notify("Agente instalado. O inventário imediato não está disponível; o serviço enviará no próximo ciclo.")
        return
    notify(f"Agente instalado e configurado. Enviando o primeiro inventário para o computador aparecer "
           f"no GLPI agora (até {INVENTORY_TIMEOUT} segundos; depois disso, o serviço envia no próximo ciclo).")
    try:
        # Usar o executável do BAT diretamente para encerrar o agente, não apenas o shell.
        with TemporaryFile() as output, \
                subprocess.Popen([str(launcher), str(script), "--force", "--full", "--logger=stderr"], cwd=agent_dir,
                                 env={**{k: v for k, v in os.environ.items() if not k.upper().startswith("PERL")},
                                      "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"},
                                 stdout=output, stderr=subprocess.STDOUT,
                                 creationflags=subprocess.CREATE_NO_WINDOW) as agent:
            try:
                elapsed = 0
                while elapsed < INVENTORY_TIMEOUT:
                    interval = min(INVENTORY_PROGRESS_INTERVAL, INVENTORY_TIMEOUT - elapsed)
                    try:
                        exit_code = agent.wait(timeout=interval)
                        output.seek(0)
                        text = output.read()
                        if exit_code:
                            notify(f"O agente encerrou com código {exit_code}. Confira o log do GLPI Agent.")
                        elif b"[error]" in text or b"running task Inventory" not in text:
                            # Mesmo com falha, o agente sai com código 0. A saída pode ter dados sensíveis: não mostrar.
                            notify("O inventário imediato não foi confirmado. O serviço tentará novamente; aguarde antes "
                                   "de pedir outra autorização. Para ver o motivo, confira o log do GLPI Agent.")
                        else:
                            notify("Inventário imediato concluído. Confirme no GLPI se o computador apareceu.")
                        return
                    except subprocess.TimeoutExpired:
                        elapsed += interval
                        if elapsed < INVENTORY_TIMEOUT:
                            notify(f"Aguardando o agente enviar o primeiro inventário: {elapsed} de "
                                   f"{INVENTORY_TIMEOUT} segundos.")
                notify("Tempo limite do inventário imediato atingido. O agente já está instalado; "
                       "o serviço enviará o inventário no próximo ciclo.")
            finally:
                if agent.poll() is None:
                    agent.kill()
    except OSError:
        notify("Não foi possível executar o inventário imediato. Confira o log do GLPI Agent.")
    finally:
        # O agente grava o last_state.json antes de enviar; sem ele, o próximo ciclo do serviço sai completo
        # mesmo que este envio tenha sido interrompido ou falhado.
        try:
            for estado in (agent_dir / "var").glob("*/last_state.json"):
                estado.unlink(missing_ok=True)
        except OSError:
            notify("Não foi possível limpar o estado do último inventário; o próximo ciclo do serviço pode ser parcial.")


def abrir_trava():
    """Aberto sem compartilhamento: uma execução por vez; o arquivo é removido ao fechar."""
    DATA_DIR.mkdir(exist_ok=True)
    if not pasta_administrativa(DATA_DIR):
        raise ValueError(f"A pasta {DATA_DIR} permite alterações por outras contas. Solicite a correção à Infra.")
    try:
        return win32file.CreateFile(str(PROVISION_LOCK), win32con.GENERIC_WRITE, 0,
                                    atributos_de_seguranca("D:P(A;;FA;;;SY)(A;;FA;;;BA)"),
                                    win32con.OPEN_ALWAYS, win32con.FILE_FLAG_DELETE_ON_CLOSE, None)
    except pywintypes.error as exc:
        if exc.winerror != winerror.ERROR_SHARING_VIOLATION:
            raise
        raise ValueError("Outra configuração do agente está em andamento.") from exc


def _encerrar_monitor(exe):
    """Encerra o Monitor em todas as sessões, só quando o processo é o do executável informado."""
    pids = [pid for _, pid, nome, _ in win32ts.WTSEnumerateProcesses() if nome.lower() == exe.name.lower()]
    if not pids:
        return
    # O Monitor roda na conta de quem fez logon; sem este privilégio, o administrador não abre o processo.
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(),
                                           win32con.TOKEN_ADJUST_PRIVILEGES | win32con.TOKEN_QUERY)
    win32security.AdjustTokenPrivileges(token, False, [
        (win32security.LookupPrivilegeValue(None, win32security.SE_DEBUG_NAME), win32con.SE_PRIVILEGE_ENABLED)])
    for pid in pids:
        processo = win32api.OpenProcess(win32con.PROCESS_QUERY_INFORMATION | win32con.PROCESS_VM_READ |
                                        win32con.PROCESS_TERMINATE | win32con.SYNCHRONIZE, False, pid)
        try:
            if os.path.normcase(win32process.GetModuleFileNameEx(processo, 0)) == os.path.normcase(exe):
                win32api.TerminateProcess(processo, 0)
                win32event.WaitForSingleObject(processo, 10000)
        finally:
            processo.Close()


def remover_monitor(notify):
    """Remove o GLPI Agent Monitor deixado por instalações anteriores; uma falha vira aviso e não interrompe.

    O Monitor roda na conta do usuário, que não lê a chave protegida do agente, e depende do HTTP local desligado."""
    exe = (Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAM_FILES, 0, 0)) /
           "GLPI-Agent" / "perl" / "bin" / "GLPI-AgentMonitor-x64.exe")
    atalho = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_COMMON_PROGRAMS, 0, 0)) / "GLPI Agent Monitor.lnk"
    havia = exe.is_file()

    def apagar_inicializacao():
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, RUN_KEY, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as key:
            winreg.DeleteValue(key, "GLPI-AgentMonitor")

    def gravar_opcao():
        # O MSI relê este valor ao atualizar o agente.
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"{KEY}\Installer", 0,
                            winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as key:
            winreg.SetValueEx(key, "AgentMonitor", 0, winreg.REG_SZ, "0")

    for falha, etapa in (("remover a inicialização automática", apagar_inicializacao),
                         ("gravar a opção de não instalar", gravar_opcao),
                         ("encerrar o processo", lambda: _encerrar_monitor(exe)),
                         ("remover o executável", exe.unlink),
                         ("remover o atalho", atalho.unlink)):
        try:
            etapa()
        except FileNotFoundError:
            pass
        except (OSError, pywintypes.error) as exc:
            notify(f"Não foi possível {falha} do GLPI Agent Monitor (código {exc.winerror}).")
    if havia and not exe.exists():
        notify("GLPI Agent Monitor removido deste computador.")


def aplicar_configuracao(notify):
    """Ajusta a chave de um agente já instalado; não recebe, altera nem remove credenciais."""
    trava = abrir_trava()
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY):
            pass
        configure_registry({}, remover_se_falhar=False)
        remover_monitor(notify)
        notify("Configuração do agente aplicada e conferida.")
    finally:
        trava.Close()


def install_agent(msi, checksum, config, notify):
    settings = agent_settings(config)
    trava = abrir_trava()
    try:
        notify("Verificando a integridade e o editor do MSI.")
        # O MSI é verificado numa pasta temporária restrita e só então vai para a cópia persistente.
        with TemporaryDirectory(prefix="verificacao-", dir=DATA_DIR, ignore_cleanup_errors=True) as pasta:
            copia = Path(shutil.copy(msi, pasta))
            verificar_assinatura_msi(copia, checksum)
            msi = Path(shutil.copyfile(copia, DATA_DIR / copia.name))
        if service_status() is None:
            notify("Preparando a chave do agente no Registro com acesso restrito.")
            configure_registry({})
            notify("Instalando o serviço do GLPI Agent.")
            result = subprocess.run([str(SYSTEM32 / "msiexec.exe"), "/i", str(msi), "/qn", "/norestart",
                                     "EXECMODE=1", "RUNNOW=0", "NO_HTTPD=1", "NO_SSL_CHECK=0",
                                     "ADD_FIREWALL_EXCEPTION=0", "AGENTMONITOR=0"],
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
            notify("Configuração gravada. Acesso restrito a SYSTEM e Administradores conferido.")
        except Exception:
            if was_running:
                try:
                    win32serviceutil.StartService(SERVICE)
                except pywintypes.error as exc:
                    notify(f"O serviço do GLPI Agent não voltou a iniciar e está parado (código {exc.winerror}). "
                           "Até ser iniciado, o computador não envia inventário.")
            raise
        try:
            submit_initial_inventory(notify)
        finally:
            notify("Iniciando o serviço para manter os inventários agendados.")
            win32serviceutil.StartService(SERVICE)
        win32serviceutil.WaitForServiceStatus(SERVICE, win32service.SERVICE_RUNNING, 60)
        remover_monitor(notify)
        notify(f"Serviço em execução com a etiqueta {settings['tag']}. Confira o horário do inventário e a entidade no GLPI.")
    finally:
        trava.Close()

