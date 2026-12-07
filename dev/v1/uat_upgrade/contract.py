"""Git and runtime identities admitted by the first UAT conversion protocol."""

import hashlib
import json
from pathlib import PurePosixPath
import re
import tomllib

import workspace as ws


LEGACY = "c0e9fe5d67542d2d00d16fc99001f0418e800b1e"
APP = "apps/haxpower_v1"
TOOLS = "dev/v1/container"
LOCK = "dev/v1/versions.lock.json"
MEASURED = ("dev/v1/demo.py", "dev/v1/v1.py", "dev/v1/compose.yaml")
PROTOCOL = "dev/v1/uat-protocol.json"
SCHEMAS = {"host": 1, "site": 1, "registry": 1, "manifest": 1, "facts": 1}
V1 = {"protocol": 1, "migration": "compatible-app", "schemas": SCHEMAS}
RUNTIME_FILES = (LOCK, "dev/v1/compose.yaml", f"{TOOLS}/identity.py")


def blob(root, sha, path):
    ws.require(ws.hex_string(sha, 40), "expected a full Git SHA")
    result = ws.git(root, "cat-file", "blob", f"{sha}:{path}")
    # ws.git is text-oriented. Binary App assets are read by file digest below.
    return result.stdout.encode()


def entries(root, sha, *paths):
    ws.require(ws.hex_string(sha, 40), "expected a full Git SHA")
    result = {}
    for entry in ws.output(root, "ls-tree", "-rz", "--full-tree", sha, "--", *paths).split("\0"):
        if not entry:
            continue
        data, path = entry.split("\t", 1)
        mode, kind, oid = data.split()
        ws.require(kind == "blob" and mode in {"100644", "100755"}, "unsupported versioned file type")
        ws.require(str(PurePosixPath(path)) == path and ".." not in PurePosixPath(path).parts,
                   "unsafe versioned path")
        result[path] = oid
    return result


def package(root, sha):
    project = tomllib.loads(blob(root, sha, f"{APP}/pyproject.toml").decode())
    return project


def fingerprints(root, sha):
    import subprocess

    def contents(oid):
        return subprocess.check_output(["git", "--no-replace-objects", "cat-file", "blob", oid], cwd=root)

    app, host = hashlib.sha256(), hashlib.sha256()
    files = entries(root, sha, APP, TOOLS, LOCK, *MEASURED)
    for directory in (APP, TOOLS):
        prefix = directory + "/"
        for name in sorted((path for path in files if path.startswith(prefix)), key=PurePosixPath):
            key = name[len(prefix):].encode() + b"\0"
            digest = hashlib.sha256(contents(files[name])).digest()
            host.update(key + digest)
            if directory == APP:
                app.update(key + digest)
    host.update(hashlib.sha256(contents(files[LOCK])).digest())
    locked = json.loads(contents(files[LOCK]), object_pairs_hook=ws.unique_object)
    app.update(json.dumps(locked, sort_keys=True).encode())
    for name in MEASURED:
        host.update(hashlib.sha256(contents(files[name])).digest())
    return host.hexdigest(), app.hexdigest()


def version(root, sha):
    ws.require(ws.hex_string(sha, 40) and ws.output(root, "rev-parse", f"{sha}^{{commit}}") == sha,
               "version must be an exact locally verified commit")
    protocol = None if sha == LEGACY else json.loads(blob(root, sha, PROTOCOL), object_pairs_hook=ws.unique_object)
    ws.require(protocol is None or protocol == V1, "unsupported UAT conversion protocol")
    host, site = fingerprints(root, sha)
    source = blob(root, sha, f"{APP}/haxpower_v1/__init__.py").decode()
    match = re.search(r'^__version__ = "([0-9]+\.[0-9]+\.[0-9]+)"$', source, re.M)
    ws.require(match is not None and package(root, sha)["project"]["version"] == match[1],
               "App package metadata and source versions differ")
    return {
        "sha": sha, "tree": ws.output(root, "rev-parse", f"{sha}^{{tree}}"),
        "host": host, "site": site, "app": match[1],
        "runtime": entries(root, sha, *RUNTIME_FILES),
        "upstream_lock": entries(root, sha, LOCK)[LOCK],
        "protocol": protocol,
        "schemas": SCHEMAS if protocol else dict.fromkeys(("host", "site", "registry", "manifest"), 1),
    }


def compatible(root, source, target):
    ws.require(source["sha"] != target["sha"] and ws.git(
        root, "merge-base", "--is-ancestor", source["sha"], target["sha"], allowed=(0, 1),
    ).returncode == 0, "conversion requires a verified forward descendant")
    ws.require(target["protocol"] == V1 and source["runtime"] == target["runtime"],
               "unsupported conversion, topology, or upstream/toolchain change")
    old, new = (package(root, v["sha"]) for v in (source, target))
    for contract in (old, new):
        contract["project"].pop("version", None)
    ws.require(old == new, "App installation contract changed")
    # This protocol admits Python, DocType and patch migrations. New build
    # inputs require a registered build and rollback procedure.
    for name in entries(root, source["sha"], APP) | entries(root, target["sha"], APP):
        path = PurePosixPath(name)
        if any(part in {"public", "www", "templates", "node_modules"} for part in path.parts):
            raise ValueError("App asset inputs require a supported build and recovery contract")
