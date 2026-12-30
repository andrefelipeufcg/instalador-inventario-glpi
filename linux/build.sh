#!/usr/bin/env bash
# Gera dist/InstaladorGLPI-Linux-<versão>.tar.gz a partir de PROVISIONING_URL e INSTALADOR_VERSAO.
set -euo pipefail
export LC_ALL=C
cd "$(dirname "$0")/.."

portal=${PROVISIONING_URL:-}
versao=${INSTALADOR_VERSAO:-local}
if [[ ! $portal =~ ^https://[A-Za-z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._~-]+)*/?$ ]]; then
    echo 'Informe em PROVISIONING_URL a URL HTTPS pública do GLPI (origem, ou origem mais o caminho do plugin), sem usuário ou parâmetros.' >&2
    exit 1
fi
if [[ ! $versao =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]]; then
    echo 'Informe em INSTALADOR_VERSAO uma versão só com letras, números, ponto, hífen e sublinhado.' >&2
    exit 1
fi

agente=1.21
oficial=glpi-agent-$agente-linux-installer.pl
sha256=bde7235d77ca54766903ba4eda4a637e17e05e5ed489019c69e9b33bbef69395
mkdir -p files
if [[ ! -f files/$oficial ]]; then
    curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --output "files/$oficial.download" \
        "https://github.com/glpi-project/glpi-agent/releases/download/$agente/$oficial"
    mv "files/$oficial.download" "files/$oficial"
fi
if ! echo "$sha256  files/$oficial" | sha256sum --check --status; then
    echo 'Instalador oficial diferente da versão homologada para este build.' >&2
    exit 1
fi

pacote=InstaladorGLPI-Linux-$versao
rm -rf build/linux
mkdir -p "build/linux/$pacote" dist
install -m 644 linux/instalador.py pairing.py "files/$oficial" "build/linux/$pacote/"
install -m 755 linux/instalador-glpi.sh "build/linux/$pacote/"
printf "SETTINGS = ('%s', '%s', '%s')\n" "${portal%/}" "$oficial" "$sha256" > "build/linux/$pacote/release_settings.py"
chmod 755 "build/linux/$pacote"
chmod 644 "build/linux/$pacote/release_settings.py"
tar --create --gzip --file "dist/$pacote.tar.gz" --directory build/linux --sort=name --owner=0 --group=0 --numeric-owner "$pacote"
echo "dist/$pacote.tar.gz"
