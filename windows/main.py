import argparse
import ctypes
import logging
import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event, Thread
from time import strftime
from urllib.parse import quote

import pythoncom
import pywintypes
import win32api
import win32con
import win32process
import win32security
import win32com.client
from win32com.shell import shell, shellcon
from PyQt5.QtCore import QFileInfo, Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (QApplication, QButtonGroup, QFileIconProvider, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
                             QPlainTextEdit, QRadioButton, QStackedWidget, QVBoxLayout, QWidget)

from config_manager import public_config
from glpi_installer import ConfiguracaoNaoConfirmada, aplicar_configuracao, install_agent, pacote_em_pasta_administrativa
from pairing import approval_code, obtain_config

try:
    from release_settings import VERSAO  # gerado pelo .spec no build; fora do executável não existe
except ImportError:
    VERSAO = ""
TITULO = "Instalador de inventário" + (f" ({VERSAO})" if VERSAO else "")
ORIENTACAO_PASTA = r"Extraia o pacote do instalador em C:\Program Files\InstaladorGLPI e execute novamente."
CLSID_SHELL_WINDOWS = "{9BA05972-F6A8-11CF-A442-00A0C90A8F39}"
SID_TOP_LEVEL_BROWSER = pywintypes.IID("{4C96BE40-915C-11CF-99D3-00AA004AE837}")
SWC_DESKTOP, SWFO_NEEDDISPATCH = 8, 1
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SECURITY_MANDATORY_HIGH_RID = 0x3000


def limpar_ambiente():
    """No executável, usa os plugins Qt do pacote e os certificados do repositório do Windows."""
    if getattr(sys, "frozen", False):
        for name in ("QT_QPA_PLATFORM_PLUGIN_PATH", "SSL_CERT_FILE", "SSL_CERT_DIR"):
            os.environ.pop(name, None)


def abrir_pela_sessao(alvo, parametros="", janela=1):
    """Pede ao Explorer da sessão que abra o alvo (um endereço abre no navegador padrão).

    Devolve False se não for possível."""
    try:
        area = win32com.client.Dispatch(CLSID_SHELL_WINDOWS).FindWindowSW(0, None, SWC_DESKTOP, 0, SWFO_NEEDDISPATCH)
        processo = win32api.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False,
                                        win32process.GetWindowThreadProcessId(area.HWND)[1])
        token = win32security.OpenProcessToken(processo, win32con.TOKEN_QUERY)
        sid = win32security.GetTokenInformation(token, win32security.TokenIntegrityLevel)[0]
        if sid.GetSubAuthority(sid.GetSubAuthorityCount() - 1) >= SECURITY_MANDATORY_HIGH_RID:
            return False
        navegador = area._oleobj_.QueryInterface(pythoncom.IID_IServiceProvider).QueryService(
            SID_TOP_LEVEL_BROWSER, shell.IID_IShellBrowser)
        visao = navegador.QueryActiveShellView().GetItemObject(shellcon.SVGIO_BACKGROUND, pythoncom.IID_IDispatch)
        win32com.client.Dispatch(visao).Application.ShellExecute(alvo, parametros, "", "open", janela)
    except (pywintypes.error, pythoncom.com_error, AttributeError):
        return False
    return True


def uuid_do_computador():
    """O mesmo valor que o agente envia no inventário; vazio se o Windows não informar."""
    pythoncom.CoInitialize()  # A janela consulta fora da linha de execução principal.
    try:
        for produto in win32com.client.GetObject(r"winmgmts:root\cimv2").ExecQuery("SELECT UUID FROM Win32_ComputerSystemProduct"):
            return produto.UUID or ""
    except (pythoncom.com_error, AttributeError):
        pass
    return ""


