import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

LINUX = sys.platform.startswith("linux")
PASTA = Path(__file__).resolve().parents[1] / "linux"
if LINUX:
    sys.path.insert(0, str(PASTA))
    import instalador as installer
    PASTA_PROTEGIDA = installer.pasta_protegida

SEGREDO = "segredo-ficticio#'1"
DEBIAN = 'NAME="Debian GNU/Linux"\nVERSION_ID="12"\nID=debian\n'
ROCKY = 'NAME="Rocky Linux"\nID="rocky"\nID_LIKE="rhel centos fedora"\nVERSION_ID="8.10"\n'


class Sistema:
    """dpkg, rpm, dnf, systemctl e o leitor de configuração do agente, sem tocar no sistema real."""

    def __init__(self):
        self.chamadas, self.pastas = [], []
        self.instalado = self.ativo = self.habilitado = False
        self.falhas = {}
        self.opcoes = "Environment=OPTIONS=\nExecStart={ argv[]=/usr/bin/glpi-agent --daemon --no-fork $OPTIONS ; }"
        self.repositorios = "repo id repo name\nappstream Rocky\nbaseos Rocky"
        self.epel = False
        self.sobreposto = {}

    def __call__(self, args, limite=60, pasta="/", avisar=None):
        self.chamadas.append(list(args))
        if avisar:
            avisar(15)
        self.pastas.append(str(pasta))
        comando = " ".join(args)
        for trecho, resposta in self.falhas.items():
            if trecho in comando:
                if isinstance(resposta, BaseException):
                    raise resposta
                return resposta
        if args[0] == "dpkg-query":
            return (0, "install ok installed") if self.instalado else (1, "")
        if args[:2] == ["rpm", "-q"]:
            return (0 if (self.epel if "epel-release" in args else self.instalado) else 1), ""
        if "repolist" in args:
            return 0, self.repositorios
        if "--no-question" in args:
            self.instalado = self.ativo = self.habilitado = True
        if args[0] == "systemctl":
            return self.systemctl(args[1])
        if "GLPI::Agent::Config" in comando:
            return self.leitor(args)
        return 0, ""

    def systemctl(self, acao):
        if acao == "show":
            return 0, self.opcoes
        if acao in ("is-active", "is-enabled"):
            return (0 if (self.ativo if acao == "is-active" else self.habilitado) else 3), ""
        self.ativo = {"start": True, "restart": True, "stop": False}.get(acao, self.ativo)
        self.habilitado = {"enable": True, "disable": False}.get(acao, self.habilitado)
        return 0, ""

    def leitor(self, args):
        texto = installer.CONF.read_text(encoding="utf-8")
        valores = {nome: valor[1:-1] for nome, valor in re.findall(r"^([\w-]+) = (.+)$", texto, re.M)}
        valores.update(self.sobreposto)
        return 0, "".join(f"{nome}={valores.get(nome, '')}\n" for nome in args if nome in valores)

    def usou(self, trecho):
        return any(trecho in " ".join(chamada) for chamada in self.chamadas)


@unittest.skipUnless(LINUX, "Requer Linux")
class LinuxTestCase(unittest.TestCase):
    def setUp(self):
        self.pasta = Path(self.enterContext(TemporaryDirectory()))
        self.sistema = Sistema()
        self.mensagens = []
        self.config = {"tag": "7", "server": "https://glpi.example.test/front/inventory.php",
                       "client_id": "client", "client_secret": SEGREDO}
        self.pacote = self.pasta / "pacote"
        self.pacote.mkdir()
        self.oficial = self.pacote / "glpi-agent-1.21-linux-installer.pl"
        self.oficial.write_bytes(b"instalador oficial")
        self.sha256 = hashlib.sha256(b"instalador oficial").hexdigest()
        (self.pasta / "conf.d").mkdir(mode=0o755)
        (self.pasta / "os-release").write_text(DEBIAN, encoding="utf-8")
        self.agente = self.pasta / "glpi-agent"
        self.agente_responde("echo '[info] running task Inventory' >&2")
        self.estado = self.pasta / "var" / "https..__glpi.example.test" / "last_state.json"
        for nome, valor in {
            "DONO": (os.getuid(), os.getgid()), "PASTA": self.pacote, "CONF": self.pasta / "conf.d" / "99-instalador-glpi.cfg",
            "ESTADO": self.pasta / "var", "TRAVA": self.pasta / "trava", "TEMPORARIOS": self.pasta,
            "UUID_DMI": self.pasta / "product_uuid",
            "TRAVAS_APT": (self.pasta / "lock-frontend", self.pasta / "lists-lock"),
            "OS_RELEASE": self.pasta / "os-release", "SYSTEMD": self.pasta, "AGENTE": str(self.agente),
            "INCOMPATIVEIS": (("Snap", (str(self.pasta / "snap"),)),), "ESPERA_SERVICO": 0, "executar": self.sistema,
        }.items():
            self.enterContext(patch.object(installer, nome, valor))
        self.enterContext(patch.object(installer.os, "geteuid", return_value=0))
        self.protegida = self.enterContext(patch.object(installer, "pasta_protegida", return_value=True))
        self.enterContext(patch.object(installer, "public_config", side_effect=lambda: (
            "https://glpi.example.test/plugins/x", self.oficial, self.sha256)))
        self.pair = self.enterContext(patch.object(installer, "obtain_config", return_value=self.config))
        for sinal in installer.SINAIS:
            self.addCleanup(signal.signal, sinal, signal.getsignal(sinal))

    def agente_responde(self, script):
        self.agente.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
        self.agente.chmod(0o755)

    def modo(self, caminho):
        return stat.S_IMODE(os.lstat(str(caminho)).st_mode)

    def main(self, *args):
        saida = io.StringIO()
        with patch.object(installer, "abrir_saida", return_value=saida):
            codigo = installer.main(list(args))
        self.saida = saida.getvalue()
        return codigo

    def etapas(self):
        """As mensagens do terminal, sem a data e a hora que cada linha precisa ter."""
        linhas = self.saida.splitlines()
        for linha in linhas:
            self.assertRegex(linha, r"^\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\] \S")
        return [linha[22:] for linha in linhas]

    def aprovar(self, portal, notify, cancelled, on_code, machine, uuid):
        on_code("ABCDE-FGH23", portal, machine)
        return self.config

    def instalado(self, texto="# anterior\n"):
        self.sistema.instalado = self.sistema.ativo = self.sistema.habilitado = True
        installer.CONF.write_text(texto, encoding="utf-8")


