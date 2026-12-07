"""Reuse the fixed DEMO lifecycle under its operation lock."""

from contextlib import contextmanager, redirect_stdout
import gzip
import hashlib
import io
import json
import os
from pathlib import PurePosixPath
import pkgutil
import shutil
import subprocess
import tarfile

import workspace as ws
import v1
from container.identity import DEMO_PORTS, DEMO_PROJECT
from demo import BASE, RUNTIME, Lifecycle, checksum
from .admission import decode
from .state import fsync_directory, identifier


class Project(v1.Project):
    def run(self, *args, capture=False):
        return self.command((*self.docker, *args), capture=capture)

    def dc(self, *args, capture=False):
        return self.command((*self.compose, *args), capture=capture)

    def command(self, command, *, capture=False, incoming=None, output=None, data=None, text=True):
        try:
            return subprocess.run(command, env=self.environment, check=True,
                                  stdin=incoming, stdout=subprocess.PIPE if capture else output or subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, input=data, text=text,
                                  pass_fds=self.locks).stdout
        except (OSError, subprocess.CalledProcessError):
            # Do not forward a CalledProcessError with arguments or raw tool logs.
            raise ValueError("fixed UAT Docker operation failed (verify local Docker and the recorded phase)") from None


class Runtime(Lifecycle):
    def __init__(self, locks):
        # The installed package keeps its own code and runs against the registered
        # checkout. Rebind only instance configuration paths from workspace.
        root = ws.DEMO
        v1.ROOT = root
        v1.APP = root / "apps/haxpower_v1"
        v1.HERE = root / "dev/v1"
        v1.TOOLS = v1.HERE / "container"
        v1.LOCK = v1.HERE / "versions.lock.json"
        v1.check_ambient(DEMO_PROJECT)
        project = Project(dict(HP_V1_PROJECT=DEMO_PROJECT, HP_V1_WEB_PORT=DEMO_PORTS[0],
                               HP_V1_SOCKET_PORT=DEMO_PORTS[1]), demo=True)
        project.locks = locks
        super().__init__(project)

    def version(self):
        return ws.host_source()

    def site(self, action, *, payload=None, incoming=None, output=None, capture=False):
        return self.project.command(
            (*self.project.compose, "exec", "-T", "bench", "python", "/opt/hp-v1/bench.py", f"demo-{action}"),
            data=json.dumps(payload).encode() if payload is not None else None,
            incoming=incoming, output=output, capture=capture, text=False,
        )

    def guest(self, action, record, candidate, *, archive=None, **options):
        code = pkgutil.get_data(__package__, "guest.py").decode()
        command = (*self.project.compose, "exec", "-T", "bench",
                   "/bench/work/frappe-bench/env/bin/python", "-c", code, action)
        request = {
            "id": record["id"], "generation": record["environment"]["generation"],
            "environment": [self.project.project, self.project.site, self.project.database],
            "old_site": record["source"]["site"], "new_site": record["target"]["site"],
            "old_sha": record["source"]["sha"], "new_sha": record["target"]["sha"],
            "snapshot": record["snapshot"],
            "site_source": candidate["site"], "app": candidate["app"],
            "projection": None, "check_sessions": True, **options,
        }
        try:
            if archive is not None:
                ws.require(action == "restore", "only native recovery accepts an archive")
                with archive.open("rb") as incoming:
                    return decode(self.project.command((*command, json.dumps(request)), capture=True, incoming=incoming))
            return decode(self.project.command(command, capture=True, data=json.dumps(request)))
        except ValueError:
            raise ValueError(f"fixed UAT site refused {action}") from None

    def stop_runtime(self):
        self.project.dc("--profile", "runtime", "stop", "web", "socketio", "scheduler")
        self.project.dc("--profile", "runtime", "stop", "-t", "60", "worker")
        ws.require(not set(RUNTIME) & self.running(), "UAT runtime stop could not be verified")

    def freeze(self):
        self.stop_runtime()
        self.verify_empty_queue()
        for registry in ("failed", "started"):
            pending = self.project.dc("exec", "-T", "redis-queue", "redis-cli", "--scan",
                                      "--pattern", f"rq:{registry}:*", capture=True)
            ws.require(not pending.strip(), "UAT queue has unfinished jobs")

    def quiet_start_base(self):
        with redirect_stdout(io.StringIO()):
            self.start_base()

    def prepare_source_mounts(self):
        # Docker binds the lock file inode. Recreate only Bench; remove stopped
        # runtime containers so startup mounts the checked-out target files.
        containers, persisted = self.resources()
        ws.require(len(persisted) == 6 and not set(RUNTIME) & self.running(), "unexpected UAT runtime resources")
        removed = {item["Config"]["Labels"]["com.docker.compose.service"] for item in containers.values()}
        self.project.dc("stop", "bench")
        self.project.dc("--profile", "runtime", "rm", "-f", *sorted(({"bench"} | set(RUNTIME)) & removed))
        self.project.dc("up", "-d", "--no-deps", "--wait", "--wait-timeout", "180", "bench")
        self.resources()
        ws.require(not set(RUNTIME) & self.running(), "unexpected UAT runtime admission")

    def resource_ids(self):
        _, persisted = self.resources()
        ws.require(len(persisted) == 6, "incomplete UAT persistent resources")
        identities = {}
        for name in sorted(persisted):
            kind = "volume" if name.endswith("-data") else "network"
            item, = json.loads(self.project.run(kind, "inspect", name, capture=True))
            identities[name] = item["Id"] if kind == "network" else [item["Mountpoint"], item["CreatedAt"]]
        return identities

    def clearance(self, minimum):
        ws.require(shutil.disk_usage(self.root).free >= minimum, "insufficient free space for UAT backup materials")
        for service, path in (("bench", "/bench"), ("mariadb", "/var/lib/mysql")):
            available = self.project.dc("exec", "-T", service, "df", "-Pk", path, capture=True)
            ws.require(int(available.splitlines()[-1].split()[3]) * 1024 >= minimum,
                       "insufficient Docker storage for UAT recovery materials")

    def archive(self, state, backup, *, kind):
        with redirect_stdout(io.StringIO()):
            self.make_backup(state, backup, kind)
        archive = self.check_backup(state, backup, kind=kind)
        verify_archive(archive)
        return {"id": backup, "sha256": checksum(archive), "bytes": archive.stat().st_size,
                "time": ws.private_json(archive.parent / "manifest.json")["time"]}

    def verify_archive(self, state, evidence, *, kind):
        archive = self.check_backup(state, identifier(evidence["id"]), kind=kind)
        ws.require(checksum(archive) == evidence["sha256"] and archive.stat().st_size == evidence["bytes"],
                   "UAT recovery archive does not match its transition record")
        verify_archive(archive)
        return archive

    def validate_snapshot_contents(self, selected, inspected):
        archive = self.backups / identifier(selected) / "site.tar"
        with tarfile.open(archive, "r:") as stream:
            config = decode(stream.extractfile("site-config.json").read())
            facts = decode(stream.extractfile("facts.json").read())
        digest = hashlib.sha256(json.dumps(config, sort_keys=True, ensure_ascii=True,
                                           allow_nan=False, separators=(",", ":")).encode()).hexdigest()
        ws.require(inspected["metadata"]["config"] == digest, "UAT backup config differs from deployed config")
        ws.require(facts == dict(inspected["facts"]["demo"], versions=inspected["versions"]),
                   "UAT backup facts differ from the fenced site's facts")


