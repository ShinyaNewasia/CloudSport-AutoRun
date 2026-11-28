#!/usr/bin/env bash
set -eu
CS_CAPTURE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
CS_ROOT="$(cd -- "$CS_CAPTURE_DIR/.." && pwd)"
CS_ENV_ROOT="$(cd -- "$CS_ROOT/.." && pwd)"
cd -- "$CS_ROOT"
if [[ -x "$CS_ENV_ROOT/.venv-wsl/bin/python" ]]; then
    exec "$CS_ENV_ROOT/.venv-wsl/bin/python" "$CS_ROOT/tools/grab_device.py" "$@"
fi
exec python3 "$CS_ROOT/tools/grab_device.py" "$@"
