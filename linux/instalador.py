"""Instalador do GLPI Agent para Linux. Compatível com o Python 3.6 do RHEL 8 e só com a biblioteca padrão."""
import argparse
import contextlib
import hashlib
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile, mkstemp

try:
    import fcntl
except ImportError:  # Windows: o módulo não é usado, mas precisa continuar importável.
    fcntl = None

from pairing import agent_settings, approval_code, obtain_config

DONO = (0, 0)
PASTA = Path(__file__).resolve().parent
CONF = Path("/etc/glpi-agent/conf.d/99-instalador-glpi.cfg")
ESTADO = Path("/var/lib/glpi-agent")
TRAVA = Path("/run/instalador-glpi.lock")
TRAVAS_APT = (Path("/var/lib/dpkg/lock-frontend"), Path("/var/lib/apt/lists/lock"))
TEMPORARIOS = Path("/var/lib")
OS_RELEASE = Path("/etc/os-release")
UUID_DMI = Path("/sys/class/dmi/id/product_uuid")
SYSTEMD = Path("/run/systemd/system")
AGENTE = "/usr/bin/glpi-agent"
VERSOES = {"debian": 11, "ubuntu": 20, "rhel": 8, "rocky": 8, "almalinux": 8, "ol": 8}
INCOMPATIVEIS = (
    ("Snap", ("/snap/glpi-agent", "/var/lib/snapd/snap/glpi-agent")),
    ("AppImage", ("/var/lib/glpi-agent/.INSTALLPATH",)),
    ("cron", ("/etc/cron.hourly/glpi-agent", "/etc/cron.daily/glpi-agent")),
)
ESPERA_SERVICO = 3
LIMITE_APT = 300
LIMITE_PACOTES = 1800
LIMITE_INVENTARIO = 300
INTERVALO_AVISO = 15
SINAIS = tuple(getattr(signal, nome) for nome in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, nome))
AMBIENTE = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root", "LC_ALL": "C", "DEBIAN_FRONTEND": "noninteractive"}
PROXY = ("http_proxy", "https_proxy", "no_proxy", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY")
# Lê os valores efetivos com o código do próprio agente; só os nomes dos parâmetros vão para a linha de comando.
LEITOR = """use lib "/usr/share/glpi-agent/lib"; use GLPI::Agent::Config; my $c = GLPI::Agent::Config->new(options => {});
for (@ARGV) { my $v = $c->{$_}; print "$_=", ref $v ? join(",", @$v) : $v // "", "\\n" }"""


class ConfiguracaoNaoConfirmada(ValueError):
    pass


def tratar_sinais(tratador):
    """Troca o tratador e devolve os anteriores. Sinais já ignorados (nohup) continuam ignorados."""
    return {sinal: signal.signal(sinal, tratador) for sinal in SINAIS if signal.getsignal(sinal) != signal.SIG_IGN}


def ignorar_sinais():
    # Uma função vazia, e não SIG_IGN, que seria herdado pelos processos iniciados durante a restauração.
    tratar_sinais(lambda *_: None)


def interromper(*_):
    ignorar_sinais()
    raise KeyboardInterrupt


@contextlib.contextmanager
def sinais_adiados():
    """Interromper o gerenciador de pacotes no meio deixaria o sistema quebrado: o sinal espera o fim da etapa."""
    recebidos = []
    anteriores = tratar_sinais(lambda sinal, _: recebidos.append(sinal))
    try:
        yield
    finally:
        for sinal, tratador in anteriores.items():
            signal.signal(sinal, tratador)
    if recebidos:
        interromper()


@contextlib.contextmanager
def aviso_de_execucao(notify):
    fim = threading.Event()

    def avisar():
        while not fim.wait(INTERVALO_AVISO):
            notify("Instalador em execução. Acompanhe a última etapa registrada.")

    linha = threading.Thread(target=avisar, daemon=True)
    linha.start()
    try:
        yield
    finally:
        fim.set()
        linha.join()


def encerrar_grupo(processo):
    with contextlib.suppress(ProcessLookupError):
        os.killpg(processo.pid, signal.SIGKILL)
    processo.wait()


def executar(args, limite=120, pasta="/", avisar=None):
    """A cada INTERVALO_AVISO, chama avisar com os segundos decorridos."""
    ambiente = dict(AMBIENTE, **{nome: os.environ[nome] for nome in PROXY if nome in os.environ})
    with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          cwd=str(pasta), env=ambiente, start_new_session=True) as processo:
        inicio, saida = time.monotonic(), None
        try:
            while saida is None:
                decorrido = time.monotonic() - inicio
                if decorrido >= limite:
                    raise ValueError(f"O comando {args[0]} passou do limite de {limite} segundos.")
                try:
                    saida = processo.communicate(timeout=min(INTERVALO_AVISO, limite - decorrido))[0]
                except subprocess.TimeoutExpired:
                    segundos = int(time.monotonic() - inicio)
                    if avisar and segundos < limite:
                        avisar(segundos)
        except BaseException:
            encerrar_grupo(processo)
            raise
        return processo.returncode, saida.decode("utf-8", "replace")


