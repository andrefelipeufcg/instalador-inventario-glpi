import ctypes
import sys
from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget

from config_manager import public_config
from glpi_installer import install_agent
from pairing import obtain_config


class InstallThread(QThread):
    message = pyqtSignal(str)
    def run(self):
        try:
            portal, msi, checksum = public_config()
            if not msi.is_file():
                raise ValueError("MSI ausente. Extraia todo o ZIP oficial.")
            config = obtain_config(portal, self.message.emit, self.isInterruptionRequested)
            if not self.isInterruptionRequested():
                install_agent(msi, checksum, config, self.message.emit)
        except ValueError as exc:
            self.message.emit(str(exc))
        except (OSError, RuntimeError, KeyError) as exc:
            self.message.emit(f"Falha em {type(exc).__name__} (código {getattr(exc, 'winerror', None)}). Verifique o pacote, o portal e o serviço Windows.")
        except Exception as exc:
            self.message.emit(f"Falha na instalação ({type(exc).__name__}).")


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Instalador de inventário · UFCG")
        self.resize(600, 190)
        layout = QVBoxLayout(self)
        self.status = QLabel("Inicie a instalação para obter o código de autorização.")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.status)
        self.start = QPushButton("Instalar ou reconfigurar agente")
        layout.addWidget(self.start)
        self.thread = InstallThread()
        self.thread.message.connect(self.status.setText)
        self.thread.finished.connect(lambda: self.start.setEnabled(True))
        self.start.clicked.connect(self.begin)

    def begin(self):
        if not ctypes.windll.shell32.IsUserAnAdmin():
            self.status.setText("Execute o instalador como administrador.")
            return
        self.start.setEnabled(False)
        self.status.setText("Solicitando autorização ao portal…")
        self.thread.start()

    def closeEvent(self, event):
        if self.thread.isRunning():
            self.thread.requestInterruption()
            self.status.setText("Aguarde o encerramento da operação antes de fechar.")
            event.ignore()
        else:
            event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec_())

