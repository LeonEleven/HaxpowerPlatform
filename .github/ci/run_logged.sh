#!/usr/bin/env bash
# Strict launcher; the stdlib logger owns cancellation, output and exit status.
set -euo pipefail
exec python3 "$(dirname "$0")/log_command.py" "$@"
