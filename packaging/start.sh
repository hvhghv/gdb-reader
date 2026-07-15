#!/usr/bin/env bash
set -euo pipefail

root=$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]:-$0}")" && pwd)
python_bin="$root/venv/bin/python"
if [ ! -x "$python_bin" ]; then
  python_bin=$(command -v python3 || command -v python)
fi

host="127.0.0.1"
port="8765"
open_browser="false"

while [ $# -gt 0 ]; do
  case "$1" in
    --host) host=${2:?}; shift 2 ;;
    --port) port=${2:?}; shift 2 ;;
    --open) open_browser="true"; shift ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

cd "$root"
args=(-m gdb_reader.server --host "$host" --port "$port")
if [ "$open_browser" = "true" ]; then
  args+=(--open)
fi
exec "$python_bin" "${args[@]}"