class InstallThread(QThread):
    message = pyqtSignal(str)
    code = pyqtSignal(str, str, str)
    authorized = pyqtSignal()
    def run(self):
        try:
            portal, msi, checksum = public_config()
            if not msi.is_file():
                raise ValueError("MSI ausente. Extraia todo o ZIP oficial.")
            config = obtain_config(portal, self.message.emit, self.isInterruptionRequested, self.code.emit,
                                   uuid=uuid_do_computador())
            if not self.isInterruptionRequested():
                self.authorized.emit()
                install_agent(msi, checksum, config, self.message.emit)
        except ValueError as exc:
            self.message.emit(str(exc))
        except (OSError, RuntimeError, KeyError) as exc:
            self.message.emit(f"Falha em {type(exc).__name__} (código {getattr(exc, 'winerror', None)}). Verifique o pacote, a conexão com o GLPI e o serviço Windows.")
        except Exception as exc:
            self.message.emit(f"Falha na instalação ({type(exc).__name__}).")


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(TITULO)
        self.resize(600, 340)
        layout = QVBoxLayout(self)
        self.status = QLabel("Inicie a instalação para obter o código de autorização.")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.status)
        self.open_portal = QPushButton("Abrir a tela de aprovação do GLPI")
        self.open_portal.setMinimumHeight(38)
        self.open_portal.clicked.connect(self.open_in_browser)
        self.instructions = QLabel()
        self.instructions.setTextFormat(Qt.PlainText)
        self.instructions.setWordWrap(True)
        self.instructions.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.code_field = QLineEdit()
        self.code_field.setReadOnly(True)
        self.code_field.setAlignment(Qt.AlignCenter)
        self.code_field.setFont(QFont("Consolas", 20, QFont.Bold))
        self.copy = QPushButton("Copiar código")
        self.copy.clicked.connect(self.copy_code)
        code_row = QHBoxLayout()
        code_row.addWidget(self.code_field, 1)
        code_row.addWidget(self.copy)

        self.steps = QStackedWidget()
        choice = QWidget()
        choice_layout = QVBoxLayout(choice)
        choice_hint = QLabel("Para autorizar a instalação, escolha em qual dispositivo você vai acessar o GLPI:")
        choice_hint.setWordWrap(True)
        choice_layout.addWidget(choice_hint)
        self.choice_here = QRadioButton("Opção 1: abrir a tela de aprovação do GLPI neste dispositivo")
        self.choice_other = QRadioButton("Opção 2: abrir a tela de aprovação do GLPI em outro dispositivo")
        group = QButtonGroup(self)
        for button in (self.choice_here, self.choice_other):
            group.addButton(button)
            choice_layout.addWidget(button)
        self.next = QPushButton("Próximo")
        self.next.setEnabled(False)
        self.next.clicked.connect(self.go_next)
        group.buttonToggled.connect(lambda *_: self.next.setEnabled(
            self.choice_here.isChecked() or self.choice_other.isChecked()))
        choice_layout.addWidget(self.next)
        self.steps.addWidget(choice)

        here = QWidget()
        here_layout = QVBoxLayout(here)
        self.here_hint = QLabel()
        self.here_hint.setTextFormat(Qt.PlainText)
        self.here_hint.setWordWrap(True)
        self.here_hint.setTextInteractionFlags(Qt.TextSelectableByMouse)
        here_layout.addWidget(self.here_hint)
        here_layout.addWidget(self.open_portal)
        here_layout.addWidget(self.back_button())
        self.steps.addWidget(here)

        other = QWidget()
        other_layout = QVBoxLayout(other)
        other_layout.addWidget(self.instructions)
        other_layout.addLayout(code_row)
        other_layout.addWidget(self.back_button())
        self.steps.addWidget(other)

        self.steps.hide()
        layout.addWidget(self.steps)
        self.log_panel = QWidget()
        log_layout = QVBoxLayout(self.log_panel)
        log_layout.setContentsMargins(0, 0, 0, 0)
        log_header = QHBoxLayout()
        log_header.addWidget(QLabel("Log de execução"))
        log_header.addStretch()
        copy_log = QPushButton("Copiar log")
        copy_log.clicked.connect(lambda: QApplication.clipboard().setText(self.log.toPlainText()))
        log_header.addWidget(copy_log)
        log_layout.addLayout(log_header)
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setFont(QFont("Consolas", 10))
        self.log.setMinimumHeight(150)
        # O fim do log também muda depois da mensagem, quando a barra aparece ou o botão Sair encurta a área.
        barra = self.log.verticalScrollBar()
        barra.rangeChanged.connect(lambda _minimo, maximo: barra.setValue(maximo))
        log_layout.addWidget(self.log)
        self.log_panel.hide()
        layout.addWidget(self.log_panel, 1)
        self.start = QPushButton("Instalar ou reconfigurar agente")
        layout.addWidget(self.start)
        self.exit_button = QPushButton("Sair")
        self.exit_button.clicked.connect(self.close)
        self.exit_button.hide()
        layout.addWidget(self.exit_button)
        self.thread = InstallThread()
        self.thread.message.connect(self.show_message)
        self.thread.code.connect(self.show_code)
        self.thread.authorized.connect(self.show_installation_log)
        self.thread.finished.connect(self.finish)
        self.start.clicked.connect(self.begin)

    def back_button(self):
        button = QPushButton("Voltar")
        button.clicked.connect(lambda: self.steps.setCurrentIndex(0))
        return button

    def go_next(self):
        self.steps.setCurrentIndex(1 if self.choice_here.isChecked() else 2)

    def show_code(self, code, portal, machine):
        self.portal_url = portal
        self.status.hide()
        self.here_hint.setText(
            f"No GLPI, acesse Configurar > Instalador do inventário e informe o código {code}, "
            "ou use o botão abaixo para abrir a tela de aprovação, com o código preenchido, no navegador padrão. "
            f"Entre com sua conta institucional, confira se o computador exibido é {machine} "
            "e, ao terminar, clique em Sair no GLPI."
        )
        self.instructions.setText(
            "Em outro dispositivo, entre no GLPI com sua conta institucional. "
            "Acesse Configurar > Instalador do inventário.\n\n"
            f"Informe o código abaixo e confira se o computador exibido é {machine}."
        )
        self.code_field.setText(code)
        self.copy.setText("Copiar código")
        self.steps.setCurrentIndex(0)
        self.steps.show()

    def open_in_browser(self):
        url = f"{self.portal_url}/aprove?codigo={quote(self.code_field.text())}"
        if not abrir_pela_sessao(url):
            QApplication.clipboard().setText(url)
            self.here_hint.setText("Não foi possível abrir o navegador. "
                                   "O endereço foi copiado: cole-o no navegador e, ao terminar, clique em Sair no GLPI.")

    def copy_code(self):
        QApplication.clipboard().setText(self.code_field.text())
        self.copy.setText("Copiado!")
        QTimer.singleShot(2000, lambda: self.copy.setText("Copiar código"))

    def show_installation_log(self):
        self.steps.hide()
        self.code_field.clear()
        self.status.setText("Autorização recebida. Acompanhe a execução no log.")
        self.status.show()
        self.log_panel.show()
        self.show_message("Autorização recebida do GLPI.")

    def show_message(self, message):
        if self.log_panel.isHidden():
            self.status.setText(message)
            self.status.show()
        else:
            self.log.appendPlainText(f"[{strftime('%H:%M:%S')}] {message}")

    def finish(self):
        self.steps.hide()
        if not self.log_panel.isHidden():
            self.status.setText("Execução encerrada. Confira o resultado no log.")
            self.start.hide()
            self.exit_button.show()
        else:
            self.start.show()

    def begin(self):
        self.log_panel.hide()
        self.log.clear()
        self.start.hide()
        self.status.setText("Solicitando autorização ao GLPI…")
        self.status.show()
        self.thread.start()

    def closeEvent(self, event):
        if self.thread.isRunning():
            self.thread.requestInterruption()
            self.show_message("Aguarde o encerramento da operação antes de fechar.")
            event.ignore()
        else:
            event.accept()


