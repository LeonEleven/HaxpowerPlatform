"""Host lifecycle for the fixed local DEMO Compose project."""

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import tarfile
from uuid import uuid4

from container.identity import require


RUNTIME = ("web", "socketio", "worker", "scheduler")
BASE = ("mariadb", "redis-cache", "redis-queue", "bench")
ACCOUNTS = (
    "maintainer", "all", "selected", "none", "catalog", "operator", "selected-operator", "approver",
    "corrector", "migration-operator", "migration-reviewer", "preparer", "counter", "reviewer", "signer",
    "executor", "reconciler",
)


def protected(path, *, directory=False):
    info = path.lstat()
    require(path.resolve() == path and info.st_uid == os.getuid()
            and (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
            and info.st_mode & 0o077 == 0, f"unsafe DEMO path: {path.name}")


def read(path):
    protected(path)
    return json.loads(path.read_text())


def write(path, value):
    temporary = path.with_name(f".{path.name}.{uuid4().hex}")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(value, handle, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        temporary.unlink(missing_ok=True)


def checksum(path):
    protected(path)
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def archive_members(path):
    files = {}
    with tarfile.open(path, "r:") as archive:
        for entry in archive:
            require(entry.isfile() or entry.isdir(), "non-regular DEMO backup member")
            if entry.isfile():
                require(entry.name not in files, "duplicate DEMO backup member")
                with archive.extractfile(entry) as stream:
                    files[entry.name] = {"bytes": entry.size, "sha256": hashlib.file_digest(stream, "sha256").hexdigest()}
    return files


class Lifecycle:
    def __init__(self, project):
        self.project = project
        self.root = project.state
        self.journal = self.root / "demo.json"
        self.backups = self.root / "backups"

    def site(self, action, *, payload=None, incoming=None, output=None, capture=False):
        command = (*self.project.compose, "exec", "-T", "bench", "python", "/opt/hp-v1/bench.py", f"demo-{action}")
        return subprocess.run(command, env=self.project.environment,
                              input=json.dumps(payload).encode() if payload is not None else None,
                              stdin=incoming, stdout=subprocess.PIPE if capture else output,
                              check=True).stdout

    def resources(self):
        persistent = set()
        return self.project.resources(persistent), persistent

    def display(self, *, preflight):
        containers, persisted = self.resources()
        state_present = self.root.exists()
        if state_present:
            protected(self.root, directory=True)
        resource_names = {
            container["Config"]["Labels"]["com.docker.compose.service"]: {
                "status": container["State"]["Status"],
                "health": container["State"].get("Health", {}).get("Status"),
            }
            for container in containers.values()
        }
        data = "BLOCKED" if containers or persisted or state_present else "UNINITIALIZED"
        if self.journal.exists():
            state = read(self.journal)
            data = state["phase"]
            if data == "READY" and state["source"] != self.version():
                data = "VERSION_MISMATCH"
            elif data == "READY":
                try:
                    self.check_backup(state, state["baseline"], kind="BASELINE")
                    if resource_names.get("bench", {}).get("status") == "running":
                        self.site("check", payload={"generation": state["generation"]})
                        data = "READY"
                    else:
                        data = "READY_UNVERIFIED"
                except (OSError, ValueError, subprocess.CalledProcessError):
                    data = "BLOCKED"
        if preflight:
            self.project.check_ports(containers)
        print(json.dumps({
            "project": self.project.project, "site": self.project.site, "database": self.project.database,
            "loopback": [int(self.project.web), int(self.project.socket)],
            "data": data, "services": resource_names, "resources": sorted(persisted),
            "state_directory_present": state_present,
        }, sort_keys=True))

    @contextmanager
    def operation(self, *, init=False):
        if init:
            self.root.mkdir(mode=0o700, exist_ok=False, parents=True)
        protected(self.root, directory=True)
        path = self.root / "operation.lock"
        fd = os.open(path, os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
        with os.fdopen(fd, "w") as handle:
            protected(path)
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield

    def version(self):
        from v1 import APP, LOCK, TOOLS

        digest = hashlib.sha256()
        for root in (APP, TOOLS):
            files = sorted(path for path in root.rglob("*") if path.is_file()
                           and "__pycache__" not in path.parts and path.suffix != ".pyc")
            for path in files:
                digest.update(str(path.relative_to(root)).encode() + b"\0" + bytes.fromhex(
                    hashlib.sha256(path.read_bytes()).hexdigest()))
        for path in (LOCK, Path(__file__), Path(__file__).with_name("v1.py"), Path(__file__).with_name("compose.yaml")):
            digest.update(hashlib.sha256(path.read_bytes()).digest())
        return digest.hexdigest()

    def owner(self):
        return {"project": self.project.project, "site": self.project.site, "database": self.project.database,
                "checkout": self.project.owner}

    def verify_state(self, state):
        require(state["owner"] == self.owner(), "DEMO state belongs to another checkout")
        require(state["source"] == self.version(), "DEMO VERSION_MISMATCH")
        require(re.fullmatch("[a-f0-9]{32}", state["generation"]), "invalid DEMO generation")

    def check_backup(self, state, identity, *, kind):
        require(isinstance(identity, str) and re.fullmatch("[a-f0-9]{32}", identity), "invalid DEMO backup ID")
        protected(self.backups, directory=True)
        folder = self.backups / identity
        protected(folder, directory=True)
        path = folder / "site.tar"
        metadata = read(folder / "manifest.json")
        require(metadata["id"] == identity and metadata["kind"] == kind and metadata["owner"] == self.owner()
                and metadata["generation"] == state["generation"] and metadata["source"] == state["source"]
                and (kind != "BASELINE" or metadata["baseline"] == identity)
                and (kind != "SNAPSHOT" or metadata["baseline"] == state["baseline"]),
                "DEMO backup source or version differs")
        manifest = metadata["files"]
        require(set(manifest) == {"site.tar"} and manifest["site.tar"]["sha256"] == checksum(path)
                and manifest["site.tar"]["bytes"] == path.stat().st_size
                and archive_members(path) == metadata["members"], "DEMO backup integrity check failed")
        return path

    def phase(self, state, phase):
        next_state = dict(state, phase=phase)
        write(self.journal, next_state)
        self.site("phase", payload={"generation": state["generation"], "phase": phase})
        return next_state

    def blocked(self, state):
        write(self.journal, dict(state, phase="BLOCKED"))
        self.resources()
        try:
            self.site("phase", payload={"generation": state["generation"], "phase": "BLOCKED"})
        except (OSError, subprocess.CalledProcessError):
            pass
        self.project.dc("--profile", "runtime", "stop", *RUNTIME)

    def make_backup(self, state, identity, kind):
        protected(self.backups, directory=True)
        folder = self.backups / identity
        folder.mkdir(mode=0o700, exist_ok=False)
        path = folder / "site.tar"
        with path.open("xb") as output:
            os.fchmod(output.fileno(), 0o600)
            self.site("backup", output=output)
            output.flush()
            os.fsync(output.fileno())
        require(path.stat().st_size > 0, "empty DEMO backup")
        write(folder / "manifest.json", {
            "id": identity, "kind": kind, "owner": self.owner(), "generation": state["generation"],
            "source": state["source"], "baseline": state["baseline"],
            "time": datetime.now(timezone.utc).isoformat(),
            "files": {"site.tar": {"sha256": checksum(path), "bytes": path.stat().st_size}},
            "members": archive_members(path),
        })
        self.check_backup(state, identity, kind=kind)
        print(json.dumps({"backup": identity, "type": kind, "sha256": checksum(path)}), flush=True)

    def credentials(self, generation):
        passwords = {name: secrets.token_urlsafe(24) + "_1@aA" for name in ACCOUNTS}
        path = self.root / f"accounts-{generation}.json"
        require(not path.exists(), "DEMO credentials already exist")
        write(path, passwords)
        print(f"Protected local credentials: {path}", flush=True)
        return passwords

    def finish_initialization(self, state):
        self.site("initialize", payload=self.credentials(state["generation"]))
        require(not set(RUNTIME) & self.running(), "stop DEMO runtime before completing initial setup jobs")
        self.site("drain-initial-queue")
        self.freeze()
        self.make_backup(state, state["baseline"], "BASELINE")
        self.phase(state, "READY")

    def initialize(self):
        containers, persisted = self.resources()
        require(not containers and not persisted and not self.root.exists(), "init requires a completely empty DEMO")
        self.project.check_ports(containers)
        with self.operation(init=True):
            containers, persisted = self.resources()
            require(not containers and not persisted, "DEMO resources appeared during initialization")
            self.backups.mkdir(mode=0o700)
            state = {"owner": self.owner(), "source": self.version(), "phase": "INITIALIZING",
                     "generation": uuid4().hex, "baseline": uuid4().hex}
            write(self.journal, state)
            try:
                self.project.credential_files(containers)
                self.project.pull_images()
                self.project.dc("run", "--rm", "--no-deps", "-T", "volume-init")
                self.project.dc("up", "-d", "--wait", "--wait-timeout", "180", *BASE)
                self.project.verify_database_services()
                self.site("install", payload={"generation": state["generation"]})
                self.finish_initialization(state)
            except BaseException:
                self.blocked(state)
                raise

    def start_base(self):
        containers, persisted = self.resources()
        services = {c["Config"]["Labels"]["com.docker.compose.service"] for c in containers.values()}
        require(set(BASE) <= services and len(persisted) >= 5, "DEMO base resources missing")
        self.project.dc("up", "-d", "--no-recreate", "--wait", "--wait-timeout", "180", *BASE)
        self.project.verify_database_services()

    def start(self, state):
        self.check_backup(state, state["baseline"], kind="BASELINE")
        containers, _ = self.resources()
        self.project.check_ports(containers)
        self.start_base()
        self.site("check", payload={"generation": state["generation"]})
        self.project.dc("--profile", "runtime", "up", "-d", "--no-deps", "--no-recreate", *RUNTIME)
        try:
            self.project.smoke()
        except BaseException:
            self.project.dc("--profile", "runtime", "stop", *RUNTIME)
            raise

    def running(self):
        containers, _ = self.resources()
        return {c["Config"]["Labels"]["com.docker.compose.service"]
                for c in containers.values() if c["State"]["Running"]}

    def freeze(self):
        # Stop admission before stopping workers. The queue must contain no pending jobs.
        self.project.dc("--profile", "runtime", "stop", "web", "socketio", "scheduler")
        self.project.dc("--profile", "runtime", "stop", "-t", "60", "worker")
        require(not set(RUNTIME) & self.running(), "DEMO runtime did not stop")
        self.verify_empty_queue()

    def verify_empty_queue(self):
        for kind in ("rq:queue:*", "rq:wip:*", "rq:deferred:*", "rq:scheduled:*"):
            result = self.project.dc("exec", "-T", "redis-queue", "redis-cli", "--scan", "--pattern", kind, capture=True)
            require(not result.strip(), "DEMO has pending queue work")

    def clear_redis(self):
        for name in ("redis-cache", "redis-queue"):
            result = self.project.dc("exec", "-T", name, "redis-cli", "FLUSHALL", capture=True)
            require(result.strip() == "OK", "could not invalidate the isolated DEMO Redis service")

    def mutate(self, action, state, backup_id):
        prior = self.running()
        self.start_base()
        if state["phase"] == "READY":
            self.site("check", payload={"generation": state["generation"]})
        target = None
        if action in {"reset", "restore"}:
            kind = "BASELINE" if action == "reset" else "SNAPSHOT"
            target = self.check_backup(state, state["baseline"] if action == "reset" else backup_id, kind=kind)
        phase = "BACKING_UP" if action == "backup" else "RESTORING"
        originally_blocked = state["phase"] != "READY"
        try:
            self.freeze()
            state = self.phase(state, phase)
            if not originally_blocked:
                self.make_backup(state, uuid4().hex, "SNAPSHOT")
            if action in {"reset", "restore", "rebuild"}:
                self.clear_redis()
            if action in {"reset", "restore"}:
                with target.open("rb") as incoming:
                    self.site(action, incoming=incoming)
                self.verify_empty_queue()
            elif action == "rebuild":
                new = dict(state, generation=uuid4().hex, baseline=uuid4().hex, phase="INITIALIZING")
                self.site("rebuild", payload={"previous": state["generation"], "generation": new["generation"]})
                state = new
                write(self.journal, state)
                self.finish_initialization(state)
                return
            self.phase(state, "READY")
            if set(RUNTIME) <= prior:
                self.start(state)
        except BaseException:
            self.blocked(state)
            raise

    def execute(self, action, *, confirm, backup_id):
        self.project.config()
        if action == "config":
            print(f"Configuration verified for {self.project.project} / {self.project.site}")
            return
        if action in {"status", "preflight"}:
            self.display(preflight=action == "preflight")
            return
        if action in {"reset", "restore", "rebuild"}:
            require(confirm == self.project.site, f"explicit confirmation required: --confirm {self.project.site}")
        if action == "init":
            self.initialize()
            return
        with self.operation():
            state = read(self.journal)
            if action == "stop":
                self.resources()
                self.project.dc("--profile", "*", "stop")
                return
            self.verify_state(state)
            if action == "recover-opening":
                require(state["phase"] in {"INITIALIZING", "RESTORING", "BLOCKED"},
                        "opening recovery requires fenced DEMO data")
                self.start_base()
                require(not set(RUNTIME) & self.running(), "stop the DEMO runtime before opening recovery")
                self.site("recover-opening")
                return
            require(state["phase"] == "READY" or (
                state["phase"] in {"BLOCKED", "RESTORING", "BACKING_UP"} and action in {"reset", "restore"}
            ),
                    "DEMO is blocked or an operation was interrupted")
            if action in {"start", "restart"}:
                if action == "restart":
                    self.resources()
                    self.project.dc("--profile", "runtime", "stop", *RUNTIME)
                self.start(state)
            elif action in {"backup", "reset", "restore", "rebuild"}:
                self.mutate(action, state, backup_id)
            elif action in {"facts", "post"}:
                self.site("check", payload={"generation": state["generation"]})
                self.site(action)
