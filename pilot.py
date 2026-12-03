"""Executar no terminal administrativo do PC de homologação com um par de teste."""
import ctypes
from getpass import getpass
from config_manager import public_config
from glpi_installer import install_agent


def main():
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise SystemExit("Abra o PowerShell como administrador.")
    _, msi, checksum = public_config()
    config = {"server": input("URL HTTPS do inventário de homologação: ").strip(),
              "tag": input("Etiqueta de homologação: ").strip(),
              "client_id": input("Client ID de homologação: ").strip(),
              "client_secret": getpass("Client Secret de homologação: ")}
    install_agent(msi, checksum, config, print)


if __name__ == "__main__":
    main()

