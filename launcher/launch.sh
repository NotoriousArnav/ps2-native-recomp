#!/usr/bin/env bash
# Start the launcher with the system Python 3. Close the terminal (or press Ctrl+C) to stop it.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$here/app.py" "$@"
