#!/usr/bin/env bash
# Keep the original full-engineering assertions and orchestration intact.
set -euo pipefail
case "$1" in
  preflight)
    git rev-parse HEAD
    docker compose version
    if [[ "$DIFF_BASE" == 0000000000000000000000000000000000000000 ]]; then
      DIFF_BASE=$(git hash-object -t tree /dev/null)
    fi
    git diff --check "$DIFF_BASE" HEAD
    python3 -m compileall -q apps/haxpower_v1 dev/v1
    python3 -m unittest discover -s dev/v1 -v
    python3 -O -m unittest discover -s dev/v1 -v
    python3 dev/v1/v1.py preflight
    ;;
  suite)
    case "$V1_SUITE" in integration-regression|opening-scale) ;; *) exit 1 ;; esac
    python3 dev/v1/v1.py up
    python3 dev/v1/v1.py prepare
    python3 dev/v1/v1.py "$V1_SUITE"
    if [[ "$V1_SUITE" == integration-regression ]]; then
      python3 dev/v1/v1.py start
      python3 dev/v1/v1.py smoke
    fi
    ;;
  cleanup)
    python3 dev/v1/v1.py ci-clean
    ;;
  *) exit 1 ;;
esac
