#!/usr/bin/env bash
set -euo pipefail

uninstall=false
for arg in "$@"; do
  case "$arg" in
    --uninstall) uninstall=true ;;
  esac
done

package_dir=$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]:-$0}")" && pwd)
manifest_path="$package_dir/install-manifest.json"

find_python() {
  if command -v python3 >/dev/null 2>&1; then
    command -v python3
    return 0
  fi
  if command -v python >/dev/null 2>&1; then
    command -v python
    return 0
  fi
  echo "Python 3.10+ is required. Install Python or add it to PATH." >&2
  exit 2
}

write_manifest() {
  local venv_dir=$1
  cat > "$manifest_path" <<EOF
{
  "app": "gdb-reader",
  "installed_at": "$(date -u +"%Y-%m-%dT%H:%M:%SZ")",
  "package_dir": "$package_dir",
  "items": [
    {
      "type": "directory",
      "target": "$venv_dir",
      "created_at": "$(date -u +"%Y-%m-%dT%H:%M:%SZ")",
      "created_by_installer": true,
      "external": false,
      "uninstall_action": "removed with package directory"
    }
  ]
}
EOF
}

run_uninstall() {
  if [ ! -f "$manifest_path" ]; then
    echo "No install-manifest.json found; package directory will be removed by the updater."
    return 0
  fi
  if grep -q '"external": true' "$manifest_path"; then
    echo "External items are recorded in $manifest_path."
    printf 'Type yes to let this script remove external items: '
    read -r answer
    if [ "$answer" != "yes" ]; then
      echo "External item cleanup skipped."
      return 0
    fi
    echo "No project-specific external cleanup handlers are currently registered."
  else
    echo "No external files, services, scheduled tasks, or registry items were registered."
  fi
}

if [ "$uninstall" = true ]; then
  run_uninstall
  exit 0
fi

python_bin=$(find_python)
venv_dir="$package_dir/venv"
if [ ! -d "$venv_dir" ]; then
  "$python_bin" -m venv "$venv_dir"
fi

write_manifest "$venv_dir"
chmod +x "$package_dir/start.sh" 2>/dev/null || true

echo "Installed gdb-reader package at: $package_dir"
echo "Start with: $package_dir/start.sh"