class PreRequisitosTests(LinuxTestCase):
    def test_supported_distributions(self):
        for texto, esperado in ((DEBIAN, ("debian", 12)), (ROCKY, ("rocky", 8)), ("ID=ubuntu\nVERSION_ID=\"20.04\"\n", ("ubuntu", 20)),
                                ("ID='ol'\nVERSION_ID='9.4'\n", ("ol", 9)), ("ID=\"rhel\"\nVERSION_ID=\"10.0\"\n", ("rhel", 10)),
                                ("ID=\"almalinux\"\nVERSION_ID=\"9.9\"\n", ("almalinux", 9))):
            with self.subTest(texto=texto):
                self.assertEqual(installer.distribuicao(texto), esperado)

    def test_unsupported_distributions(self):
        for texto in ("ID=debian\nVERSION_ID=\"10\"\n", "ID=debian\n", "ID=ubuntu\nVERSION_ID=\"18.04\"\n", "ID=fedora\nVERSION_ID=43\n",
                      "ID=linuxmint\nID_LIKE=\"ubuntu debian\"\nVERSION_ID=\"22\"\n", "ID=rhel\nVERSION_ID=\"7.9\"\n", ""):
            with self.subTest(texto=texto), self.assertRaisesRegex(ValueError, "não suportad"):
                installer.distribuicao(texto)

    def assert_sem_contato(self, codigo, *args):
        self.assertEqual(self.main(*args), codigo)
        self.pair.assert_not_called()
        self.assertFalse(self.sistema.usou("install"))

    def test_without_root(self):
        installer.os.geteuid.return_value = 1000
        self.assert_sem_contato(2, "--silent")

    def test_package_folder_must_be_protected(self):
        self.protegida.return_value = False
        self.assert_sem_contato(6, "--silent")

    def test_unsupported_system_stops_before_authorization(self):
        installer.OS_RELEASE.write_text("ID=arch\n", encoding="utf-8")
        self.assert_sem_contato(3, "--silent")

    def test_systemd_is_required(self):
        with patch.object(installer, "SYSTEMD", self.pasta / "ausente"):
            self.assert_sem_contato(3, "--silent")
        self.assertIn("systemd", self.saida)

    def test_incompatible_installation_stops_before_authorization(self):
        (self.pasta / "snap").symlink_to("/dev/null")
        self.assert_sem_contato(3, "--silent")
        self.assertIn("Snap", self.saida)

    def test_changed_official_installer_stops_before_authorization(self):
        self.oficial.write_bytes(b"alterado")
        self.assert_sem_contato(3, "--silent")
        self.assertIn("hash", self.saida)

    def test_installed_agent_without_https_support_stops_before_authorization(self):
        self.instalado()
        self.sistema.falhas["IO::Socket::SSL"] = (2, "")
        self.assert_sem_contato(3, "--silent")
        self.assertIn("libio-socket-ssl-perl", self.saida)

    def ocupar_apt(self, trava=0):
        """As travas do fcntl são por processo: só outro processo consegue disputar com o instalador."""
        processo = subprocess.Popen([sys.executable, "-c", "import fcntl, sys; arquivo = open(sys.argv[1], 'w'); "
                                     "fcntl.lockf(arquivo, fcntl.LOCK_EX); print('ok', flush=True); sys.stdin.read()",
                                     str(installer.TRAVAS_APT[trava])], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(processo.communicate)
        processo.stdout.readline()
        return processo

    def test_busy_apt_stops_before_authorization(self):
        for trava, uso in enumerate(("instalação de pacotes", "atualização das listas")):
            with self.subTest(uso=uso):
                processo = self.ocupar_apt(trava)
                with patch.object(installer, "LIMITE_APT", 0.3), patch.object(installer, "INTERVALO_AVISO", 0.1):
                    self.assert_sem_contato(3, "--silent")
                self.assertIn("Aguardando outro programa liberar o apt: 0 de 0.3 segundos.", self.saida)
                self.assertIn("O apt continua em uso por outro programa", self.saida)
                processo.kill()
                processo.wait()

    def test_authorization_is_requested_after_apt_is_released(self):
        processo = self.ocupar_apt()
        with patch.object(installer.time, "sleep", side_effect=lambda _: (processo.kill(), processo.wait())):
            self.assertEqual(self.main("--silent"), 0)
        self.pair.assert_called_once()
        self.assertIn("Aguardando outro programa liberar o apt: 0 de 300 segundos.", self.saida)

    def test_busy_apt_does_not_matter_when_no_package_is_installed(self):
        self.ocupar_apt()
        self.instalado()
        self.assertEqual(self.main("--silent"), 0)
        self.assertNotIn("liberar o apt", self.saida)

    def test_one_execution_at_a_time(self):
        with installer.trava():
            self.assert_sem_contato(3, "--silent")
            self.assertEqual(self.main("--aplicar-configuracao"), 4)
        self.assertIn("em andamento", self.saida)
        self.assertEqual(self.modo(installer.TRAVA), 0o600)
        self.assertEqual(self.main("--silent"), 0)

    def test_machine_name_is_the_short_one_registered_by_the_agent(self):
        with patch.object(installer.socket, "gethostname", return_value="servidor-01.setor.exemplo.edu.br"):
            self.assertEqual(self.main("--silent"), 0)
        self.assertEqual(self.pair.call_args.args[4], "servidor-01")
        for invalido in ("máquina", "nome com espaço", "", ".exemplo"):
            with self.subTest(nome=invalido), patch.object(installer.socket, "gethostname", return_value=invalido), \
                    self.assertRaises(ValueError):
                installer.nome_do_computador()

    def test_uuid_is_read_from_the_same_file_as_the_agent(self):
        installer.UUID_DMI.write_text("4c4c4544-0000-4000-8000-000000000001\n", encoding="utf-8")
        self.assertEqual(self.main("--silent"), 0)
        self.assertEqual(self.pair.call_args.kwargs, {"uuid": "4c4c4544-0000-4000-8000-000000000001"})
        installer.UUID_DMI.unlink()
        self.assertEqual(installer.uuid_do_computador(), "")
        installer.UUID_DMI.write_bytes(b"\xff\n")
        self.assertEqual(installer.uuid_do_computador(), "")

    def test_folder_protection_checks_owner_and_mode_up_to_the_root(self):
        def lstat(caminho):
            return os.stat_result((modos.get(str(caminho), 0o40755), 0, 0, 0, donos.get(str(caminho), 0), 0, 0, 0, 0, 0))

        pasta = Path("/opt/InstaladorGLPI")
        for modos, donos, esperado in (({}, {}, True), ({"/opt": 0o40777}, {}, False), ({"/opt/InstaladorGLPI": 0o40775}, {}, False),
                                       ({}, {"/opt/InstaladorGLPI/a.py": 1000}, False),
                                       ({"/opt/InstaladorGLPI/a.py": 0o100666}, {}, False)):
            with self.subTest(modos=modos, donos=donos), patch.object(installer, "DONO", (0, 0)), \
                    patch.object(installer.os, "lstat", side_effect=lstat), \
                    patch.object(Path, "iterdir", return_value=[pasta / "a.py"]):
                self.assertEqual(PASTA_PROTEGIDA(pasta), esperado)


class RepositoriosTests(LinuxTestCase):
    def setUp(self):
        super().setUp()
        installer.OS_RELEASE.write_text(ROCKY, encoding="utf-8")

    def test_silent_mode_requires_the_explicit_option_before_authorization(self):
        self.assertEqual(self.main("--silent"), 3)
        self.pair.assert_not_called()
        for texto in ("powertools", "EPEL", "--permitir-repositorios"):
            self.assertIn(texto, self.saida)

    def test_explicit_option_allows_the_repositories(self):
        self.assertEqual(self.main("--silent", "--permitir-repositorios"), 0)
        self.assertTrue(self.sistema.usou("--no-question"))

    def test_interactive_mode_asks_for_confirmation(self):
        for resposta, codigo in (("s", 0), ("", 3), ("n", 3)):
            self.sistema.instalado = False
            with self.subTest(resposta=resposta), patch("builtins.input", return_value=resposta):
                self.assertEqual(self.main(), codigo)
        with patch("builtins.input", side_effect=EOFError):
            self.sistema.instalado = False
            self.assertEqual(self.main(), 3)

    def test_nothing_is_asked_when_already_enabled_or_not_needed(self):
        self.sistema.repositorios += "\npowertools Rocky"
        self.sistema.epel = True
        self.assertEqual(self.main("--silent"), 0)
        self.sistema.repositorios, self.sistema.epel = "", False
        self.assertEqual(self.main("--silent"), 0)  # Agente já instalado.

    def test_repository_name_by_distribution(self):
        for distro, versao, esperado in (("rocky", 9, "crb"), ("almalinux", 8, "powertools"), ("ol", 9, "ol9_codeready_builder"),
                                         ("rhel", 9, f"codeready-builder-for-rhel-9-{os.uname().machine}-rpms")):
            with self.subTest(distro=distro, versao=versao):
                self.assertEqual(installer.repositorios_ausentes(distro, versao), [esperado, "EPEL"])


class ConfiguracaoTests(LinuxTestCase):
    def test_values_are_quoted_and_unsafe_values_are_refused(self):
        texto = installer.conteudo({"a": "x#y", "b": "tem'aspas", "c": 'tem"aspas', "d": " espaço "}).decode("utf-8")
        for linha in ('a = "x#y"', 'b = "tem\'aspas"', "c = 'tem\"aspas'", 'd = " espaço "'):
            self.assertIn(linha + "\n", texto)
        for valor in ("a\nb", "a\rb", "a\x00b", "a\x01b", "\"e'", "a\u2028b", "\ud800"):
            with self.subTest(valor=valor), self.assertRaisesRegex(ValueError, "client-x") as erro:
                installer.conteudo({"client-x": valor})
            self.assertNotIn(valor, str(erro.exception))

    def test_comma_is_refused_because_the_agent_splits_the_value(self):
        self.pair.return_value = {**self.config, "client_secret": "a,b"}
        self.assertEqual(self.main("--silent"), 4)
        self.assertFalse(installer.CONF.exists() or self.sistema.usou("install"))

    def test_file_is_restricted_from_creation_and_replaced_atomically(self):
        installer.CONF.write_text("anterior", encoding="utf-8")
        installer.CONF.chmod(0o644)
        original, vistos = os.replace, []

        def substituir(origem, destino):
            vistos.append((self.modo(origem), Path(origem).suffix, installer.CONF.read_text(encoding="utf-8")))
            original(origem, destino)

        anterior = os.umask(0)
        self.addCleanup(os.umask, anterior)
        with patch.object(installer.os, "replace", side_effect=substituir):
            installer.gravar(b"novo")
        self.assertEqual(vistos, [(0o600, "", "anterior")])
        self.assertEqual((installer.CONF.read_bytes(), self.modo(installer.CONF)), (b"novo", 0o600))

    def test_interrupted_write_keeps_the_previous_file_and_leaves_no_copy(self):
        installer.CONF.write_text("anterior", encoding="utf-8")
        with patch.object(installer.os, "replace", side_effect=OSError(28, "sem espaço")), self.assertRaises(OSError):
            installer.gravar(b"novo")
        self.assertEqual([p.name for p in installer.CONF.parent.iterdir()], [installer.CONF.name])
        self.assertEqual(installer.CONF.read_text(encoding="utf-8"), "anterior")

    def test_wrong_permission_is_not_confirmed(self):
        settings = installer.agent_settings(self.config)
        installer.gravar(installer.conteudo(settings))
        installer.conferir(settings)
        installer.CONF.chmod(0o640)
        with self.assertRaises(installer.ConfiguracaoNaoConfirmada):
            installer.conferir(settings)

    def test_value_overridden_by_another_file_is_not_confirmed(self):
        settings = installer.agent_settings(self.config)
        installer.gravar(installer.conteudo(settings))
        self.sistema.sobreposto = {"server": "https://outro.example.test/", "oauth-client-secret": "outro-segredo"}
        with self.assertRaises(installer.ConfiguracaoNaoConfirmada) as erro:
            installer.conferir(settings)
        self.assertIn("server, oauth-client-secret", str(erro.exception))
        self.assertNotIn("outro-segredo", str(erro.exception))

    def test_service_options_that_override_the_files_are_reported(self):
        ambiente = self.pasta / "opcoes"
        ambiente.write_text("OPTIONS=--tag=outra\n", encoding="utf-8")
        self.sistema.opcoes = (f'Environment="OPTIONS=--server=https://u:senha@x --debug --no-category=software"\n'
                               f"EnvironmentFiles={ambiente} (ignore_errors=yes)\nExecStart={{ argv[]=glpi-agent --no-fork ; }}")
        installer.avisar_opcoes(["server", "tag", "debug", "no-httpd"], self.mensagens.append)
        self.assertEqual(len(self.mensagens), 1)
        self.assertIn("debug, server, tag", self.mensagens[0])
        self.assertNotIn("senha", self.mensagens[0])
        self.sistema.opcoes = "Environment=OPTIONS=--no-category=software\nExecStart={ argv[]=glpi-agent --daemon --no-fork ; }"
        installer.avisar_opcoes(["server", "tag", "debug"], self.mensagens.append)
        self.assertEqual(len(self.mensagens), 1)


class InstalacaoTests(LinuxTestCase):
    def test_new_installation(self):
        self.estado.parent.mkdir(parents=True)
        self.estado.write_text("{}", encoding="utf-8")
        self.assertEqual(self.main("--silent"), 0)
        oficial = next(c for c in self.sistema.chamadas if "--no-question" in c)
        self.assertEqual((oficial[0], Path(oficial[1]).name), ("perl", self.oficial.name))
        self.assertNotEqual(Path(oficial[1]).parent, self.pacote)  # Executa a cópia conferida.
        self.assertEqual(self.sistema.pastas[self.sistema.chamadas.index(oficial)], str(Path(oficial[1]).parent))
        self.assertFalse(Path(oficial[1]).exists())
        self.assertTrue(self.sistema.usou("libio-socket-ssl-perl"))
        self.assertTrue(self.sistema.ativo and self.sistema.habilitado)
        self.assertFalse(self.estado.exists())
        texto = installer.CONF.read_text(encoding="utf-8")
        for linha in ('server = "https://glpi.example.test/front/inventory.php"', 'tag = "7"', f'oauth-client-secret = "{SEGREDO}"',
                      'no-ssl-check = "0"', 'debug = "0"', 'no-httpd = "1"', 'delaytime = "10"'):
            self.assertIn(linha, texto)

    def test_each_stage_is_reported(self):
        self.assertEqual(self.main("--silent"), 0)
        etapas = ["Atualizando as listas de pacotes (até 1800 segundos).",
                  "Aguardando a atualização das listas de pacotes: 15 de 1800 segundos.",
                  "Instalando os pacotes necessários (até 1800 segundos).",
                  "Aguardando a instalação dos pacotes necessários: 15 de 1800 segundos.",
                  "Instalando o serviço do GLPI Agent (até 1800 segundos).",
                  "Aguardando a instalação do GLPI Agent: 15 de 1800 segundos.",
                  "Aplicando a configuração", "Enviando o primeiro inventário", "Inventário imediato concluído.", "Iniciando o serviço"]
        posicoes = [self.saida.find(etapa) for etapa in etapas]
        self.assertNotIn(-1, posicoes)
        self.assertEqual(posicoes, sorted(posicoes))

    def test_output_follows_the_silent_windows_installer(self):
        self.instalado()
        self.pair.side_effect = self.aprovar
        log = self.pasta / "instalacao.log"
        with patch.object(installer.socket, "gethostname", return_value="pc-teste.example.test"):
            self.assertEqual(self.main("--silent", "--log-file", str(log)), 0)
        self.assertEqual(self.etapas(), [
            "Iniciando o instalador em modo silencioso.",
            "Conferindo o pacote e solicitando autorização ao GLPI.",
            "Verificando a integridade do instalador oficial do agente.",
            "Solicitação enviada. Código de aprovação: ABCDE-FGH23. Aguardando aprovação no GLPI.",
            "No GLPI, acesse Configurar > Instalador do inventário, informe o código e confira se o computador exibido é pc-teste.",
            "Autorização recebida. Iniciando a instalação ou reconfiguração do agente.",
            "GLPI Agent já instalado. A configuração existente será atualizada.",
            "Parando o serviço para aplicar a configuração.",
            "Aplicando a configuração autorizada ao agente.",
            "Configuração gravada. Acesso restrito ao root conferido.",
            "Agente instalado e configurado. Enviando o primeiro inventário para o computador aparecer no GLPI agora "
            "(até 300 segundos; depois disso, o serviço envia no próximo ciclo).",
            "Inventário imediato concluído. Confirme no GLPI se o computador apareceu.",
            "Iniciando o serviço para manter os inventários agendados.",
            "Serviço em execução com a etiqueta 7. Confira o horário do inventário e a entidade no GLPI.",
            "Instalação ou reconfiguração concluída. Confirme no GLPI se o inventário foi recebido.",
            "Instalador encerrado (código 0)."])
        self.assertEqual(log.read_text(encoding="utf-8"), self.saida)

    def test_installed_agent_only_gets_the_configuration(self):
        self.instalado()
        self.assertEqual(self.main("--silent"), 0)
        self.assertFalse(self.sistema.usou("--no-question") or self.sistema.usou("apt-get"))
        self.assertIn("já instalado", self.saida)
        self.assertIn('tag = "7"', installer.CONF.read_text(encoding="utf-8"))

    def test_credentials_are_never_in_arguments_or_messages(self):
        log = self.pasta / "instalacao.log"
        self.agente_responde("echo \"[error] falha com segredo-ficticio e client\" >&2")
        self.assertEqual(self.main("--silent", "--log-file", str(log)), 9)
        for texto in (self.saida, log.read_text(encoding="utf-8"), str(self.sistema.chamadas)):
            self.assertNotIn("segredo-ficticio", texto)

    def falha(self, trecho, resposta):
        self.instalado()
        self.sistema.falhas[trecho] = resposta
        return self.main("--silent")

    def assert_restaurado(self, ativo=True, habilitado=True):
        self.assertEqual(installer.CONF.read_text(encoding="utf-8"), "# anterior\n")
        self.assertEqual(self.modo(installer.CONF), 0o600)
        self.assertEqual((self.sistema.ativo, self.sistema.habilitado), (ativo, habilitado))

    def test_unconfirmed_configuration_restores_the_previous_state(self):
        self.assertEqual(self.falha("GLPI::Agent::Config", (1, "erro com segredo-ficticio")), 4)
        self.assert_restaurado()
        self.assertIn("restaurad", self.saida)
        self.assertNotIn("segredo-ficticio", self.saida)

    def test_service_that_does_not_start_restores_the_previous_state(self):
        self.assertEqual(self.falha("systemctl start", (1, "")), 4)
        self.assert_restaurado()

    def test_stopped_service_stays_stopped_after_a_failure(self):
        self.instalado()
        self.sistema.ativo = self.sistema.habilitado = False
        self.sistema.falhas["GLPI::Agent::Config"] = (1, "")
        self.assertEqual(self.main("--silent"), 4)
        self.assert_restaurado(ativo=False, habilitado=False)

    def test_failure_in_a_new_installation_leaves_no_credentials(self):
        self.sistema.falhas["GLPI::Agent::Config"] = (1, "")
        self.assertEqual(self.main("--silent"), 4)
        self.assertFalse(installer.CONF.exists())
        self.assertFalse(self.sistema.ativo or self.sistema.habilitado)

    def test_official_installer_failure_is_reported(self):
        self.sistema.falhas["--no-question"] = (255, "https://usuario:senha@proxy.example.test\nFailed to install glpi-agent")
        self.assertEqual(self.main("--silent"), 4)
        self.assertIn("Failed to install glpi-agent", self.saida)
        self.assertNotIn("usuario:senha", self.saida)
        self.assertFalse(installer.CONF.exists())

    def test_sigterm_during_the_inventory_restores_the_previous_state(self):
        self.instalado()
        marca = self.pasta / "iniciou"
        self.agente_responde(f"echo $$ > {marca}; exec sleep 60")

        def interromper():
            while not (marca.exists() and marca.read_text(encoding="utf-8").strip()):
                pass
            os.kill(os.getpid(), signal.SIGTERM)

        threading.Thread(target=interromper, daemon=True).start()
        self.assertEqual(self.main("--silent"), 130)
        self.assert_restaurado()
        with self.assertRaises(ProcessLookupError):
            os.kill(int(marca.read_text(encoding="utf-8")), 0)

    def test_signal_waits_for_the_package_manager(self):
        eventos = []

        def pacotes(args, *resto, **opcoes):
            if "--no-question" in args:
                os.kill(os.getpid(), signal.SIGINT)
                eventos.append("pacotes concluídos")
            return self.sistema(args, *resto, **opcoes)

        with patch.object(installer, "executar", side_effect=pacotes):
            self.assertEqual(self.main("--silent"), 130)
        self.assertEqual(eventos, ["pacotes concluídos"])
        self.assertFalse(installer.CONF.exists())
        self.assertFalse(self.sistema.ativo)


class InventarioTests(LinuxTestCase):
    def test_exit_code_zero_with_error_is_not_success(self):
        for script, esperado in (("echo '[info] running task Inventory' >&2", True),
                                 ("echo '[info] running task Inventory' >&2; echo '[error] No supported answer from server' >&2", False),
                                 ("echo '[info] target server0' >&2", False),
                                 ("echo '[info] running task Inventory' >&2; exit 1", False)):
            with self.subTest(script=script):
                self.agente_responde(script)
                self.assertIs(installer.inventario_imediato(self.mensagens.append), esperado)

    def test_agent_runs_with_the_same_environment_as_the_service(self):
        self.agente_responde("env >&2; echo '[info] running task Inventory' >&2; test -z \"$https_proxy$PERL5LIB\"")
        with patch.dict(os.environ, {"https_proxy": "http://proxy.example.test:3128", "PERL5LIB": "/tmp/x"}):
            self.assertTrue(installer.inventario_imediato(self.mensagens.append))

    def test_unconfirmed_inventory_keeps_the_service_and_has_its_own_exit_code(self):
        self.agente_responde("echo '[error] erro' >&2")
        self.assertEqual(self.main("--silent"), 9)
        self.assertTrue(self.sistema.ativo and installer.CONF.exists())
        self.assertNotIn("reconfiguração concluída", self.saida)

    def test_timeout_reports_progress_and_stops_the_agent_and_its_children(self):
        self.agente_responde(f"sleep 60 & echo $! > {self.pasta}/filho; wait")
        with patch.object(installer, "LIMITE_INVENTARIO", 0.6), patch.object(installer, "INTERVALO_AVISO", 0.2):
            self.assertFalse(installer.inventario_imediato(self.mensagens.append))
        self.assertIn("Aguardando o agente enviar o primeiro inventário: 0 de 0.6 segundos.", self.mensagens)
        self.assertIn("Tempo limite", self.mensagens[-1])
        filho = int((self.pasta / "filho").read_text(encoding="utf-8"))
        estado, prazo = Path(f"/proc/{filho}/stat"), time.monotonic() + 5
        # O sistema leva alguns milissegundos para encerrar o filho depois do sinal.
        with contextlib.suppress(FileNotFoundError, ProcessLookupError):
            while estado.read_text(encoding="utf-8").split()[2] != "Z":
                self.assertLess(time.monotonic(), prazo, "O processo filho continuou em execução.")
                time.sleep(0.01)


class LinhaDeComandoTests(LinuxTestCase):
    def test_execution_is_reported_while_waiting_for_the_approval(self):
        aviso = "Instalador em execução. Acompanhe a última etapa registrada."
        log = self.pasta / "execucao.log"

        def esperar(*_, **__):
            prazo = time.monotonic() + 5
            while log.read_text(encoding="utf-8").count(aviso) < 2:
                self.assertLess(time.monotonic(), prazo, "O aviso não apareceu durante a espera.")
                time.sleep(0.01)
            return self.config

        self.pair.side_effect = esperar
        antes = threading.active_count()
        with patch.object(installer, "INTERVALO_AVISO", 0.05):
            self.assertEqual(self.main("--silent", "--log-file", str(log)), 0)
        self.assertGreaterEqual(self.etapas().count(aviso), 2)
        self.assertEqual(threading.active_count(), antes)

    def test_execution_is_reported_every_15_seconds(self):
        self.assertEqual(installer.INTERVALO_AVISO, 15)

    def test_code_is_shown_with_the_menu_and_without_the_address(self):
        self.pair.side_effect = self.aprovar
        self.assertEqual(self.main(), 0)
        self.assertIn("Código de aprovação: ABCDE-FGH23", self.saida)
        self.assertIn("Configurar > Instalador do inventário", self.saida)
        self.assertNotIn("https://", self.saida)

    def test_invalid_code_is_not_shown(self):
        self.pair.side_effect = lambda portal, notify, cancelled, on_code, machine, uuid: on_code("x" * 43, portal, machine)
        self.assertEqual(self.main("--silent"), 3)
        self.assertNotIn("x" * 43, self.saida)

    def test_failed_authorization_does_not_install(self):
        self.pair.side_effect = ValueError("Solicitação expirada")
        self.assertEqual(self.main("--silent"), 3)
        self.assertFalse(self.sistema.usou("--no-question"))
        self.assertIn("Falha na preparação ou autorização: Solicitação expirada", self.etapas())

    def test_log_file_is_new_and_restricted(self):
        log = self.pasta / "execucao.log"
        self.assertEqual(self.main("--silent", "--log-file", str(log)), 0)
        self.assertEqual(self.modo(log), 0o600)
        self.assertIn("encerrado (código 0)", log.read_text(encoding="utf-8"))
        self.pair.reset_mock()
        self.assertEqual(self.main("--silent", "--log-file", str(log)), 5)
        self.pair.assert_not_called()

    def test_closed_terminal_does_not_stop_the_installation(self):
        with patch("builtins.print", side_effect=BrokenPipeError):
            self.assertEqual(self.main("--silent"), 0)
        self.assertTrue(self.sistema.ativo)

    def test_invalid_arguments(self):
        for args in (("--silent", "--aplicar-configuracao"), ("--sil",), ("--desconhecido",)):
            with self.subTest(args=args), patch("sys.stderr", io.StringIO()):
                self.assertEqual(self.main(*args), 1)
        self.pair.assert_not_called()

    def test_apply_configuration(self):
        self.assertEqual(self.main("--aplicar-configuracao"), 7)
        self.sistema.instalado = True
        self.assertEqual(self.main("--aplicar-configuracao"), 8)
        dados = installer.conteudo(installer.agent_settings(self.config))
        installer.CONF.write_bytes(dados)
        installer.CONF.chmod(0o644)
        self.assertEqual(self.main("--aplicar-configuracao"), 0)
        self.assertEqual((installer.CONF.read_bytes(), self.modo(installer.CONF)), (dados, 0o600))
        self.sistema.sobreposto = {"tag": "outra"}
        self.assertEqual(self.main("--aplicar-configuracao"), 8)
        self.assertEqual(installer.CONF.read_bytes(), dados)
        self.pair.assert_not_called()


@unittest.skipUnless(LINUX, "Requer Linux")
class ExecutarTests(unittest.TestCase):
    def test_environment_is_controlled_and_the_output_is_captured(self):
        with patch.dict(os.environ, {"PERL5LIB": "/tmp/x", "LD_PRELOAD": "", "https_proxy": "http://proxy.example.test:3128"}):
            codigo, saida = installer.executar(["/bin/sh", "-c", "env; echo erro >&2; exit 3"])
        self.assertEqual(codigo, 3)
        self.assertIn("erro", saida)
        self.assertIn("https_proxy=http://proxy.example.test:3128", saida)
        self.assertNotIn("PERL5LIB", saida)

    def test_long_command_reports_progress_and_keeps_the_output(self):
        segundos = []
        with patch.object(installer, "INTERVALO_AVISO", 1):
            resultado = installer.executar(["/bin/sh", "-c", "echo início; sleep 2.5; echo fim"], 10, avisar=segundos.append)
        self.assertEqual(resultado, (0, "início\nfim\n"))
        self.assertEqual(segundos, [1, 2])

    def test_time_limit_stops_the_whole_group(self):
        with self.assertRaisesRegex(ValueError, "limite"):
            installer.executar(["/bin/sh", "-c", "sleep 60 & wait"], 0.3)
        restantes = subprocess.run(["/bin/sh", "-c", "cat /proc/[0-9]*/cmdline 2>/dev/null | tr '\\0' ' '"],
                                   stdout=subprocess.PIPE).stdout.decode()
        self.assertNotIn("sleep 60 & wait", restantes)


@unittest.skipUnless(LINUX, "Requer Linux")
class ScriptsTests(unittest.TestCase):
    def build(self, portal, versao="v1.0.0"):
        pasta = Path(self.enterContext(TemporaryDirectory()))
        (pasta / "linux").mkdir()
        shutil.copyfile(PASTA / "build.sh", pasta / "linux" / "build.sh")
        (pasta / "files").mkdir()
        (pasta / "files" / "glpi-agent-1.21-linux-installer.pl").write_bytes(b"alterado")
        resultado = subprocess.run(["bash", "linux/build.sh"], cwd=pasta, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   env={"PATH": os.environ["PATH"], "PROVISIONING_URL": portal, "INSTALADOR_VERSAO": versao})
        self.assertNotEqual(resultado.returncode, 0)
        self.assertFalse((pasta / "dist").exists())
        return resultado.stdout.decode()

    def test_build_refuses_invalid_address_and_version(self):
        for portal in ("", "http://glpi.example.test", "https://u:s@glpi.example.test", "https://glpi.example.test/?a=1",
                       "https://glpi.example.test/#a", "https://glpi.example.test/a b", "https://glpi.example.test/\nx",
                       "https://glpi.example.test/\"", "https://"):
            with self.subTest(portal=portal):
                self.assertIn("URL HTTPS", self.build(portal))
        self.assertIn("versão", self.build("https://glpi.example.test/plugins/x", "v1/../x"))

    def test_build_refuses_a_different_official_installer(self):
        self.assertIn("diferente", self.build("https://glpi.example.test:8443/plugins/x/"))

    def instalar(self, canal, *args, entrada="", tag="v1.0.0", prerelease=False, sha256=None):
        """Executa o script com um GitHub simulado e uma pasta temporária no lugar de /opt; devolve código, saída e pedidos."""
        pasta, arquivo, pedidos = self.enterContext(TemporaryDirectory()), io.BytesIO(), []
        script = b'echo "argumentos: $*"; exit 9\n'
        with tarfile.open(fileobj=arquivo, mode="w:gz") as tar:
            membro = tarfile.TarInfo("pacote/instalador.sh")
            membro.size = len(script)
            tar.addfile(membro, io.BytesIO(script))
        pacote = arquivo.getvalue()

        class GitHub(BaseHTTPRequestHandler):
            def do_GET(self):
                pedidos.append(self.path)
                corpo = pacote if self.path == "/pacote" else json.dumps({
                    "draft": False, "prerelease": prerelease, "tag_name": tag, "assets": [{
                        "name": f"InstaladorGLPI-Linux-{tag}.tar.gz", "state": "uploaded", "browser_download_url": f"{endereco}/pacote",
                        "digest": "sha256:" + (sha256 or hashlib.sha256(pacote).hexdigest())}]}).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(corpo)

            def log_message(self, *_):
                pass

        servidor = self.enterContext(HTTPServer(("127.0.0.1", 0), GitHub))
        endereco = f"http://127.0.0.1:{servidor.server_port}"
        threading.Thread(target=servidor.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(servidor.shutdown)
        texto = (PASTA / f"instalar-silencioso-{canal}.sh").read_text(encoding="utf-8")
        for velho, novo in (("$EUID -ne 0", "0 -ne 0"), ("/usr/bin/python3", sys.executable), ("/opt/InstaladorGLPI", pasta),
                            ("https://api.github.com", endereco)):
            self.assertIn(velho, texto)
            texto = texto.replace(velho, novo)
        copia = Path(pasta) / "script.sh"
        copia.write_text(texto, encoding="utf-8")
        resultado = subprocess.run(["bash", str(copia), *args], input=entrada.encode(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return resultado.returncode, resultado.stdout.decode("utf-8"), pedidos

    RELEASES = "/repos/andrefelipeufcg/instalador-inventario-glpi/releases/"

    def test_production_installs_the_latest_release(self):
        codigo, saida, pedidos = self.instalar("producao", "--permitir-repositorios")
        self.assertEqual((codigo, pedidos), (9, [self.RELEASES + "latest", "/pacote"]))
        self.assertIn("Consultando a release mais recente no GitHub...", saida)
        self.assertRegex(saida, r"argumentos: --silent --log-file \S+/instalacao.log --permitir-repositorios\n")

    def test_production_refuses_a_homologation_release(self):
        for release in ({"prerelease": True}, {"tag": "v1.0.0-hom"}):
            with self.subTest(release=release):
                codigo, _, pedidos = self.instalar("producao", **release)
                self.assertEqual((codigo, pedidos), (3, [self.RELEASES + "latest"]))

    def test_homologation_receives_or_asks_for_the_tag(self):
        for args, entrada in ((["v1.0.0-hom"], ""), ([], "v1.0.0-hom\n")):
            with self.subTest(args=args):
                codigo, saida, pedidos = self.instalar("homologacao", *args, entrada=entrada, tag="v1.0.0-hom", prerelease=True)
                self.assertEqual((codigo, pedidos), (9, [self.RELEASES + "tags/v1.0.0-hom", "/pacote"]))
                self.assertIn("Consultando a pré-release v1.0.0-hom no GitHub...", saida)
                self.assertRegex(saida, r"argumentos: --silent --log-file \S+/instalacao.log\n")

    def test_homologation_refuses_an_invalid_tag_without_contact(self):
        for args, entrada in ((["v1.0.0"], ""), (["1.0.0-hom"], "v1.0.0-hom\n"), ([], "\n"), ([], "")):
            with self.subTest(args=args, entrada=entrada):
                codigo, saida, pedidos = self.instalar("homologacao", *args, entrada=entrada)
                self.assertEqual((codigo, pedidos), (1, []))
                self.assertIn("Tag inválida", saida)

    def test_homologation_refuses_another_release(self):
        for release in ({"tag": "v1.0.1-hom", "prerelease": True}, {"tag": "v1.0.0-hom"}):
            with self.subTest(release=release):
                codigo, _, pedidos = self.instalar("homologacao", "v1.0.0-hom", **release)
                self.assertEqual((codigo, len(pedidos)), (3, 1))

    def test_changed_package_is_not_executed(self):
        for canal, args, release in (("producao", [], {}), ("homologacao", ["v1.0.0-hom"], {"tag": "v1.0.0-hom", "prerelease": True})):
            with self.subTest(canal=canal):
                codigo, saida, _ = self.instalar(canal, *args, sha256="0" * 64, **release)
                self.assertEqual(codigo, 3)
                self.assertIn("O SHA-256 não confere", saida)
                self.assertNotIn("argumentos:", saida)

    def test_each_script_has_only_its_own_environment(self):
        producao, homologacao = ((PASTA / f"instalar-silencioso-{canal}.sh").read_text(encoding="utf-8")
                                 for canal in ("producao", "homologacao"))
        self.assertNotIn("hom", producao)
        self.assertNotIn("latest", homologacao)
