#!/usr/bin/env sh
set -eu
REPO_ROOT="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$REPO_ROOT/scripts/install.py" "$@"
