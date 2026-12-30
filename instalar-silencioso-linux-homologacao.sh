#!/usr/bin/env bash
# Instala ou reconfigura o GLPI Agent com a pré-release de homologação informada. Uso, como root:
#   bash instalar-silencioso-linux-homologacao.sh [v1.0.0-hom] [--permitir-repositorios]
set -euo pipefail
repositorio=andrefelipeufcg/instalador-inventario-glpi

principal() {
    if [[ $EUID -ne 0 ]]; then
        echo 'Execute como root, por exemplo com sudo.' >&2
        exit 2
    fi
    if [[ $# -gt 0 && $1 != -* ]]; then
        tag=$1
        shift
    else
        read -r -p 'Informe a tag exata de homologação (ex.: v1.0.0-hom): ' tag || tag=''
    fi
    if [[ ! $tag =~ ^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)-hom$ ]]; then
        echo 'Tag inválida. Use o formato vX.Y.Z-hom.' >&2
        exit 1
    fi
    for python in /usr/bin/python3 /usr/libexec/platform-python; do
        [[ -x $python ]] && break
        python=''
    done
    if [[ -z $python ]]; then
        echo 'Python 3 não encontrado. Instale o pacote python3 e execute novamente.' >&2
        exit 3
    fi

    umask 022
    mkdir -p /opt/InstaladorGLPI
    pasta=$(mktemp -d /opt/InstaladorGLPI/XXXXXXXXXX)
    # Baixa o pacote e só mantém o arquivo se o SHA-256 informado pelo GitHub conferir.
    if ! "$python" -I - "$repositorio" "$tag" "$pasta/pacote.tar.gz" <<'PYTHON'
import hashlib
import json
import re
import sys
from urllib.request import Request, urlopen

sys.stdout = sys.stderr = open(2, "w", buffering=1, encoding="utf-8", closefd=False)
repositorio, tag, destino = sys.argv[1:]
endereco = "https://api.github.com/repos/" + repositorio + "/releases/tags/" + tag
try:
    print("Consultando a pré-release " + tag + " no GitHub...")
    with urlopen(Request(endereco, headers={"Accept": "application/vnd.github+json"}), timeout=30) as resposta:
        release = json.loads(resposta.read().decode("utf-8"))
    if release["draft"] or not release["prerelease"] or release["tag_name"] != tag:
        sys.exit("A release não é a pré-release publicada para a tag de homologação informada. Nenhum pacote foi baixado.")
    nome = "InstaladorGLPI-Linux-" + release["tag_name"] + ".tar.gz"
    pacote = next((a for a in release["assets"] if a["name"] == nome and a["state"] == "uploaded"), None)
    if not pacote:
        sys.exit("A release " + release["tag_name"] + " não contém " + nome + ".")
    if not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", pacote.get("digest") or ""):
        sys.exit("O GitHub não informou o SHA-256 do pacote. A instalação não será iniciada.")
    print("Baixando " + nome + " da release " + release["tag_name"] + "...")
    with urlopen(pacote["browser_download_url"], timeout=60) as resposta:
        dados = resposta.read()
    print("Verificando o SHA-256 do pacote...")
    if hashlib.sha256(dados).hexdigest() != pacote["digest"][7:].lower():
        sys.exit("O SHA-256 não confere. A instalação não será iniciada.")
    with open(destino, "xb") as arquivo:
        arquivo.write(dados)
except (OSError, ValueError, KeyError, TypeError) as erro:
    sys.exit("Falha ao consultar ou baixar o pacote: " + str(erro))
PYTHON
    then
        rm -rf -- "$pasta"
        exit 3
    fi

    echo 'Extraindo o pacote...'
    mkdir "$pasta/pacote"
    tar --extract --gzip --file "$pasta/pacote.tar.gz" --directory "$pasta/pacote" --strip-components=1 \
        --no-same-owner --no-same-permissions
    echo "Iniciando instalação silenciosa em ${HOSTNAME%%.*}..."
    echo "Log: $pasta/instalacao.log"
    codigo=0
    sh "$pasta/pacote/instalador-glpi.sh" --silent --log-file "$pasta/instalacao.log" "$@" || codigo=$?
    # O pacote não é mais necessário; o log permanece na mesma pasta.
    rm -rf -- "$pasta/pacote" "$pasta/pacote.tar.gz"
    echo "Instalador encerrado. Código de saída: $codigo"
    case $codigo in
        0) echo 'Agente instalado ou reconfigurado. Confira no GLPI se o inventário chegou.' ;;
        5) echo 'O instalador não conseguiu criar o arquivo de log.' >&2 ;;
        *) echo 'Confira a última etapa exibida antes de tentar novamente.' >&2 ;;
    esac
    exit "$codigo"
}

principal "$@"