def require_administrator():
    """Encerra com aviso de botão único quando não está elevado; devolve True se pode continuar."""
    if ctypes.windll.shell32.IsUserAnAdmin():
        return True
    box = QMessageBox(QMessageBox.Critical, TITULO,
                      "Este instalador precisa ser executado como administrador.\n\n"
                      "Feche esta janela, clique com o botão direito no executável e escolha "
                      "\"Executar como administrador\".", QMessageBox.NoButton)
    box.addButton("Fechar", QMessageBox.AcceptRole)
    box.exec_()
    return False

def perform_silent_install(notify):
    if not ctypes.windll.shell32.IsUserAnAdmin():
        notify("Falha: execute o instalador com privilégios administrativos.")
        return 2
    if not pacote_em_pasta_administrativa():
        notify(f"Falha: {ORIENTACAO_PASTA}")
        return 6

    notify("Conferindo o pacote e solicitando autorização ao GLPI.")

    try:
        portal, msi, checksum = public_config()
        if not msi.is_file():
            notify("Falha: MSI ausente. Extraia todo o ZIP oficial.")
            return 3
        config = obtain_config(portal, notify, lambda: False, approval_code(notify), uuid=uuid_do_computador())
    except ValueError as exc:
        notify(f"Falha na preparação ou autorização: {exc}")
        return 3
    except (OSError, KeyError, ImportError, TypeError):
        notify("Falha na preparação ou autorização. Confira o pacote, a conexão e se a solicitação ainda está válida.")
        return 3

    notify("Autorização recebida. Iniciando a instalação ou reconfiguração do agente.")
    try:
        install_agent(msi, checksum, config, notify)
    except ValueError as exc:
        notify(f"Falha ao instalar ou configurar o agente: {exc}")
        return 4
    except Exception:
        notify("Falha ao instalar ou configurar o agente. Confira a última etapa registrada.")
        return 4
    notify("Instalação ou reconfiguração concluída. Confirme no GLPI se o inventário foi recebido.")
    return 0