def distribuicao(texto):
    campos = {nome: valor.strip("\"'") for nome, valor in re.findall(r"^(\w+)=(.*)$", texto, re.M)}
    nome, versao = campos.get("ID", ""), re.match(r"\d+", campos.get("VERSION_ID", ""))
    if nome not in VERSOES or not versao or int(versao.group()) < VERSOES[nome]:
        raise ValueError(f"Sistema não suportado: {campos.get('PRETTY_NAME') or nome or 'desconhecido'}. "
                         "Use Debian 11+, Ubuntu 20.04+ ou RHEL, Rocky, AlmaLinux e Oracle Linux 8+.")
    return nome, int(versao.group())


def usa_apt(distro):
    return distro in ("debian", "ubuntu")


def pasta_protegida(pasta):
    """Só o root pode alterar o pacote, os arquivos dele e o caminho até a raiz."""
    for caminho in [pasta, *pasta.parents, *pasta.iterdir()]:
        info = os.lstat(str(caminho))
        if info.st_uid != DONO[0] or info.st_mode & 0o022:
            return False
    return True


@contextlib.contextmanager
def trava():
    descritor = os.open(str(TRAVA), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(descritor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Outra execução do instalador está em andamento.") from None
        yield
    finally:
        os.close(descritor)


def nome_do_computador():
    nome = socket.gethostname().split(".")[0]  # O agente registra o nome curto no GLPI.
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", nome):
        raise ValueError("O nome deste computador é inválido. Use letras sem acento, números e hífen.")
    return nome


def uuid_do_computador():
    """O mesmo valor que o agente envia no inventário; vazio se o sistema não informar."""
    with contextlib.suppress(OSError, UnicodeDecodeError):
        return UUID_DMI.read_text(encoding="utf-8").strip()
    return ""


def agente_instalado(distro):
    if usa_apt(distro):
        return executar(["dpkg-query", "-W", "-f", "${Status}", "glpi-agent"])[1].endswith(" ok installed")
    return executar(["rpm", "-q", "glpi-agent"])[0] == 0


def repositorios_ausentes(distro, versao):
    """Repositórios que o instalador oficial ativaria neste sistema."""
    if usa_apt(distro):
        return []
    if distro == "ol":
        extra = f"ol{versao}_codeready_builder"
    elif distro == "rhel":
        extra = f"codeready-builder-for-rhel-{versao}-{os.uname().machine}-rpms"
    else:
        extra = "powertools" if versao == 8 else "crb"
    ausentes = [] if extra in executar(["dnf", "-C", "-q", "repolist", "--enabled"])[1].split() else [extra]
    if executar(["rpm", "-q", "--whatprovides", "epel-release"])[0]:
        ausentes.append("EPEL")
    return ausentes


def autorizar_repositorios(ausentes, opcoes, notify):
    if not ausentes or opcoes.permitir_repositorios:
        return
    notify(f"A instalação do agente precisa ativar estes repositórios de pacotes: {', '.join(ausentes)}.")
    if not opcoes.silent:
        notify("Digite S e Enter para permitir, ou só Enter para sair.")
        with contextlib.suppress(EOFError):
            if input().strip().lower() in ("s", "sim"):
                return
    raise ValueError("Repositórios não autorizados. Ative-os antes ou use a opção --permitir-repositorios.")


def apt_livre():
    """Só confere: a trava é liberada em seguida, e o próprio apt volta a pedi-la na instalação."""
    for trava in TRAVAS_APT:
        try:
            descritor = os.open(str(trava), os.O_RDWR | os.O_NOFOLLOW)
        except FileNotFoundError:  # O apt cria o arquivo no primeiro uso.
            continue
        try:
            fcntl.lockf(descritor, fcntl.LOCK_EX | fcntl.LOCK_NB)  # O apt usa lockf; o flock não enxerga essa trava.
        except BlockingIOError:
            return False
        finally:
            os.close(descritor)
    return True


def aguardar_apt(notify):
    inicio = time.monotonic()
    while not apt_livre():
        segundos = int(time.monotonic() - inicio)
        if segundos >= LIMITE_APT:
            raise ValueError("O apt continua em uso por outro programa. Confira se há uma atualização em andamento "
                             "ou parada em uma pergunta e execute o instalador novamente.")
        notify(f"Aguardando outro programa liberar o apt: {segundos} de {LIMITE_APT} segundos.")
        time.sleep(INTERVALO_AVISO)


def public_config():
    try:
        from release_settings import SETTINGS  # Gerado pelo build.sh.
    except ImportError:
        raise ValueError("Pacote incompleto. Extraia novamente todo o pacote oficial.") from None
    portal, nome, sha256 = SETTINGS
    return portal, PASTA / nome, sha256


def copia_conferida(origem, sha256, pasta):
    copia = Path(pasta) / origem.name
    shutil.copyfile(str(origem), str(copia))
    if hashlib.sha256(copia.read_bytes()).hexdigest() != sha256:
        raise ValueError("O instalador oficial do agente não confere com o hash esperado. Baixe o pacote novamente.")
    return copia


def conteudo(settings):
    linhas = ["# Gerado pelo instalador de inventário GLPI. Não edite: uma nova execução substitui este arquivo."]
    for nome, valor in settings.items():
        aspas = "'" if '"' in valor else '"'
        if not valor.isprintable() or aspas in valor:
            raise ValueError(f"O valor recebido para {nome} não pode ser gravado na configuração do agente.")
        linhas.append(f"{nome} = {aspas}{valor}{aspas}")
    return ("\n".join(linhas) + "\n").encode("utf-8")


def gravar(dados):
    # O mkstemp cria com 0600, e o agente só lê nomes terminados em .cfg.
    descritor, temporario = mkstemp(prefix=".instalador-glpi-", dir=str(CONF.parent))
    try:
        with os.fdopen(descritor, "wb") as arquivo:
            os.fchown(arquivo.fileno(), *DONO)
            arquivo.write(dados)
            arquivo.flush()
            os.fsync(arquivo.fileno())
        os.replace(temporario, str(CONF))
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporario)
        raise


def conferir(settings):
    info = os.lstat(str(CONF))
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600 or (info.st_uid, info.st_gid) != DONO:
        raise ConfiguracaoNaoConfirmada("As permissões do arquivo de configuração do agente não foram confirmadas.")
    codigo, saida = executar(["perl", "-e", LEITOR, *settings])
    if codigo:
        raise ConfiguracaoNaoConfirmada("Não foi possível ler a configuração efetiva do agente.")
    efetivos = dict(linha.split("=", 1) for linha in saida.split("\n") if "=" in linha)
    divergentes = [nome for nome, valor in settings.items() if efetivos.get(nome) != valor]
    if divergentes:
        raise ConfiguracaoNaoConfirmada(f"O agente não está usando os valores esperados de: {', '.join(divergentes)}. "
                                        "Confira os outros arquivos em /etc/glpi-agent.")


def avisar_opcoes(nomes, notify):
    """As opções do serviço (OPTIONS) valem mais que os arquivos de configuração, e não são alteradas aqui."""
    texto = executar(["systemctl", "show", "-p", "Environment", "-p", "EnvironmentFiles", "-p", "ExecStart", "glpi-agent"])[1]
    for caminho in re.findall(r"^EnvironmentFiles=(\S+)", texto, re.M):
        with contextlib.suppress(OSError):
            texto += "\n" + Path(caminho).read_text(encoding="utf-8", errors="replace")
    usadas = set(re.findall(r"(?:^|[\s\"'=])--?([A-Za-z][\w-]*)", texto, re.M))
    usadas |= {longa for curta, longa in (("s", "server"), ("t", "tag")) if curta in usadas}
    sobrepostas = sorted(usadas & ({*nomes, "conf-file", "config"} - {"no-httpd"}))
    if sobrepostas:
        notify(f"Atenção: o serviço glpi-agent define opções que valem mais que esta configuração: {', '.join(sobrepostas)}. "
               "Confira com systemctl cat glpi-agent.")


def servico(acao):
    if executar(["systemctl", acao, "glpi-agent"])[0]:
        raise ValueError(f"O comando systemctl {acao} glpi-agent falhou.")


def estado_servico():
    return tuple(executar(["systemctl", consulta, "glpi-agent"])[0] == 0 for consulta in ("is-active", "is-enabled"))


def instalar_pacotes(distro, copia, notify):
    def etapa(inicio, espera, comando):
        notify(f"{inicio} (até {LIMITE_PACOTES} segundos).")
        return executar(comando, LIMITE_PACOTES, copia.parent,
                        lambda segundos: notify(f"Aguardando {espera}: {segundos} de {LIMITE_PACOTES} segundos."))

    if usa_apt(distro):
        if etapa("Atualizando as listas de pacotes", "a atualização das listas de pacotes", ["apt-get", "update"])[0]:
            notify("O apt-get update falhou. A instalação continua com as listas de pacotes atuais.")
        # O agente só valida HTTPS com este pacote, que é apenas recomendado pelo .deb oficial.
        preparo = ["apt-get", "-y", "-o", "DPkg::Lock::Timeout=300", "install", "libio-socket-ssl-perl"]
    else:
        # Módulos usados pelo instalador oficial e ausentes na instalação mínima.
        preparo = ["dnf", "-y", "install", "perl-interpreter", "perl-constant", "perl-parent", "perl-IO", "dnf-plugins-core"]
    for inicio, espera, comando in (
            ("Instalando os pacotes necessários", "a instalação dos pacotes necessários", preparo),
            ("Instalando o serviço do GLPI Agent", "a instalação do GLPI Agent", ["perl", str(copia), "--no-question", "--verbose"])):
        codigo, saida = etapa(inicio, espera, comando)
        if codigo:
            for linha in re.sub(r"//[^/\s]*@", "//***@", saida).strip().splitlines()[-10:]:
                notify(f"  {linha}")
            raise ValueError(f"A instalação dos pacotes falhou (código {codigo}).")
    if not agente_instalado(distro):
        raise ValueError("O instalador oficial terminou, mas o pacote glpi-agent não foi encontrado.")


def inventario_imediato(notify):
    notify(f"Agente instalado e configurado. Enviando o primeiro inventário para o computador aparecer "
           f"no GLPI agora (até {LIMITE_INVENTARIO} segundos; depois disso, o serviço envia no próximo ciclo).")
    # Mesmo ambiente do serviço, sem o proxy de quem executa: o teste precisa valer para as próximas execuções.
    with TemporaryFile(dir=str(TEMPORARIOS)) as saida, \
            subprocess.Popen([AGENTE, "--force", "--full", "--logger=stderr"], stdin=subprocess.DEVNULL, stdout=saida,
                             stderr=subprocess.STDOUT, cwd="/", env=AMBIENTE, start_new_session=True) as processo:
        inicio = time.monotonic()
        try:
            while processo.poll() is None:
                decorrido = time.monotonic() - inicio
                if decorrido >= LIMITE_INVENTARIO:
                    encerrar_grupo(processo)
                    notify("Tempo limite do inventário imediato atingido. O agente já está instalado; "
                           "o serviço enviará o inventário no próximo ciclo.")
                    return False
                try:
                    processo.wait(min(INTERVALO_AVISO, LIMITE_INVENTARIO - decorrido))
                except subprocess.TimeoutExpired:
                    segundos = int(time.monotonic() - inicio)
                    if segundos < LIMITE_INVENTARIO:
                        notify(f"Aguardando o agente enviar o primeiro inventário: {segundos} de {LIMITE_INVENTARIO} segundos.")
        except BaseException:
            encerrar_grupo(processo)
            raise
        saida.seek(0)
        texto = saida.read()
    # O agente quase sempre termina com código 0; a saída pode ter dados sensíveis e não vai para o log.
    confirmado = processo.returncode == 0 and b"[error]" not in texto and b"running task Inventory" in texto
    if confirmado:
        notify("Inventário imediato concluído. Confirme no GLPI se o computador apareceu.")
    return confirmado


def restaurar(anterior, estado, notify):
    ignorar_sinais()
    restaurado = True
    try:
        if anterior is not None:
            gravar(anterior)
        elif CONF.exists():
            CONF.unlink()
    except OSError:
        restaurado = False
    try:
        for acao in ("enable" if estado[1] else "disable", "restart" if estado[0] else "stop"):
            executar(["systemctl", acao, "glpi-agent"])
        restaurado = estado_servico() == estado and restaurado
    except (OSError, ValueError):
        restaurado = False
    notify("A configuração anterior e o estado do serviço foram restaurados." if restaurado else
           f"Não foi possível restaurar tudo. Confira {CONF} e o serviço glpi-agent.")


def instalar(config, distro, copia, notify):
    """Devolve se o inventário imediato foi confirmado."""
    settings = agent_settings(config)
    dados = conteudo(settings)
    estado = estado_servico()
    anterior = CONF.read_bytes() if CONF.exists() else None
    try:
        if agente_instalado(distro):
            notify("GLPI Agent já instalado. A configuração existente será atualizada.")
        else:
            with sinais_adiados():
                instalar_pacotes(distro, copia, notify)
        notify("Parando o serviço para aplicar a configuração.")
        servico("stop")
        notify("Aplicando a configuração autorizada ao agente.")
        gravar(dados)
        conferir(settings)
        notify("Configuração gravada. Acesso restrito ao root conferido.")
        avisar_opcoes(settings, notify)
        confirmado = inventario_imediato(notify)
        # Sem o estado anterior, o serviço envia um inventário completo ao novo destino.
        for arquivo in ESTADO.glob("*/last_state.json"):
            arquivo.unlink()
        notify("Iniciando o serviço para manter os inventários agendados.")
        servico("enable")
        servico("start")
        time.sleep(ESPERA_SERVICO)
        if estado_servico() != (True, True):
            raise ValueError("O serviço glpi-agent não permaneceu ativo.")
        notify(f"Serviço em execução com a etiqueta {settings['tag']}. Confira o horário do inventário e a entidade no GLPI.")
    except BaseException:
        restaurar(anterior, estado, notify)
        raise
    return confirmado


def aplicar_configuracao(notify):
    """Reaplica as permissões e confere a configuração, sem contatar o GLPI nem alterar credenciais."""
    if not agente_instalado(distribuicao(OS_RELEASE.read_text(encoding="utf-8"))[0]):
        notify("Falha: GLPI Agent não encontrado neste computador.")
        return 7
    try:
        try:
            descritor = os.open(str(CONF), os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            raise ConfiguracaoNaoConfirmada("A configuração deste instalador não existe.") from None
        with os.fdopen(descritor, "rb") as arquivo:
            os.fchown(descritor, *DONO)
            os.fchmod(descritor, 0o600)
            texto = arquivo.read().decode("utf-8", "replace")
        valores = {nome: valor for nome, _, valor in re.findall(r"^([\w-]+) = ([\"'])(.*)\2$", texto, re.M)}
        try:
            settings = agent_settings({"server": valores.get("server"), "tag": valores.get("tag"),
                                       "client_id": valores.get("oauth-client-id"),
                                       "client_secret": valores.get("oauth-client-secret")})
        except ValueError:
            raise ConfiguracaoNaoConfirmada("A configuração deste instalador está incompleta ou foi alterada.") from None
        conferir(settings)
    except ConfiguracaoNaoConfirmada as erro:
        notify(f"Falha: {erro} As credenciais foram mantidas. Execute o instalador completo; se repetir, solicite apoio à Infra.")
        return 8
    avisar_opcoes(settings, notify)
    notify("Configuração do agente aplicada e conferida.")
    return 0


def preparar(opcoes, pasta, notify):
    """Tudo o que pode impedir a instalação é conferido antes de solicitar a autorização."""
    distro, versao = distribuicao(OS_RELEASE.read_text(encoding="utf-8"))
    if not SYSTEMD.is_dir():
        raise ValueError("Este instalador requer um sistema iniciado com systemd.")
    for nome, caminhos in INCOMPATIVEIS:
        if any(os.path.lexists(caminho) for caminho in caminhos):
            raise ValueError(f"Há uma instalação do GLPI Agent por {nome}. Remova-a antes de continuar.")
    portal, oficial, sha256 = public_config()
    notify("Verificando a integridade do instalador oficial do agente.")
    copia = copia_conferida(oficial, sha256, pasta)
    if not agente_instalado(distro):
        autorizar_repositorios(repositorios_ausentes(distro, versao), opcoes, notify)
        if usa_apt(distro):
            aguardar_apt(notify)
    elif executar(["perl", "-MIO::Socket::SSL", "-e", "1"])[0]:
        raise ValueError("O agente instalado não tem suporte a HTTPS. Instale o pacote "
                         f"{'libio-socket-ssl-perl' if usa_apt(distro) else 'perl-IO-Socket-SSL'} e execute novamente.")
    return portal, distro, copia


def executar_instalador(opcoes, notify):
    if not pasta_protegida(PASTA):
        notify("Falha: extraia o pacote como root em /opt/InstaladorGLPI, com escrita permitida só ao root, e execute novamente.")
        return 6
    codigo, falha = (4, "Falha") if opcoes.aplicar_configuracao else (3, "Falha na preparação ou autorização")
    tratar_sinais(interromper)
    try:
        with trava():
            if opcoes.aplicar_configuracao:
                return aplicar_configuracao(notify)
            notify("Conferindo o pacote e solicitando autorização ao GLPI.")
            with TemporaryDirectory(prefix="instalador-glpi-", dir=str(TEMPORARIOS)) as pasta:
                portal, distro, copia = preparar(opcoes, pasta, notify)
                maquina = nome_do_computador()
                with aviso_de_execucao(notify):  # Só depois da pergunta sobre os repositórios.
                    config = obtain_config(portal, notify, lambda: False, approval_code(notify), maquina,
                                           uuid=uuid_do_computador())
                    codigo, falha = 4, "Falha ao instalar ou configurar o agente"
                    notify("Autorização recebida. Iniciando a instalação ou reconfiguração do agente.")
                    confirmado = instalar(config, distro, copia, notify)
    except KeyboardInterrupt:
        notify("Execução interrompida.")
        return 130
    except (OSError, ValueError) as erro:
        notify(f"{falha}: {erro}")
        return codigo
    except Exception as erro:  # Só o tipo: a mensagem pode ter dados recebidos do GLPI.
        notify(f"Falha inesperada ({type(erro).__name__}). Confira a última etapa registrada.")
        return codigo
    if not confirmado:
        notify("Agente configurado e serviço ativo, mas o inventário imediato não foi confirmado. "
               "Confira a rede e o GLPI; o serviço tentará novamente. Detalhes: journalctl -u glpi-agent.")
        return 9
    notify("Instalação ou reconfiguração concluída. Confirme no GLPI se o inventário foi recebido.")
    return 0


def abrir_saida():
    # No Python 3.6 com LC_ALL=C, a saída padrão não aceita acentos.
    return open(1, "w", buffering=1, encoding="utf-8", errors="replace", closefd=False)


def main(args):
    with contextlib.redirect_stdout(abrir_saida()):
        parser = argparse.ArgumentParser(prog="instalador.sh", allow_abbrev=False,
                                         description="Instala ou reconfigura o GLPI Agent com autorização do GLPI.")
        modo = parser.add_mutually_exclusive_group()
        modo.add_argument("--silent", action="store_true", help="não faz perguntas")
        modo.add_argument("--aplicar-configuracao", action="store_true",
                          help="reaplica as permissões e confere a configuração, sem contatar o GLPI")
        parser.add_argument("--permitir-repositorios", action="store_true",
                            help="permite ativar EPEL e CRB/PowerTools quando forem necessários")
        parser.add_argument("--log-file", metavar="ARQUIVO", help="grava também em um arquivo novo")
        try:
            opcoes = parser.parse_args(args)
        except SystemExit as encerramento:
            return 1 if encerramento.code else 0
        if os.geteuid() != 0:
            print("Falha: execute como root, por exemplo com sudo.")
            return 2
        registro = None
        if opcoes.log_file:
            try:
                descritor = os.open(opcoes.log_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            except OSError:
                print("Falha: não foi possível criar o log. Informe um arquivo que ainda não exista, em uma pasta existente.")
                return 5
            registro = os.fdopen(descritor, "w", encoding="utf-8", errors="replace")

        uma_por_vez = threading.Lock()  # O aviso de execução escreve de outra thread.

        def notify(texto):
            with uma_por_vez:
                linha = time.strftime("[%Y-%m-%d %H:%M:%S] ") + texto
                # Terminal fechado ou disco cheio não podem interromper a restauração.
                with contextlib.suppress(OSError):
                    print(linha, flush=True)
                if registro:
                    with contextlib.suppress(OSError):
                        registro.write(linha + "\n")
                        registro.flush()

        interativo = not (opcoes.silent or opcoes.aplicar_configuracao)
        notify("Iniciando o instalador." if interativo else "Iniciando o instalador em modo silencioso.")
        codigo = executar_instalador(opcoes, notify)
        notify(f"Instalador encerrado (código {codigo}).")
        if registro:
            with contextlib.suppress(OSError):
                registro.close()
        return codigo


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
