"""Run destructive lifecycle assertions only on a verified disposable GitHub runner."""

from contextlib import contextmanager
from http.client import HTTPConnection
from http.cookies import SimpleCookie
import json
import multiprocessing
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import time
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4

from classify_changes import current, require


CI = Path(__file__).resolve().parent
ROOT = CI.parents[1]
sys.path.insert(0, str(ROOT / "dev/v1"))
from container.identity import DEMO_PORTS, DEMO_PROJECT
from demo import Lifecycle, archive_members, checksum, read, write
from v1 import Project, check_ambient
from workspace import DEMO, REPOSITORY, STATE, present


def hosted(env, root):
    require(env.get("GITHUB_ACTIONS") == "true" and env.get("RUNNER_ENVIRONMENT") == "github-hosted"
            and env.get("RUNNER_OS") == "Linux" and env.get("GITHUB_REPOSITORY") == REPOSITORY
            and env.get("GITHUB_WORKSPACE") == str(root)
            and not any(key.startswith("HP_V1_") for key in env),
            "DEMO acceptance requires its own disposable GitHub-hosted Linux runner")
    temp = Path(env["RUNNER_TEMP"])
    name = REPOSITORY.split("/")[1]
    require(not present(DEMO) and not present(STATE) and temp.resolve() == temp and temp.is_dir() and temp.name == "_temp"
            and root == temp.parent / name / name and (root / ".git").is_dir(),
            "unexpected dedicated runner checkout or scratch directory")
    return temp


def context(root):
    temp = hosted(os.environ, root)
    evidence = current(root)
    require(evidence["risk"] == "L3", "only the full suite can run DEMO acceptance")
    return temp, evidence


def verify_cli_owner(root, owner):
    require(root == ROOT, "unexpected DEMO acceptance checkout")
    temp, evidence = context(root)
    require(read(temp / "hp-v1-demo-ownership.json") == dict(owner=owner, binding=evidence["binding"]),
            "DEMO run ownership marker mismatch")