def perform_apply_configuration(notify):
    """Modo de manutenção: ajusta a chave do agente, sem contatar o GLPI nem receber credenciais."""
    if not ctypes.windll.shell32.IsUserAnAdmin():
        notify("Falha: execute o instalador com privilégios administrativos.")
        return 2
    if not pacote_em_pasta_administrativa():
        notify(f"Falha: {ORIENTACAO_PASTA}")
        return 6
    try:
        aplicar_configuracao(notify)
    except FileNotFoundError:
        notify("Falha: GLPI Agent x64 não encontrado neste computador.")
        return 7
    except ConfiguracaoNaoConfirmada:
        notify("Falha: a configuração do agente não foi confirmada. As credenciais foram mantidas. "
               "Execute novamente; se repetir, solicite apoio à Infra.")
        return 8
    except ValueError as exc:
        notify(f"Falha: {exc}")
        return 4
    return 0


def run_silent(log_file=None, acao=perform_silent_install):
    try:
        if log_file is None:
            stream = NamedTemporaryFile(mode="w", encoding="utf-8", prefix="InstaladorGLPI-", suffix=".log", delete=False)
        else:
            stream = Path(log_file).open("x", encoding="utf-8")
    except OSError:
        return 5

    with stream:
        handler = logging.StreamHandler(stream)
        handler.setFormatter(logging.Formatter("[%(asctime)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
        logger = logging.Logger("instalador-silencioso")
        logger.addHandler(handler)
        notify = logger.info
        done = Event()

        def report_wait():
            while not done.wait(15):
                notify("Instalador em execução. Acompanhe a última etapa registrada.")

        notify("Iniciando o instalador em modo silencioso.")
        progress = Thread(target=report_wait, daemon=True)
        progress.start()
        try:
            result = acao(notify)
        except Exception:
            notify("Falha inesperada. Confira a última etapa registrada.")
            result = 4
        finally:
            done.set()
            progress.join()
        notify(f"Instalador encerrado (código {result}).")
        return result


def main():
    limpar_ambiente()
    if {"--silent", "--aplicar-configuracao"} & set(sys.argv[1:]):
        parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
        modo = parser.add_mutually_exclusive_group()
        modo.add_argument("--silent", action="store_true")
        modo.add_argument("--aplicar-configuracao", action="store_true")
        parser.add_argument("--log-file")
        try:
            args = parser.parse_args()
        except SystemExit:
            return 1
        return run_silent(args.log_file, perform_apply_configuration if args.aplicar_configuracao else perform_silent_install)

    app = QApplication(sys.argv[:1])
    # Mesmo ícone que o Explorer mostra para o .exe, na janela e nas caixas de mensagem.
    app.setWindowIcon(QFileIconProvider().icon(QFileInfo(sys.executable)))
    if not require_administrator():
        return 1
    if not pacote_em_pasta_administrativa():
        QMessageBox.critical(None, TITULO, ORIENTACAO_PASTA)
        return 6
    window = MainWindow()
    window.show()
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())

