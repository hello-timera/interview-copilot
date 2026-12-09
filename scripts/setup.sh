#!/usr/bin/env bash
# Install this checkout into its own virtual environment. No interview/auth files
# are read or changed, and Python itself is never downloaded by this script.
set -euo pipefail

usage() {
  printf '%s\n' 'Usage: bash scripts/setup.sh [--dev]' \
    'Requires an installed Python 3.11 or newer. Set PYTHON to an executable path to choose it.'
}

package='.'
case "${1:-}" in
  '') ;;
  --dev) package='.[dev]' ;;
  -h|--help) usage; exit 0 ;;
  *) usage >&2; exit 2 ;;
esac
if (( $# > 1 )); then
  usage >&2
  exit 2
fi

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
venv_dir="$project_root/.venv"

supported_python() {
  command -v "$1" >/dev/null 2>&1 &&
    "$1" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1
}

python_command=''
if [[ -n "${PYTHON:-}" ]]; then
  if ! supported_python "$PYTHON"; then
    printf '%s\n' 'PYTHON must name one installed Python 3.11+ executable (arguments are not supported).' >&2
    exit 1
  fi
  python_command="$PYTHON"
else
  for candidate in python3.12 python3.11 python3 python; do
    if supported_python "$candidate"; then
      python_command="$candidate"
      break
    fi
  done
fi
if [[ -z "$python_command" ]]; then
  printf '%s\n' 'Python 3.11+ was not found. Install Python 3.12, then run this script again.' >&2
  exit 1
fi

if [[ -L "$venv_dir" ]]; then
  printf '%s\n' 'Refusing to install through a .venv symlink. Use a regular project-local virtual environment.' >&2
  exit 1
fi
if [[ -e "$venv_dir" && ! -x "$venv_dir/bin/python" ]]; then
  printf '%s\n' 'An incomplete or incompatible .venv exists. Move it aside before retrying.' >&2
  exit 1
fi
if [[ ! -e "$venv_dir" ]]; then
  "$python_command" -m venv "$venv_dir"
fi
if ! "$venv_dir/bin/python" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
  printf '%s\n' 'The existing .venv uses Python older than 3.11. Move it aside and run setup again.' >&2
  exit 1
fi

cd -- "$project_root"
"$venv_dir/bin/python" -m pip install "$package"
"$venv_dir/bin/python" -m pip check
"$venv_dir/bin/interview-copilot" --version
printf '\n%s\n' 'Installation complete. Explore the sample interview (no account needed):'
printf '  "%s" --demo\n' "$venv_dir/bin/interview-copilot"
printf '%s\n' 'To work with ChatGPT:'
printf '  "%s" --provider chatgpt\n' "$venv_dir/bin/interview-copilot"