class Suite:
    def __init__(self):
        self.temp, self.evidence = context(ROOT)
        check_ambient(DEMO_PROJECT)
        self.out = self.temp / "hp-v1-demo-evidence"
        self.marker = self.temp / "hp-v1-demo-ownership.json"
        self.project = Project(dict(HP_V1_PROJECT=DEMO_PROJECT, HP_V1_WEB_PORT=DEMO_PORTS[0],
                                    HP_V1_SOCKET_PORT=DEMO_PORTS[1]), demo=True)
        self.life = Lifecycle(self.project)
        self.owner = dict(owner=self.life.owner(), binding=self.evidence["binding"])
        self.project.config()

    def cli(self, action, *args, fail=False, capture=False, payload=None, error=None):
        result = subprocess.run([sys.executable, str(ROOT / "dev/v1/v1.py"), "demo", action, *args],
                                check=False, text=True, input=json.dumps(payload) if payload is not None else None,
                                stderr=subprocess.PIPE if error else None, stdout=subprocess.PIPE if capture else None)
        require((result.returncode != 0) == fail, f"unexpected DEMO {action} exit {result.returncode}")
        if error:
            require(error in result.stderr, f"unexpected failure for DEMO {action}: {result.stderr}")
        return result.stdout

    def preflight(self):
        containers, resources = self.life.resources()
        require(not containers and not resources and not self.project.state.exists()
                and not self.project.state.is_symlink() and not self.marker.exists() and not self.marker.is_symlink(),
                "unexpected DEMO resources before hosted acceptance")
        self.project.check_ports(containers)
        write(self.marker, self.owner)
        self.cli("preflight")

    def verify_marker(self):
        require(read(self.marker) == self.owner, "DEMO run ownership marker mismatch")

    @contextmanager
    def unrelated_volume(self):
        witness = f"hp-v1-review-witness-{uuid4().hex}"
        label = "org.haxpower.v1.acceptance-witness"
        self.verify_marker()
        self.project.run("volume", "create", "--label", f"{label}={witness}",
                         "--label", "com.docker.compose.project=hp-v1-review-witness", witness, capture=True)

        def inspect():
            volume, = json.loads(self.project.run("volume", "inspect", witness, capture=True))
            require(volume["Labels"].get(label) == witness, "acceptance witness ownership changed")
            return volume

        try:
            before = inspect()
            yield
            require(inspect() == before, "DEMO lifecycle modified an unrelated project's volume")
        finally:
            inspect()
            self.project.run("volume", "rm", witness, capture=True)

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

    def review_probe(self, action, payload=None, *, exit_code=0):
        args = [action] if payload is None else [action, json.dumps(payload)]
        with (CI / "demo_review_probe.py").open("rb") as source:
            outcome = subprocess.run([*self.project.compose, "exec", "-T", "bench",
                                      "/bench/work/frappe-bench/env/bin/python", "-", *args],
                                     env=self.project.environment, stdin=source, stdout=subprocess.PIPE)
        require(outcome.returncode == exit_code, f"unexpected review probe result for {action}")
        if not exit_code:
            return json.loads(outcome.stdout)

    def post(self, action, kwargs, *, account="operator", error=None):
        output = self.cli("post", capture=True, payload={"operation": action, "account": account, "data": kwargs},
                          fail=bool(error), error=error)
        return json.loads(output) if not error else None

    def request_checks(self):
        sample = self.review_probe("sample")
        batch = {"mode": "BATCH", "batchNo": f"Review CLI {uuid4().hex}"}
        base = dict(sku_id=sample["sku"], uom=sample["unit"], batch=batch)
        reason = "Ephemeral review acceptance"

        def data(**payload):
            return dict(key=uuid4().hex, reason=reason, **payload)

        def replay(action, payload, expected):
            before = self.review_probe("counts")
            facts = self.facts()
            require(self.post(action, payload) == expected and self.review_probe("counts") == before
                    and self.facts() == facts,
                    f"{action} did not replay the same durable result")

        def revoked(action, payload, *, permission=None):
            before = self.review_probe("counts")
            permission = permission or action
            self.review_probe("revoke", permission)
            try:
                self.post(action, payload, error="Haxpower access is denied")
            finally:
                self.review_probe("reinstate", permission)
            require(self.review_probe("counts") == before, f"{action} changed facts after authorization was revoked")

        receipt_line = dict(base, location_id=sample["first"], quantity="1")
        receipt = data(lines=[receipt_line])
        first = self.post("receipt", receipt)
        require(first["operation_id"], "CLI receipt did not post")
        replay("receipt", dict(receipt, lines=[dict(receipt_line, quantity="1.000", notes="")]), first)
        before = self.review_probe("counts")
        self.post("receipt", dict(receipt, lines=[dict(receipt_line, quantity="2")]),
                  error="DEMO_REQUEST_CONTENT_CONFLICT")
        require(self.review_probe("counts") == before, "content conflict mutated facts")
        revoked("receipt", receipt)
        time.sleep(1.1)
        other = self.post("receipt", receipt, account="selected-operator")
        require(other["operation_id"] and other["document_id"] != first["document_id"],
                "same request key leaked across registered actors")

        issue = data(lines=[dict(base, source_location_id=sample["first"], quantity="3")])
        before = self.review_probe("counts")
        prior_drafts = set(self.review_probe("issue-drafts"))
        self.post("issue", issue, error="INSUFFICIENT_STOCK")
        held = self.review_probe("counts")
        [draft] = set(self.review_probe("issue-drafts")) - prior_drafts
        require(held["HP V1 Stock Document"] == before["HP V1 Stock Document"] + 1
                and held["Stock Ledger Entry"] == before["Stock Ledger Entry"], "failed issue did not leave one draft")
        self.post("issue", issue, error="INSUFFICIENT_STOCK")
        require(self.review_probe("counts") == held, "retry after draft creation created extra facts")
        self.post("receipt", data(lines=[dict(receipt_line, quantity="4")]))
        time.sleep(1.1)
        resumed_before = self.review_probe("counts")
        issued = self.post("issue", issue)
        resumed_after = self.review_probe("counts")
        require(issued["operation_id"] and issued["document_id"] == draft and resumed_after["HP V1 Stock Document"]
                == resumed_before["HP V1 Stock Document"]
                and resumed_after["Stock Ledger Entry"] == resumed_before["Stock Ledger Entry"] + 1,
                "issue did not post from the existing draft")
        replay("issue", issue, issued)
        revoked("issue", issue)
        correction = data(original_operation=issued["operation_id"],
                          adjustments=[dict(original_line_id=issued["lines"][0]["line_id"], quantity="1")])
        asked = self.post("request-correction", correction)
        require(asked["submission_id"], "CLI correction did not create a formal submission")
        replay("request-correction", correction, asked)
        revoked("request-correction", correction, permission="issue")
        time.sleep(1.1)
        move = data(lines=[dict(base, source_location_id=sample["first"], target_location_id=sample["second"],
                                quantity="1")])
        moved = self.post("transfer", move)
        require(moved["operation_id"], "CLI transfer did not dispatch")
        replay("transfer", move, moved)
        revoked("transfer", move)
        time.sleep(1.1)
        count = data(location_id=sample["first"], sku_id=sample["sku"], batch=batch, actual="3")
        counted = self.post("count", count)
        require(counted["operation_id"], "CLI count did not post")
        replay("count", count, counted)
        revoked("count", count)
        return {"first": first, "independent_actor": other, "issue": issued, "transfer": moved,
                "count": counted, "correction_submission": asked["submission_id"],
                "stable_retry": True, "conflict_rejected": True, "revoked_replay_rejected": True,
                "issue_counts": {"before": before, "draft": held, "before_resume": resumed_before,
                                 "after_resume": resumed_after},
                "existing_draft_resumed": True}, receipt

    def interrupted_rebuild(self, stage, old, before):
        site = self.life.site

        def interrupt(action, **kwargs):
            if action == "rebuild":
                if stage == "native-drop":
                    self.review_probe("interrupt-drop", kwargs["payload"], exit_code=78)
                    raise RuntimeError("acceptance interruption at native-drop")
                else:
                    site(action, **kwargs)
                    os._exit(77)
            return site(action, **kwargs)

        def run():
            with patch.object(self.life, "site", interrupt), self.life.operation():
                self.life.mutate("rebuild", old, None)

        if stage == "before-host-publish":
            host = multiprocessing.get_context("fork").Process(target=run)
            host.start()
            host.join()
            require(host.exitcode == 77, "host did not terminate after the new generation install")
        else:
            try:
                run()
            except RuntimeError as error:
                require(str(error) == "acceptance interruption at native-drop", "wrong interruption")
            else:
                raise ValueError("expected interrupted rebuild")
        pending = read(self.life.pending)
        transition = read(self.life.transitions / f"{pending['id']}.json")
        container = self.review_probe("transition")
        require(read(self.life.journal)["generation"] == old["generation"] and container == {
            "transition": transition["id"],
            "generation": old["generation"] if stage == "native-drop" else transition["new"]["generation"],
            "rebuild_step": "DROPPING" if stage == "native-drop" else "INSTALLED",
        }, "interruption did not exercise the expected host/container window")
        status = json.loads(self.cli("status", capture=True))
        require(status["data"] == "BLOCKED" and status["rebuild_transition"] == transition["id"]
                and not set(("web", "socketio", "worker", "scheduler")) & self.life.running(),
                "interrupted rebuild did not fence runtime")
        self.cli("start", fail=True, error="DEMO rebuild transition pending")
        self.cli("post", fail=True, error="DEMO rebuild transition pending")
        self.cli("recover-rebuild", "--confirm", self.project.site, "--transition-id", transition["id"])
        require(self.facts() == before and read(self.life.journal)["generation"] == old["generation"],
                "rebuild interruption recovery did not reproduce the exact old generation")
        return {"transition": transition["id"], "snapshot_sha256": transition["snapshot_sha256"],
                "old_generation": old["generation"], "attempted_generation": transition["new"]["generation"],
                "container_checkpoint": container, "recovered": before}

    def rebuild_checks(self, state, prior_receipt, prior_result=None):
        before = self.facts()
        failures = {stage: self.interrupted_rebuild(stage, state, before) for stage in ("native-drop", "before-host-publish")}
        baseline = checksum(self.life.check_backup(state, state["baseline"], kind="BASELINE"))
        previous = {path: checksum(path) for folder in self.life.backups.iterdir()
                    if (folder / "manifest.json").is_file()
                    for path in (folder / "manifest.json", folder / "site.tar")}
        transitions = set(self.life.transitions.iterdir())
        self.cli("rebuild", "--confirm", self.project.site)
        [path] = set(self.life.transitions.iterdir()) - transitions
        transition = read(path)
        rebuilt = read(self.life.journal)
        after = self.facts()
        require(rebuilt["phase"] == "READY" and rebuilt["generation"] == transition["new"]["generation"]
                and before["initialization"]["generation"] != after["initialization"]["generation"]
                and rebuilt["baseline"] != state["baseline"], "confirmed rebuild did not publish a new generation")
        require(after["opening_buckets"] == 1000 and after["native_movements"] == 959
                and after["initialization"]["zero_buckets"] == 44 and after["initialization"]["groups"] == 11
                and after["initialization"]["specifications"] == 261 and after["initialization"]["skus"] == 550
                and after["initialization"]["freeze"] != before["initialization"]["freeze"]
                and after["initialization"]["signoff"] != before["initialization"]["signoff"]
                and after["initialization"]["t0"] > before["initialization"]["t0"]
                and after["opening_report_sha256"] != before["opening_report_sha256"],
                "new generation lacks its own complete evidence")
        old_snapshot = self.life.check_backup(state, transition["snapshot"], kind="SNAPSHOT")
        with tarfile.open(old_snapshot, "r") as archive:
            require(json.load(archive.extractfile("facts.json")) == before, "pre-rebuild snapshot does not retain B")
        require(all(checksum(path) == sha for path, sha in previous.items()),
                "rebuild overwrote an older backup")
        self.cli("restore", "--confirm", self.project.site, "--backup-id", transition["snapshot"], fail=True,
                 error="DEMO backup source or version differs")
        self.cli("start")
        self.http_checks(rebuilt)
        sample = self.review_probe("sample")
        receipt = dict(prior_receipt, lines=[dict(prior_receipt["lines"][0], sku_id=sample["sku"],
                                                location_id=sample["first"], uom=sample["unit"])])
        posted = self.post("receipt", receipt)
        usable = self.facts()
        require(posted["operation_id"] and usable["native_movements"] == after["native_movements"] + 1,
                "new generation did not accept ordinary stock with a previously used key")
        new_baseline = checksum(self.life.check_backup(rebuilt, rebuilt["baseline"], kind="BASELINE"))
        before_recovery = set(self.life.backups.iterdir())
        self.cli("recover-rebuild", "--confirm", self.project.site, "--transition-id", transition["id"])
        [displaced] = set(self.life.backups.iterdir()) - before_recovery
        displaced_snapshot = self.life.check_backup(rebuilt, displaced.name, kind="SNAPSHOT")
        with tarfile.open(displaced_snapshot, "r") as archive:
            require(json.load(archive.extractfile("facts.json")) == usable, "recovery lost the displaced generation")
        rolled_back = self.facts()
        require(rolled_back == before and not self.life.pending.exists(),
                "recovery from a completed rebuild did not reproduce the old generation")
        if prior_result is not None:
            counts = self.review_probe("counts")
            require(self.post("receipt", prior_receipt) == prior_result and self.review_probe("counts") == counts,
                    "restored generation did not retain its durable request association")
        self.cli("start")
        self.http_checks(state)
        require(checksum(old_snapshot) == transition["snapshot_sha256"]
                and checksum(self.life.check_backup(rebuilt, rebuilt["baseline"], kind="BASELINE")) == new_baseline,
                "cross-generation recovery damaged archived material")
        return {"interruptions": failures, "transition": transition["id"],
                "old_baseline": state["baseline"], "new_baseline": rebuilt["baseline"],
                "pre_rebuild_snapshot": transition["snapshot"], "displaced_snapshot": displaced.name,
                "old_baseline_sha256": baseline, "pre_rebuild_snapshot_sha256": checksum(old_snapshot),
                "new_baseline_sha256": new_baseline, "displaced_snapshot_sha256": checksum(displaced_snapshot),
                "before": before, "after": after, "after_new_business": usable, "rolled_back": rolled_back}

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
        requests, prior = self.request_checks()
        write(self.out / "review-requests.json", dict(context=self.evidence["context"], checks=requests))
        with self.unrelated_volume():
            rebuild = self.rebuild_checks(state, prior, requests["first"])
        rebuild["unrelated_project_volume"] = "verified"
        write(self.out / "review-rebuild.json", dict(context=self.evidence["context"], checks=rebuild))


if __name__ == "__main__":
    suite = Suite()
    action, = sys.argv[1:]
    {"preflight": suite.preflight, "test": suite.test, "cleanup": suite.cleanup}[action]()
