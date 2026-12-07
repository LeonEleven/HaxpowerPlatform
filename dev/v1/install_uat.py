#!/usr/bin/env python3
"""Install an explicitly approved UAT controller from its verified main commit."""

import argparse
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

import workspace as ws


CI = Path(__file__).resolve().parents[2] / ".github/ci"
sys.path.insert(0, str(CI))

from uat_upgrade.admission import admit
from uat_upgrade.contract import entries, version, PROTOCOL
from uat_upgrade.state import fsync_directory


HOST_FILES = {
    "dev/v1/uat.py": "__main__.py",
    "dev/v1/workspace.py": "workspace.py",
    "dev/v1/v1.py": "v1.py",
    "dev/v1/demo.py": "demo.py",
    "dev/v1/container/identity.py": "container/identity.py",
    ".github/ci/classify_changes.py": "classify_changes.py",
}


def package(root, sha):
    sources = dict(HOST_FILES)
    for path in entries(root, sha, "dev/v1/uat_upgrade"):
        ws.require(path.endswith(".py"), "unexpected UAT controller source")
        sources[path] = path.removeprefix("dev/v1/")
    payload = BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr("container/__init__.py", b"")
        for path, target in sorted(sources.items()):
            content = subprocess.check_output(["git", "--no-replace-objects", "cat-file", "blob", f"{sha}:{path}"],
                                              cwd=root)
            actual = subprocess.check_output(["git", "hash-object", "--stdin"], input=content, cwd=root).decode().strip()
            ws.require(actual == ws.output(root, "rev-parse", f"{sha}:{path}"), "UAT installation blob mismatch")
            archive.writestr(target, content)
        archive.writestr("controller-commit", sha)
    return payload.getvalue()


def install(root, directory, sha):
    ws.private(ws.canonical(directory).lstat(), 0o700, directory=True)
    destination = directory / f"uat-{sha}.pyz"
    ws.require(not ws.present(destination), "installed UAT controller already exists")
    data = package(root, sha)
    fd, filename = tempfile.mkstemp(prefix=".uat-install-", suffix=".pyz", dir=directory)
    temp = Path(filename)
    try:
        with os.fdopen(fd, "wb") as archive:
            os.fchmod(archive.fileno(), 0o700)
            archive.write(data)
            archive.flush()
            os.fsync(archive.fileno())
        subprocess.run([sys.executable, "-I", str(temp), "--version"], check=True)
        # rename without replacement using a temporary directory entry. Release
        # the extra link before the installed entry can be used.
        os.link(temp, destination, follow_symlinks=False)
        temp.unlink()
        fsync_directory(directory)
        return destination
    finally:
        temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--confirm", required=True)
    args = parser.parse_args()
    ws.require(ws.hex_string(args.commit, 40) and args.confirm == args.commit, "confirm the exact approved controller SHA")
    ws.identify(ws.DEMO)
    candidate = version(ws.DEMO, args.commit)
    ws.require(candidate["protocol"] is not None, "commit does not provide a UAT controller")
    admit(ws.DEMO, candidate)
    print(install(ws.DEMO, ws.STATE, args.commit))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as error:
        sys.exit(f"UAT installation blocked: {error}")
