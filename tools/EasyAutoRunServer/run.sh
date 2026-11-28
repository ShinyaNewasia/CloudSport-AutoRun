#!/usr/bin/env bash
set -euo pipefail

CS_SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
CS_ROOT="$(cd -- "$CS_SCRIPT_DIR/../.." && pwd)"
CS_ENV_ROOT="$(cd -- "$CS_ROOT/.." && pwd)"
CS_PYTHON="${CLOUDSPORT_PYTHON:-$CS_ENV_ROOT/.venv/bin/python}"
if [[ ! -x "$CS_PYTHON" ]]; then
    echo "Prepare the environment first: python3 \"$CS_ROOT/tools/bootstrap.py\"" >&2
    exit 1
fi
cd -- "$CS_SCRIPT_DIR"
mkdir -p log
pid_file="log/pid.txt"
echo "start" > "$pid_file"
shopt -s nullglob
for task_file in configs/*.ini; do
    task_name="$(basename -- "$task_file" .ini)"
    log_file="log/record_${task_name}.log"
    nohup "$CS_PYTHON" "$CS_ROOT/main.py" -f="$CS_SCRIPT_DIR/$task_file" \
        -a -t="$CS_ROOT/tasks_else" > "$log_file" 2>&1 &
    echo $! >> "$pid_file"
done
