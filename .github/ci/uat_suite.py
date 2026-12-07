"""Real version transitions on the dedicated hosted DEMO runner only."""

from contextlib import contextmanager
import json
import multiprocessing
import os
import subprocess
import sys
import time
from unittest.mock import patch
from uuid import uuid4

from demo_suite import ROOT, Suite, context, require
from demo import checksum, read, write
import workspace as ws
from install_uat import install
from uat_upgrade import controller
from uat_upgrade.contract import LEGACY, version
from uat_upgrade.runtime import Project, Runtime


class UpgradeSuite(Suite):
    def __init__(self):
        self.temp, self.evidence = context(ROOT)
        self.out = self.temp / "hp-v1-demo-evidence"
        self.clone = self.temp / "hp-uat-transition" / "checkout"
        self.state = self.clone.parent / "state"
        self.marker = self.clone.parent / "ownership.json"
        self.root = self.clone.parent / "tasks"
        self.candidate = self.evidence["context"]["candidate"]
        self.project = None

    def command(self, *args, cwd=None, data=None, capture=False, expected=0):
        result = subprocess.run(args, cwd=cwd or self.clone, input=data, text=True,
                                stdout=subprocess.PIPE if capture else None)
        require(result.returncode == expected, f"isolated command failed: {args[0]} / {result.returncode}")
        return result.stdout

    def git(self, *args, capture=False):
        return self.command("git", "--no-replace-objects", *args, capture=capture)

    @contextmanager
    def isolated(self):
        # This code is outside the shipped controller package. The test driver
        # is bound to the actual hosted event and a throwaway Git repository.
        with patch.multiple(ws, DEMO=self.clone, TASK_ROOT=self.root, STATE=self.state):
            yield

    def assert_owner(self):
        require(read(self.marker) == {"candidate": self.candidate, "binding": self.evidence["binding"],
                                      "checkout": str(self.clone)}, "isolated transition ownership differs")
        require(ws.identify(self.clone) and ws.output(self.clone, "rev-parse", LEGACY + "^{commit}") == LEGACY,
                "isolated checkout identity differs")

    def runtime(self):
        life = Runtime(())
        life.project.config()
        return life

    def cli(self, action, *args, fail=False, capture=False, payload=None, error=None):
        arguments = ("-c", "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));"
                     "from unittest.mock import patch;"
                     "import workspace;"
                     "from pathlib import Path;"
                     "state=Path(sys.argv.pop(1));"
                     "demo=Path(sys.argv.pop(1));"
                     "scope=patch.multiple(workspace,STATE=state,DEMO=demo,TASK_ROOT=demo.parent/'tasks');"
                     "scope.start();"
                     "runpy.run_path(str(demo/'dev/v1/v1.py'),run_name='__main__')",
                     str(self.clone / "dev/v1"), str(self.state), str(self.clone))
        if ws.output(self.clone, "rev-parse", "HEAD") == LEGACY:
            arguments = (str(self.clone / "dev/v1/v1.py"),)
        result = subprocess.run([sys.executable, *arguments, "demo", action, *args], cwd=self.clone,
                                check=False, text=True, input=json.dumps(payload) if payload is not None else None,
                                stderr=subprocess.PIPE if error else None, stdout=subprocess.PIPE if capture else None)
        require((result.returncode != 0) == fail and (error is None or error in result.stderr),
                f"unexpected isolated DEMO {action} result")
        return result.stdout

    def initialize(self):
        require(not self.clone.parent.exists() and not self.clone.parent.is_symlink(), "UAT scratch path already exists")
        self.clone.parent.mkdir(mode=0o700)
        self.command("git", "clone", "--no-local", "--no-checkout", str(ROOT), str(self.clone), cwd=self.temp)
        self.git("fetch", "--no-tags", str(ROOT), self.candidate)
        self.git("remote", "set-url", "origin", ws.ORIGIN)
        self.git("switch", "--detach", LEGACY)
        for name, value in (("user.name", "UAT Test"), ("user.email", "uat-test@example.invalid")):
            self.git("config", name, value)
        for directory in (self.root, self.state):
            directory.mkdir(mode=0o700)
        write(self.marker, {"candidate": self.candidate, "binding": self.evidence["binding"],
                            "checkout": str(self.clone)})
        self.assert_owner()
        life = self.runtime()
        resources = life.resources()
        require(not any(resources) and not life.root.exists(), "fixed project is not empty on the hosted runner")
        self.cli("init")
        with ws.locked() as path:
            data = dict(schema=1, repository=ws.REPOSITORY, origin=ws.ORIGIN, common=str(self.clone / ".git"),
                        task_root=str(self.root), demo=ws.journal_identity(LEGACY), tasks={})
            ws.pinned(data)
            ws.save(path, data)
        self.cli("start")
        self.project = life.project
        return read(life.journal)

    def fixture(self, *, faulty=False):
        # Fixture commits are descendants of the verified event candidate.
        # They never enter the official App or the production admission path.
        app = self.clone / "apps/haxpower_v1"
        project = app / "pyproject.toml"
        package = app / "haxpower_v1"
        version_file = package / "__init__.py"
        version_file.write_text(version_file.read_text().replace("0.23.0", "0.23.91"))
        project.write_text(project.read_text().replace("0.23.0", "0.23.91"))
        fixture = ROOT / "dev/v1/container/fixtures/app-0.1.0/haxpower_v1/hp_v1/doctype/hp_v1_migration_sample"
        directory = package / "hp_v1/doctype/hp_v1_uat_sample"
        directory.mkdir()
        for filename in fixture.iterdir():
            if filename.is_file() and filename.suffix in {".py", ".json"}:
                name = filename.name.replace("hp_v1_migration_sample", "hp_v1_uat_sample")
                contents = filename.read_text().replace("HP V1 Migration Sample", "HP V1 UAT Sample")
                (directory / name).write_text(contents.replace("HPV1MigrationSample", "HPV1UATSample"))
        patch_file = package / "patches/uat_isolated_acceptance.py"
        patch_file.write_text(
            "import frappe\n\n\ndef execute():\n" +
            ("    frappe.db.sql('CREATE TABLE uat_test_interrupted (id INT)')\n"
             "    raise RuntimeError('Isolated UAT migration failed')\n" if faulty else
             "    frappe.db.sql('CREATE TABLE uat_test_patch (id INT PRIMARY KEY)')\n"
             "    frappe.db.sql('INSERT INTO uat_test_patch (id) VALUES (1)')\n")
        )
        manifest = package / "patches.txt"
        manifest.write_text(manifest.read_text().rstrip() + "\nhaxpower_v1.patches.uat_isolated_acceptance\n")
        self.git("add", "apps/haxpower_v1")
        self.git("commit", "-m", "Isolated UAT migration fixture")
        return self.git("rev-parse", "HEAD", capture=True).strip()

    def make_fixture(self, *, faulty=False):
        # Never switch the running UAT checkout in order to build a candidate.
        temp = self.clone.parent / "fixture"
        self.git("worktree", "add", "--detach", str(temp), self.candidate)
        try:
            with patch.object(self, "clone", temp):
                return self.fixture(faulty=faulty)
        finally:
            self.git("worktree", "remove", str(temp))

    def accept(self, root, candidate):
        self.assert_owner()
        require(root == self.clone and candidate["sha"] in self.targets
                and version(self.clone, candidate["sha"]) == candidate,
                "isolated candidate does not belong to verified event")
        return {"isolated": True, "binding": self.evidence["binding"],
                "candidate": self.candidate, "tested_sha": candidate["sha"]}

    def request(self):
        sample = self.review_probe("sample")
        data = {"key": uuid4().hex, "reason": "UAT version acceptance",
                "lines": [{"sku_id": sample["sku"], "uom": sample["unit"], "location_id": sample["first"],
                           "quantity": "1", "batch": {"mode": "BATCH", "batchNo": f"UAT {uuid4().hex}"}}]}
        return data, self.post("receipt", data)

    def add_catalog_and_attachments(self):
        script = """
import sys
sys.path.insert(0, "/opt/hp-v1")
from demo_initialize import as_account
from demo_site import session
from frappe.utils.file_manager import save_file
from haxpower_v1.catalog.sku import save_brand
from haxpower_v1.catalog.sku_dto import BrandData
with session() as frappe:
    with as_account("catalog"):
        save_brand(BrandData(code="UAT_ACCEPTANCE", display_name="Isolated migration brand"))
        frappe.db.commit()
    for visibility in (0, 1):
        save_file(f"uat-acceptance-{visibility}.txt", f"isolated attachment {visibility}".encode(),
                  "User", "Administrator", is_private=visibility)
    frappe.db.commit()
"""
        self.project.command((*self.project.compose, "exec", "-T", "bench",
                              "/bench/work/frappe-bench/env/bin/python", "-c", script), capture=True)

    def plan_apply(self, manager, candidate):
        plan = manager.plan(candidate)
        return manager.apply(plan["id"], plan["confirm"])

    def verify_rollback(self, manager, identity, *, active=False):
        plan = manager.recover_plan(identity)
        started = time.monotonic()
        result = manager.recover(identity, plan["confirm"], save_current=active)
        require(result["stage"] == "ROLLED_BACK", "real recovery did not complete")
        return round(time.monotonic() - started, 2)

    def refused(self, action, description):
        try:
            action()
        except (OSError, ValueError):
            return
        raise ValueError(f"expected refusal: {description}")

    def stopped_or_changed(self, manager):
        plan = manager.plan(self.candidate)
        self.refused(lambda: manager.apply(plan["id"], "wrong"), "wrong plan approval")
        with manager.locked():
            self.refused(lambda: manager.apply(plan["id"], plan["confirm"]), "competing operation lock")
        self.cli("stop")
        self.refused(lambda: manager.apply(plan["id"], plan["confirm"]), "plan service state changed")
        require(manager.status()["transition"] is None, "a rejected plan created a pending transition")
        self.cli("start")

    def hold_queue(self, manager):
        plan = manager.plan(self.candidate)
        key = f"rq:deferred:uat-acceptance-{uuid4().hex}"
        # This member is confined to a test registry and has no runnable job.
        self.project.dc("exec", "-T", "redis-queue", "redis-cli", "ZADD", key, "1", "fixture")
        try:
            self.refused(lambda: manager.apply(plan["id"], plan["confirm"]), "unfinished queue")
            require(manager.status()["transition"]["stage"] == "BLOCKED", "unfinished queue was not durably fenced")
            self.cli("start", fail=True)
        finally:
            self.project.dc("exec", "-T", "redis-queue", "redis-cli", "DEL", key)
        return self.verify_rollback(manager, plan["id"])

    def hold_database_session(self, manager):
        plan = manager.plan(self.candidate)
        script = """
import sys
sys.path.insert(0, "/opt/hp-v1")
from demo_site import session
with session() as frappe:
    frappe.db.sql("SELECT CONNECTION_ID()")
    print("connected", flush=True)
    sys.stdin.read(1)
"""
        command = (*self.project.compose, "exec", "-T", "bench", "/bench/work/frappe-bench/env/bin/python", "-c", script)
        with subprocess.Popen(command, env=self.project.environment, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) as session:
            try:
                require(session.stdout.readline() == "connected\n", "isolated database session did not open")
                self.refused(lambda: manager.apply(plan["id"], plan["confirm"]), "other live database session")
                record = manager.store.record(plan["id"])
                require(record["phase"] == "BLOCKED" and record["snapshot"] is None
                        and record["intent"] == "fence", "migration did not reject the live database session")
            finally:
                session.stdin.close()
                session.wait(timeout=20)
        return self.verify_rollback(manager, plan["id"])

    def terminate_at(self, manager, candidate, phase, *, intent=None):
        plan = manager.plan(candidate)
        step = manager.store.step

        def after_stage(record, actual, **updates):
            step(record, actual, **updates)
            if actual == phase and updates.get("intent") == intent:
                os._exit(82)

        def child():
            with patch.object(manager.store, "step", after_stage):
                manager.apply(plan["id"], plan["confirm"])

        task = multiprocessing.get_context("fork").Process(target=child)
        task.start()
        task.join(600)
        if task.is_alive():
            task.kill()
            task.join()
        require(task.exitcode == 82, f"real transition did not terminate in {phase}")
        self.cli("start", fail=True)
        return self.verify_rollback(manager, plan["id"])

    def transport_loss(self, manager, candidate):
        plan = manager.plan(candidate)
        command = Project.command

        def disconnected(project, args, **options):
            # Only the fixture process points to an absent local endpoint.
            # The controller has no transport or fault options.
            socket = f"unix://{self.clone.parent}/unavailable-docker.sock"
            return command(project, ("docker", "--host", socket, *args[3:]), **options)

        mount = Runtime.prepare_source_mounts

        def unplug(runtime):
            with patch.object(Project, "command", disconnected):
                mount(runtime)

        with patch.object(Runtime, "prepare_source_mounts", unplug):
            self.refused(lambda: manager.apply(plan["id"], plan["confirm"]), "Docker connection interrupted")
        require(manager.status()["transition"]["stage"] == "BLOCKED", "connection failure did not keep the durable fence")
        self.cli("start", fail=True)
        return self.verify_rollback(manager, plan["id"])

    def interrupt_restore(self, manager, identity):
        plan = manager.recover_plan(identity)
        guest = Runtime.guest

        def after_restore(runtime, action, *args, **kwargs):
            result = guest(runtime, action, *args, **kwargs)
            if action == "restore":
                os._exit(83)
            return result

        def child():
            with patch.object(Runtime, "guest", after_restore):
                manager.recover(identity, plan["confirm"], save_current=False)

        task = multiprocessing.get_context("fork").Process(target=child)
        task.start()
        task.join(600)
        if task.is_alive():
            task.kill()
            task.join()
        require(task.exitcode == 83, "rollback did not reach real restore interruption")
        require(manager.status()["status"] == "BLOCKED", "interrupted native rollback was not fenced")
        self.cli("start", fail=True)

    def verify_fixture(self):
        script = """
import json, sys
sys.path.insert(0, "/opt/hp-v1")
from demo_site import session
with session() as frappe:
    executed = frappe.db.exists("Patch Log", {"patch": "haxpower_v1.patches.uat_isolated_acceptance", "skipped": 0})
    exists = frappe.db.exists("DocType", "HP V1 UAT Sample")
    patch_rows = frappe.db.sql("SELECT COUNT(*) FROM uat_test_patch WHERE id = 1")[0][0]
    print(json.dumps([bool(executed), bool(exists), patch_rows]))
"""
        command = (*self.project.compose, "exec", "-T", "bench", "/bench/work/frappe-bench/env/bin/python", "-c", script)
        require(json.loads(self.project.command(command, capture=True)) == [True, True, 1],
                "isolated DocType schema or native patch execution differs")

    @contextmanager
    def unrelated_resources(self):
        prefix = f"hp-uat-witness-{uuid4().hex}"
        label = "org.haxpower.v1.uat-witness"
        names = [("network", prefix + "-net"), ("volume", prefix + "-vol"), ("container", prefix + "-redis")]
        options = ("--label", f"{label}={prefix}", "--label", f"com.docker.compose.project={prefix}")
        created = []

        def inspect(kind, name):
            item, = json.loads(self.project.run(kind, "inspect", name, capture=True))
            labels = item["Config"]["Labels"] if kind == "container" else item["Labels"]
            require(labels.get(label) == prefix, "foreign isolated witness")
            return item

        try:
            for kind, name in names:
                if kind == "container":
                    self.project.run("create", "--name", name, *options, "--network", names[0][1],
                                     "--mount", f"type=volume,src={names[1][1]},dst=/data",
                                     self.project.lock["images"]["redis"], capture=True)
                else:
                    self.project.run(kind, "create", *options, name, capture=True)
                created.append((kind, name))
            before = [inspect(*item) for item in created]
            yield
            require(before == [inspect(*item) for item in created], "another Compose project changed during conversion")
        finally:
            for kind, name in reversed(created):
                inspect(kind, name)
                self.project.run(kind, "rm", name, capture=True)

    def test(self):
        with self.isolated():
            original = self.initialize()
            started = time.monotonic()
            life = self.runtime()
            baseline = life.check_backup(original, original["baseline"], kind="BASELINE")
            baseline_checksum = checksum(baseline)
            self.cli("backup")
            historical = {path.name: checksum(path / "site.tar") for path in life.backups.iterdir()}
            first = self.request()
            self.add_catalog_and_attachments()
            self.http_checks(original)
            facts = self.facts()
            good, bad = self.make_fixture(), self.make_fixture(faulty=True)
            self.targets = {self.candidate, good, bad}
            binary = install(self.clone, self.state, self.candidate)
            self.command(sys.executable, "-I", str(binary), "--version")
            self.command(sys.executable, "-I", str(binary), "plan", "--target", self.candidate, expected=1)
            manager = controller.Controller(start=True)
            with self.unrelated_resources(), patch.object(controller, "admit", self.accept):
                self.stopped_or_changed(manager)
                queue_recovery = self.hold_queue(manager)
                session_recovery = self.hold_database_session(manager)
                adopted = self.plan_apply(manager, self.candidate)
                require(adopted["stage"] == "COMPLETED" and self.facts() == facts
                        and self.post("receipt", first[0]) == first[1], "legacy adoption changed business history")
                state = read(life.journal)
                self.http_checks(state)
                write(self.out / "uat-upgrade-progress.json", {
                    "context": self.evidence["context"], "binding": self.evidence["binding"],
                    "T01": "verified", "backup_bytes": adopted["backup"]["bytes"],
                    "checkpoint_bytes": adopted["checkpoint"]["bytes"], "timing": adopted["timing"],
                })
                self.cli("reset", "--confirm", self.project.site, fail=True)
                self.cli("restore-checkpoint", "--confirm", self.project.site)
                require(self.facts() == facts, "target checkpoint restore differs")
                second = self.request()
                accepted = self.facts()

                failed = manager.plan(bad)
                try:
                    manager.apply(failed["id"], failed["confirm"])
                except ValueError:
                    require(manager.status()["transition"]["stage"] == "BLOCKED"
                            and manager.status()["transition"]["intent"] == "deploy-app-and-migrate", "wrong fault stage")
                else:
                    raise ValueError("failing native patch did not block")
                self.cli("start", fail=True)
                self.interrupt_restore(manager, failed["id"])
                recover_failed = self.verify_rollback(manager, failed["id"])
                require(self.facts() == accepted and self.post("receipt", second[0]) == second[1],
                        "native patch rollback did not restore business history")

                backup_recovery = self.terminate_at(manager, good, "BACKUP_VERIFIED", intent="switch-source")
                switched_recovery = self.terminate_at(manager, good, "SOURCE_SWITCHED")
                transport_recovery = self.transport_loss(manager, good)
                journal_recovery = self.terminate_at(manager, good, "COMMITTING", intent="publish-workspace-registry")
                require(self.facts() == accepted, "interruption recovery lost factual state")

                migrated = self.plan_apply(manager, good)
                require(migrated["stage"] == "COMPLETED" and self.facts()["versions"]["haxpower_v1"] == "0.23.91"
                        and self.post("receipt", second[0]) == second[1], "version or request replay after migration differs")
                self.verify_fixture()
                self.http_checks(read(life.journal))
                before_snapshot = set(life.backups.iterdir())
                self.cli("backup")
                current_snapshot, = set(life.backups.iterdir()) - before_snapshot
                checkpoint_facts = self.facts()
                self.request()
                self.cli("restore", "--backup-id", current_snapshot.name, "--confirm", self.project.site)
                require(self.facts() == checkpoint_facts, "current-version SNAPSHOT recovery lost factual state")
                self.request()
                proactive = self.verify_rollback(manager, migrated["id"], active=True)
                require(self.facts() == accepted and checksum(baseline) == baseline_checksum,
                        "active rollback or original baseline differs")
                require(all(checksum(life.backups / key / "site.tar") == value for key, value in historical.items()),
                        "historical archives changed")
                evidence = {"context": self.evidence["context"], "binding": self.evidence["binding"], "old": LEGACY,
                            "candidate": self.candidate, "fixture": good, "fault_fixture": bad,
                            "T01": "verified", "T02": "verified", "T03": "identity/lock refusal, live DB session, queue, patch, backup, source switch, connection and journal interruption",
                            "T04": "continuous transitions and active rollback verified",
                            "backup_bytes": adopted["backup"]["bytes"], "checkpoint_bytes": migrated["checkpoint"]["bytes"],
                            "write_fence_seconds": {name: result["timing"]["write_fence_seconds"]
                                                    for name, result in (("adoption", adopted), ("schema", migrated))},
                            "controller_package_bytes": binary.stat().st_size,
                            "rollback_seconds": {"queue": queue_recovery, "session": session_recovery, "backup": backup_recovery,
                                                 "switched": switched_recovery, "patch": recover_failed,
                                                 "connection": transport_recovery, "journal": journal_recovery, "active": proactive},
                            "elapsed_seconds": round(time.monotonic() - started, 2)}
                write(self.out / "uat-upgrade.json", evidence)

    def cleanup(self):
        if not self.marker.exists():
            return
        with self.isolated():
            self.assert_owner()
            life = self.runtime()
            if any(life.resources()):
                life.project.dc("--profile", "*", "down", "--volumes")
                require(not any(life.resources()), "owned transition resources remain")


if __name__ == "__main__":
    driver = UpgradeSuite()
    {"test": driver.test, "cleanup": driver.cleanup}[sys.argv[1]]()
