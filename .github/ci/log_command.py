#!/usr/bin/env python3
"""Mirror command output and forward cancellation to its isolated process group."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading


def run(log_path, command):
    process = None
    cancelled = None
    watchdog = None

    def send_group(signum):
        if process is not None:
            try:
                os.killpg(process.pid, signum)
            except ProcessLookupError:
                pass  # The run-owned group already exited.

    def cancel(signum, _frame):
        nonlocal cancelled, watchdog
        if cancelled is None:
            cancelled = signum
            send_group(signal.SIGTERM)
            # A child ignoring TERM must not retain the operation lock forever.
            watchdog = threading.Timer(5, send_group, args=(signal.SIGKILL,))
            watchdog.daemon = True
            watchdog.start()

    previous = {sig: signal.signal(sig, cancel) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        with Path(log_path).open("wb") as log:
            if cancelled is not None:
                return 128 + cancelled
            process = subprocess.Popen(command, start_new_session=True, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT)
            if cancelled is not None:
                send_group(signal.SIGTERM)
            while True:
                chunk = os.read(process.stdout.fileno(), 65536)
                if not chunk:
                    break
                log.write(chunk)
                log.flush()
                sys.stdout.buffer.write(chunk)
                sys.stdout.buffer.flush()
            result = process.wait()
            # A descendant may have closed stdout but still own a lock. On cancel,
            # finish the watchdog/group teardown before allowing ci-clean to start.
            if cancelled is not None:
                if watchdog:
                    watchdog.join()
                return 128 + cancelled
            return result if result >= 0 else 128 - result
    finally:
        if process is not None and process.poll() is None:
            send_group(signal.SIGTERM)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                send_group(signal.SIGKILL)
                process.wait()
        if watchdog:
            watchdog.cancel()
        for sig, handler in previous.items():
            signal.signal(sig, handler)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit("usage: log_command.py LOG COMMAND [ARGS...]")
    try:
        sys.exit(run(sys.argv[1], sys.argv[2:]))
    except (OSError, ValueError) as exc:
        sys.exit(f"logged command failed: {exc}")
