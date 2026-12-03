"""Abre a janela do instalador SEM administrador e SEM instalar o agente, só para testar o pareamento local.

Uso (na raiz do repositório, com o portal de portal/dev_local.py rodando):
    python portal/dev_gui.py
"""
import ctypes
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("SSL_CERT_FILE", str(ROOT / "private-dev" / "localhost.crt"))
sys.path.insert(0, str(ROOT))

import main  # noqa: E402

ctypes.windll.shell32.IsUserAnAdmin = lambda: True


def fake_install(msi, checksum, config, notify):
    shown = {k: ("***" if "secret" in k else v) for k, v in config.items()}
    notify(f"Pareamento concluído (nenhum agente foi instalado). Configuração recebida: {shown}")


main.install_agent = fake_install

if __name__ == "__main__":
    app = main.QApplication(sys.argv)
    window = main.MainWindow()
    window.show()
    sys.exit(app.exec_())