def verify_archive(path):
    allowed = {"site.sql.gz", "site-config.json", "facts.json"}
    roots = {"private/files", "public/files", "private/haxpower_v1"}
    seen = set()
    with tarfile.open(path, "r:") as archive:
        for member in archive:
            raw = member.name.rstrip("/")
            name = PurePosixPath(raw)
            ws.require(str(name) == raw and not name.is_absolute() and ".." not in name.parts and raw not in seen
                       and (raw in allowed and member.isfile()
                            or (member.isfile() or member.isdir())
                            and any(raw == root or raw.startswith(root + "/") for root in roots)),
                       "invalid UAT recovery archive member")
            seen.add(raw)
            if raw == "site.sql.gz":
                with gzip.GzipFile(fileobj=archive.extractfile(member)) as sql:
                    header = sql.read(8192)
                    ws.require(header.startswith(b"-- ") and b"Partial Backup" not in header,
                               "UAT SQL backup is unreadable or partial")
                    auth_table = b"`__Auth`"
                    contains_auth = auth_table in header
                    tail = header[-len(auth_table):]
                    while block := sql.read(1024 * 1024):
                        contains_auth = contains_auth or auth_table in tail + block
                        tail = block[-len(auth_table):]
                    ws.require(contains_auth, "UAT native backup lacks the authentication table")
            elif raw in allowed:
                with archive.extractfile(member) as stream:
                    ws.require(isinstance(decode(stream.read()), dict), "invalid UAT archive JSON")
    ws.require(allowed | roots <= seen, "UAT recovery archive is incomplete")


def remove_pending(path):
    path.unlink()
    fsync_directory(path.parent)
