#!/bin/sh
# Usa o Python do sistema. O RHEL 8 mínimo só tem o platform-python.
pasta=$(dirname -- "$(readlink -f -- "$0")")
for python in /usr/bin/python3 /usr/libexec/platform-python; do
    if [ -x "$python" ]; then
        exec "$python" -B -E -s "$pasta/instalador_linux.py" "$@"
    fi
done
echo 'Falha: Python 3 não encontrado. Instale o pacote python3 e execute novamente.' >&2
exit 3
