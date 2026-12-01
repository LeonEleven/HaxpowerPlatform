#!/usr/bin/env bash
# Run a command with strict pipeline failure propagation and no credential tracing.
set -euo pipefail
log_path=$1
shift
"$@" 2>&1 | tee "$log_path"
