"""Run destructive lifecycle assertions only on a verified disposable GitHub runner."""

from http.client import HTTPConnection
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from urllib.parse import urlencode
from uuid import uuid4

from classify_changes import current, require


CI = Path(__file__).resolve().parent
ROOT = CI.parents[1]
sys.path.insert(0, str(ROOT / "dev/v1"))
from container.identity import DEMO_PORTS, DEMO_PROJECT
from demo import Lifecycle, archive_members, checksum, read, write
from v1 import Project, check_ambient


def hosted(env):
    require(env.get("GITHUB_ACTIONS") == "true" and env.get("RUNNER_ENVIRONMENT") == "github-hosted"
            and env.get("RUNNER_OS") == "Linux" and Path(env.get("GITHUB_WORKSPACE", "")).resolve() == ROOT
            and not any(key.startswith("HP_V1_") for key in env),
            "DEMO acceptance requires its own disposable GitHub-hosted Linux runner")


class Suite:
    def __init__(self):
        hosted(os.environ)
        check_ambient(DEMO_PROJECT)
        self.evidence = current()
        require(self.evidence["risk"] == "L3", "only the full suite can run DEMO acceptance")
        self.temp = Path(os.environ["RUNNER_TEMP"]).resolve()
        self.out = self.temp / "hp-v1-demo-evidence"
        self.marker = self.temp / "hp-v1-demo-ownership.json"
        self.project = Project(dict(HP_V1_PROJECT=DEMO_PROJECT, HP_V1_WEB_PORT=DEMO_PORTS[0],
                                    HP_V1_SOCKET_PORT=DEMO_PORTS[1]), demo=True)
        self.life = Lifecycle(self.project)
        self.owner = dict(owner=self.life.owner(), binding=self.evidence["binding"])
        self.project.config()

    def cli(self, action, *args, fail=False, capture=False):
        result = subprocess.run([sys.executable, str(ROOT / "dev/v1/v1.py"), "demo", action, *args],
                                check=False, text=True, stdout=subprocess.PIPE if capture else None)
        require((result.returncode != 0) == fail, f"unexpected DEMO {action} exit {result.returncode}")
        return result.stdout

    def preflight(self):
        self.cli("preflight")
        containers, resources = self.life.resources()
        require(not containers and not resources and not self.project.state.exists() and not self.marker.exists(),
                "unexpected DEMO resources before hosted acceptance")
        write(self.marker, self.owner)

    def verify_marker(self):
        require(read(self.marker) == self.owner, "DEMO run ownership marker mismatch")

    def cleanup(self):
        self.verify_marker()
        self.life.resources()
        self.project.dc("--profile", "*", "down", "--volumes")
        containers, resources = self.life.resources()
        require(not containers and not resources, "owned DEMO resources remain")
        print("Verified removal of this runner's DEMO containers, networks and volumes.", flush=True)

    def http(self, path, *, cookie="", method="GET", form=None, csrf=None, status=200):
        client = HTTPConnection("127.0.0.1", int(DEMO_PORTS[0]), timeout=90)
        try:
            headers = {"Host": self.project.site, "Cookie": cookie}
            if form is not None:
                headers["Content-Type"] = "application/x-www-form-urlencoded"
            if csrf:
                headers["X-Frappe-CSRF-Token"] = csrf
            client.request(method, path, urlencode(form) if form is not None else None, headers=headers)
            response = client.getresponse()
            payload = response.read()
            require(response.status == status, f"unexpected HTTP status {response.status} for {path}")
            cookies = SimpleCookie()
            for header, value in response.getheaders():
                if header.casefold() == "set-cookie":
                    cookies.load(value)
            return json.loads(payload) if payload else {}, cookies
        finally:
            client.close()

    def http_checks(self, state):
        credentials = read(self.project.state / f"accounts-{state['generation']}.json")
        for label, scope in (("all", 3), ("selected", 1), ("none", 0), ("operator", None)):
            user = f"demo-{label}@example.invalid"
            _, cookies = self.http("/api/method/login", method="POST", form={"usr": user, "pwd": credentials[label]})
            cookie = "sid=" + cookies["sid"].value
            text, _ = self.http("/api/method/frappe.auth.get_logged_user", cookie=cookie)
            require(text["message"] == user, "DEMO login identity mismatch")
            if scope is not None:
                message, _ = self.http("/api/method/haxpower_v1.access.api.list_warehouses", cookie=cookie)
                require(message["message"]["total"] == scope, "DEMO warehouse scope leaked")
            if label != "none":
                message, _ = self.http("/api/method/haxpower_v1.inventory.read.api.stock?limit=1", cookie=cookie)
                require(message["message"]["rows"], "authorized DEMO stock query has no data")
            if label in {"all", "selected", "operator"}:
                token, _ = self.http("/api/method/haxpower_v1.access.api.csrf_token", cookie=cookie)
                csrf = token["message"]["csrf_token"]
                if label != "operator":
                    self.http("/api/method/haxpower_v1.reporting.api.generate", method="POST", cookie=cookie,
                              csrf=csrf, form={"report": "stock"}, status=200 if label == "all" else 403)
                if label == "operator":
                    self.http("/api/method/haxpower_v1.inventory.receipt.service.submit", method="POST",
                              cookie=cookie, csrf=csrf, form={"demo_mode": "1"}, status=403)
                    self.http("/api/resource/Stock%20Entry", method="POST", cookie=cookie, csrf=csrf,
                              form={"purpose": "Material Receipt"}, status=403)
        print("DEMO authenticated inventory reads, ALL/SELECTED/NONE, independent export and HTTP write refusal passed.",
              flush=True)

    def facts(self):
        return json.loads(self.cli("facts", capture=True))

    def post_checks(self):
        source = CI / "demo_post_checks.py"
        with source.open("rb") as incoming:
            outcome = subprocess.run([*self.project.compose, "exec", "-T", "bench",
                                      "/bench/work/frappe-bench/env/bin/python", "-"], env=self.project.environment,
                                     stdin=incoming, stdout=subprocess.PIPE, check=True)
        return json.loads(outcome.stdout)

    def invalid_restore(self, state, snap):
        original = self.life.check_backup(state, snap, kind="SNAPSHOT")
        identity = uuid4().hex
        folder = self.life.backups / identity
        folder.mkdir(mode=0o700)
        invalid = folder / "site.tar"
        with invalid.open("xb") as output, tarfile.open(fileobj=output, mode="w") as dest:
            os.fchmod(output.fileno(), 0o600)
            with tarfile.open(original, "r") as source:
                for entry in source:
                    if entry.name != "facts.json":
                        dest.addfile(entry, source.extractfile(entry) if entry.isfile() else None)
        metadata = read(original.parent / "manifest.json")
        write(folder / "manifest.json", dict(metadata, id=identity,
              files={"site.tar": {"sha256": checksum(invalid), "bytes": invalid.stat().st_size}},
              members=archive_members(invalid)))
        self.cli("restore", "--confirm", self.project.site, "--backup-id", identity, fail=True)
        status = json.loads(self.cli("status", capture=True))
        require(status["data"] == "BLOCKED" and not set(("web", "socketio", "worker", "scheduler")) & self.life.running(),
                "failed restore did not fence runtime")
        self.cli("start", fail=True)

    def independent_restore(self, state, snapshot):
        source = self.life.check_backup(state, snapshot, kind="SNAPSHOT")
        previous, _ = self.life.resources()
        self.cleanup()
        self.project.dc("run", "--rm", "--no-deps", "-T", "volume-init")
        self.project.dc("up", "-d", "--wait", "--wait-timeout", "180", "mariadb", "redis-cache", "redis-queue", "bench")
        fresh, _ = self.life.resources()
        require(not previous.keys() & fresh.keys(), "independent restore reused previous containers")
        self.life.site("install", payload={"generation": state["generation"]})
        self.life.site("drain-initial-queue")
        self.life.verify_empty_queue()
        state = self.life.phase(state, "RESTORING")
        with source.open("rb") as incoming:
            self.life.site("restore", incoming=incoming)
        self.life.verify_empty_queue()
        self.life.phase(state, "READY")
        return self.facts()

    def test(self):
        self.verify_marker()
        self.cli("init")
        state = read(self.life.journal)
        a = self.facts()
        self.cli("init", fail=True)
        self.cli("reset", fail=True)
        self.cli("rebuild", fail=True)
        write(self.life.journal, dict(state, source="0" * 64))
        try:
            self.cli("start", fail=True)
            require(json.loads(self.cli("status", capture=True))["data"] == "VERSION_MISMATCH",
                    "source version mismatch was not diagnosed")
        finally:
            write(self.life.journal, state)
        self.cli("start")
        self.http_checks(state)
        require(self.facts() == a, "HTTP/read checks changed stock or documents")
        b = self.post_checks()
        require(b != a, "DEMO workflows did not change state A")
        self.cli("stop")
        self.cli("start")
        require(self.facts() == b, "stop/start lost DEMO state B")
        old = set(self.life.backups.iterdir())
        self.cli("backup")
        snapshot, = set(self.life.backups.iterdir()) - old
        snap = snapshot.name
        snapshot_sha256 = checksum(self.life.check_backup(state, snap, kind="SNAPSHOT"))
        self.cli("reset", "--confirm", self.project.site)
        require(self.facts() == a, "reset did not restore factual state A")
        baseline_sha256 = checksum(self.life.check_backup(state, state["baseline"], kind="BASELINE"))
        self.invalid_restore(state, snap)
        self.cli("reset", "--confirm", self.project.site)
        require(self.facts() == a, "confirmed recovery from blocked state did not restore state A")
        evidence = dict(
            binding=self.evidence["binding"], context=self.evidence["context"], baseline_sha256=baseline_sha256,
            snapshot_sha256=snapshot_sha256, before=a, after=b, baseline_restore="verified",
            failed_restore_runtime_fence="verified", reads_and_http_write_refusal="verified",
        )
        write(self.out / "lifecycle.json", dict(evidence, independent_snapshot_restore="pending"))
        require(self.independent_restore(state, snap) == b, "independent restore did not recover state B")
        self.cli("start")
        self.http_checks(state)
        write(self.out / "lifecycle.json", dict(evidence, independent_snapshot_restore="verified"))


if __name__ == "__main__":
    suite = Suite()
    action, = sys.argv[1:]
    {"preflight": suite.preflight, "test": suite.test, "cleanup": suite.cleanup}[action]()
