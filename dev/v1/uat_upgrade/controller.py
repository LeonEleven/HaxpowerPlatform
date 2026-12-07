"""Coordinate deployment and recovery across Git, the host, Docker and MariaDB."""

from contextlib import contextmanager, redirect_stdout
from datetime import datetime, timezone
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import time
from uuid import uuid4

import workspace as ws
from demo import BASE, RUNTIME
from .admission import admit
from .contract import compatible, version
from .runtime import Runtime, remove_pending
from .state import Store, fsync_directory, identifier


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def account_hash(runtime, state):
    path = runtime.account_file(state)
    ws.private(ws.canonical(path).lstat(), 0o600)
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def clean_checkout():
    sha = ws.identify(ws.DEMO)
    state = ws.worktrees().get(str(ws.DEMO), {})
    ws.require("detached" in state and state.get("HEAD") == sha, "UAT checkout is not detached")
    ws.require(not ws.output(ws.DEMO, "status", "--porcelain=v1", "--untracked-files=all"),
               "UAT checkout contains local changes")
    for path in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "sequencer"):
        git_path = ws.output(ws.DEMO, "rev-parse", "--path-format=absolute", "--git-path", path)
        ws.require(not ws.present(Path(git_path)), "incomplete Git operation in UAT checkout")
    return sha


def switch(runtime, candidate, source, target):
    current = clean_checkout()
    ws.require(current in {source["sha"], target["sha"]} and runtime.version() ==
               (source["host"] if current == source["sha"] else target["host"]), "unexpected actual checkout source")
    if current != candidate["sha"]:
        ws.git(ws.DEMO, "-c", "submodule.recurse=false", "switch", "--detach", "--no-guess", candidate["sha"])
    ws.require(clean_checkout() == candidate["sha"] and runtime.version() == candidate["host"],
               "UAT checked-out source is not the authorized candidate")
    runtime.project.config()


class Controller:
    def __init__(self, *, start=False):
        self.store = Store(ws.STATE / "uat", create=start)

    @contextmanager
    def locked(self):
        # Shared lock order with the workspace manager and ordinary DEMO:
        # transition -> workspace registry -> host operation -> site operation.
        with self.store.lock() as transition, ws.locked() as registry:
            location = ws.DEMO / "dev/v1/.runtime" / ws.PROJECT
            ws.private(ws.canonical(location).lstat(), 0o700, directory=True)
            path = location / "operation.lock"
            fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            with os.fdopen(fd, "r+") as operation:
                ws.private(os.fstat(operation.fileno()), 0o600)
                fcntl.flock(operation, fcntl.LOCK_EX | fcntl.LOCK_NB)
                clean_checkout()
                yield Runtime((transition, operation.fileno())), registry

    def status(self):
        pointer = self.store.pointer()
        identity = pointer["pending"] or pointer["latest"]
        record = self.store.record(identity) if identity else None
        with ws.locked(read_only=True) as registry:
            deployed = ws.registry(registry)["demo"]
            head = ws.identify(ws.DEMO)
        return {"registered": deployed["sha"], "actual": head, "transition": self.summary(record),
                "status": "BLOCKED" if pointer["pending"] else ("REGISTERED" if head == deployed["sha"] else "MISMATCH")}

    @staticmethod
    def summary(record):
        if not record:
            return None
        return {"id": record["id"], "stage": record["phase"], "intent": record["intent"],
                "source": record["source"]["sha"], "target": record["target"]["sha"],
                "backup": record["snapshot"], "checkpoint": record["checkpoint"], "failure": record["failure"],
                "site": record["environment"]["owner"]["site"], "restore": record["restore"]}

    def inspect(self, runtime, registry):
        data = ws.registry(registry)
        ws.require(not ws.present(runtime.pending), "a DEMO operation is pending")
        ws.pinned(data)
        state = ws.private_json(runtime.journal)
        runtime.verify_state(state)
        ws.require(state["phase"] == "READY", "UAT must be READY before conversion")
        baseline = runtime.check_recovery_basis(state)
        runtime.project.config()
        running = runtime.running()
        ws.require(running in (set(), set(BASE), set(BASE) | set(RUNTIME)), "partial UAT service state")
        containers, persisted = runtime.resources()
        ws.require(len(persisted) == 6, "incomplete UAT persistent resources")
        volume_ids = {}
        for name in sorted(persisted):
            kind = "volume" if name.endswith(("-data",)) else "network"
            item, = json.loads(runtime.project.run(kind, "inspect", name, capture=True))
            volume_ids[name] = item["Id"] if kind == "network" else [item["Mountpoint"], item["CreatedAt"]]
        return state, {
            "registered": data["demo"], "owner": state["owner"], "generation": state["generation"],
            "baseline": state["baseline"], "baseline_sha256": runtime_digest(baseline),
            "baseline_bytes": baseline.stat().st_size, "resources": volume_ids, "running": sorted(running),
        }

    def plan(self, target_sha):
        with self.locked() as (runtime, registry):
            pointer = self.store.pointer()
            ws.require(pointer["pending"] is None, "recover the outstanding UAT transition first")
            _, environment = self.inspect(runtime, registry)
            root = ws.DEMO
            source = version(root, environment["registered"]["sha"])
            ws.require(source["host"] == environment["registered"]["source"], "source fingerprint differs from Git")
            target = version(root, target_sha)
            compatible(root, source, target)
            evidence = admit(root, target)
            binding = digest({"source": source, "target": target, "environment": environment, "evidence": evidence})
            result = self.store.new(source=source, target=target, binding=binding, environment=environment,
                                    evidence=evidence, previous=pointer["latest"], restore="current upgrade only")
            return dict(self.summary(result), confirm=self.confirmation(result, "apply"), binding=binding)

    @staticmethod
    def confirmation(record, action):
        target = record["target" if action == "apply" else "source"]["sha"]
        return f"{action}:{record['id']}:{target}"

    def marker(self, runtime, record):
        content = {"id": record["id"], "action": "uat-upgrade"}
        if ws.present(runtime.pending):
            ws.require(ws.private_json(runtime.pending) == content, "unrelated DEMO transition pending")
        else:
            ws.save(runtime.pending, content)

    def pin_objects(self, record):
        for kind in ("source", "target"):
            sha = record[kind]["sha"]
            ref = f"refs/haxpower/uat/{identifier(record['id'])}-{kind}"
            ws.git(ws.DEMO, "update-ref", "--no-deref", ref, sha, "0" * 40)

    def replace_registration(self, path, record, candidate):
        data = ws.registry(path)
        allowed = [dict(record["environment"]["registered"], sha=item["sha"], source=item["host"])
                   for item in (record["source"], record["target"])]
        ws.require(data["demo"] in allowed, "UAT registry refers to an unrelated deployment")
        data["demo"] = dict(data["demo"], sha=candidate["sha"], source=candidate["host"])
        ws.save(path, data)

    def freeze(self, runtime, record, candidate):
        runtime.quiet_start_base()
        runtime.freeze()
        return runtime.guest("inspect", record, candidate)

    def apply(self, identity, confirm):
        with self.locked() as (runtime, registry):
            record = self.store.record(identity)
            pointer = self.store.pointer()
            ws.require(record["phase"] == "PLANNED" and pointer == {
                "schema": 1, "pending": None, "latest": record["previous"],
            }, "plan is no longer applicable")
            ws.require(confirm == self.confirmation(record, "apply"), "explicit plan and target confirmation required")
            state, environment = self.inspect(runtime, registry)
            source, target = record["source"], record["target"]
            ws.require(environment == record["environment"] and source == version(ws.DEMO, source["sha"])
                       and target == version(ws.DEMO, target["sha"]), "plan environment or candidate changed")
            compatible(ws.DEMO, source, target)
            evidence = admit(ws.DEMO, target)
            ws.require(evidence == record["evidence"] and record["binding"] == digest(
                {"source": source, "target": target, "environment": environment, "evidence": evidence}),
                "plan engineering evidence changed")
            self.pin_objects(record)
            original = {"host": state, "accounts": account_hash(runtime, state), "site": None, "facts": None}
            self.store.step(record, "QUIESCING", intent="fence", active_since=now(), confirmation=confirm,
                            original=original)
            self.store.point(pending=identity, latest=pointer["latest"])
            try:
                self.marker(runtime, record)
                started = time.monotonic()
                before = self.freeze(runtime, record, source)
                ws.require(before["journal"]["phase"] == "READY", "site was not READY before conversion")
                original.update(site=before["journal"], facts=before["facts"], metadata=before["metadata"])
                self.store.step(record, "QUIESCING", intent="pre-upgrade-snapshot", original=original)
                runtime.clearance(max(environment["baseline_bytes"] * 8, 128 * 1024 * 1024))
                ws.save(runtime.journal, dict(state, phase="BACKING_UP"))
                runtime.guest("fence", record, source)
                snapshot = runtime.normal_snapshot(dict(state, phase="BACKING_UP"), uuid4().hex)
                backed_up = runtime.guest("inspect", record, source)
                self.compare(before, backed_up, backup=True)
                self.store.step(record, "BACKUP_VERIFIED", snapshot=snapshot)
                self.store.step(record, "BACKUP_VERIFIED", intent="switch-source")
                switch(runtime, target, source, target)
                self.store.step(record, "SOURCE_SWITCHED")
                self.store.step(record, "MIGRATING", intent="deploy-app-and-migrate")
                runtime.prepare_source_mounts()
                runtime.guest("migrate", record, target)
                runtime.verify_empty_queue()
                self.store.step(record, "VALIDATING", intent="compare-business-facts")
                projection = backed_up["facts"]["columns"]
                migrated = runtime.guest("inspect", record, target, projection=projection)
                self.compare(backed_up, migrated)
                target_state = dict(state, source=target["host"],
                                    baseline_source=state.get("baseline_source", state["source"]),
                                    checkpoint=uuid4().hex, phase="BACKING_UP")
                links = {"id": identity, "source": source["sha"], "target": target["sha"],
                         "site_source": target["site"], "snapshot": snapshot["id"],
                         "facts": digest(migrated["facts"])}
                target_state["conversion"] = links
                self.store.step(record, "VALIDATING", intent="checkpoint")
                with redirect_stdout(io.StringIO()):
                    runtime.make_backup(target_state, target_state["checkpoint"], "VERSION_CHECKPOINT", conversion=links)
                checkpoint = metadata(runtime.check_backup(target_state, target_state["checkpoint"], kind="VERSION_CHECKPOINT"))
                runtime.check_recovery_basis(target_state)
                self.compare(migrated, runtime.guest("inspect", record, target, projection=projection), backup=True)
                self.store.step(record, "COMMITTING", checkpoint=checkpoint)
                self.publish(runtime, registry, record, target, target_state,
                             dict(migrated["journal"], phase="READY"), rolled_back=False)
                print(json.dumps({"elapsed_seconds": round(time.monotonic() - started, 2),
                                  "backup_bytes": snapshot["bytes"], "checkpoint_bytes": checkpoint["bytes"]}))
            except BaseException as error:
                self.block(runtime, record, error)
                raise
            return self.summary(record)

    @staticmethod
    def compare(before, after, *, backup=False):
        ws.require(before["facts"] == after["facts"], "UAT business facts differ")
        old, new = before["metadata"], after["metadata"]
        key = "config_without_backup_key" if backup else "config"
        ws.require(old[key] == new[key] and old["assets"] == new["assets"],
                   "UAT site configuration or deployed assets differ")

    def publish(self, runtime, registry, record, candidate, host, site, *, rolled_back):
        ws.require(account_hash(runtime, host) == record["original"]["accounts"], "UAT credentials changed")
        ws.require(not set(RUNTIME) & runtime.running(), "UAT runtime appeared before version publication")
        self.store.step(record, "COMMITTING", intent="publish-site-journal")
        runtime.guest("publish", record, candidate, journal=site)
        self.store.step(record, "COMMITTING", intent="publish-host-journal")
        ready = dict(host, phase="READY")
        ws.save(runtime.journal, ready)
        self.store.step(record, "COMMITTING", intent="publish-workspace-registry")
        self.replace_registration(registry, record, candidate)
        self.store.step(record, "COMMITTING", intent="verify-registered-version")
        ws.require(ws.registry(registry)["demo"] == ws.journal_identity(candidate["sha"])
                   and clean_checkout() == candidate["sha"] and runtime.version() == candidate["host"],
                   "published UAT identities differ")
        runtime.site("check", payload={"generation": host["generation"]})
        self.store.step(record, "COMMITTING", intent="internal-runtime-smoke")
        runtime.guest("smoke", record, candidate)
        runtime.guest("clear", record, candidate)
        self.store.step(record, "OPENING", intent="restore-service-state")
        self.restore_services(runtime, ready, record["environment"]["running"])
        self.store.step(record, "ROLLED_BACK" if rolled_back else "COMPLETED", failure=None)
        remove_pending(runtime.pending)
        self.store.point(pending=None, latest=record["previous"] if rolled_back else record["id"])

    def restore_services(self, runtime, state, previous):
        if set(RUNTIME) <= set(previous):
            with redirect_stdout(io.StringIO()):
                runtime.start(state)
        elif not previous:
            runtime.project.dc("--profile", "*", "stop")
        ws.require(runtime.running() == set(previous), "UAT service state differs after publication")

    def block(self, runtime, record, error):
        intent = record["intent"]
        self.store.step(record, "BLOCKED", intent=intent,
                        failure={"stage": record["phase"], "category": type(error).__name__, "time": now()})
        try:
            self.marker(runtime, record)
            runtime.resources()
            runtime.stop_runtime()
        except (OSError, ValueError):
            pass

    def recover_plan(self, identity):
        record = self.store.record(identity)
        pointer = self.store.pointer()
        ws.require(pointer["pending"] == identity or pointer["pending"] is None and pointer["latest"] == identity,
                   "recovery only supports the active or latest successful transition")
        return dict(self.summary(record), confirm=self.confirmation(record, "rollback"),
                    data_loss="Restores the old snapshot; later transactions are retained only in the displaced snapshot.",
                    earliest_restore=record["active_since"])

    def recover(self, identity, confirm, *, save_current):
        with self.locked() as (runtime, registry):
            self.recover_plan(identity)
            record = self.store.record(identity)
            pointer = self.store.pointer()
            ws.require(confirm == self.confirmation(record, "rollback"), "explicit transition rollback confirmation required")
            source, target = record["source"], record["target"]
            current = clean_checkout()
            ws.require(current in {source["sha"], target["sha"]} and runtime.version() ==
                       (source["host"] if current == source["sha"] else target["host"]), "unrelated source in recovery")
            runtime.project.config()
            runtime.resources()
            proactive = pointer["pending"] is None
            must_save = proactive or "ROLLBACK_SAVING" in record["completed"] and record["displaced"] is None
            ws.require(not must_save or save_current, "confirm backup and loss of later live records with --save-current")
            ws.require(record["original"], "missing pre-conversion state")
            ws.require(source == version(ws.DEMO, source["sha"]) and target == version(ws.DEMO, target["sha"]),
                       "verified recovery Git identities are unavailable")
            if record["snapshot"] is not None:
                archive = runtime.verify_archive(record["original"]["host"], record["snapshot"], kind="SNAPSHOT")
            else:
                archive = None
                ws.require(current == source["sha"] and "SOURCE_SWITCHED" not in record["completed"]
                           and record["intent"] != "switch-source", "no verified old backup for switched source")
            if proactive:
                state, environment = self.inspect(runtime, registry)
                ws.require(environment["generation"] == record["environment"]["generation"] and current == target["sha"],
                           "current deployment no longer matches the latest conversion")
                runtime.check_recovery_basis(state)
                self.store.step(record, "ROLLBACK_SAVING")
                self.store.point(pending=identity, latest=identity)
            try:
                self.marker(runtime, record)
                runtime.quiet_start_base()
                runtime.freeze()
                # A killed docker exec client may leave guest children running.
                # Restart only the verified disposable Bench service, retaining volumes.
                runtime.prepare_source_mounts()
                if must_save:
                    state = ws.private_json(runtime.journal)
                    runtime.guest("inspect", record, target)
                    runtime.guest("fence", record, target)
                    runtime.clearance(max(record["environment"]["baseline_bytes"] * 8, 128 * 1024 * 1024))
                    displaced = runtime.normal_snapshot(dict(state, phase="BACKING_UP"), uuid4().hex)
                    self.store.step(record, "ROLLBACK_SAVING", displaced=displaced)
                self.store.step(record, "ROLLING_BACK", intent="restore-source")
                if current == target["sha"]:
                    runtime.guest("fence", record, target)
                switch(runtime, source, source, target)
                runtime.prepare_source_mounts()
                state = record["original"]["host"]
                runtime.guest("fence", record, source)
                if archive is not None:
                    self.store.step(record, "ROLLING_BACK", intent="restore-database-files-and-config")
                    runtime.guest("rollback-source", record, source)
                    runtime.clear_redis()
                    with archive.open("rb") as incoming:
                        runtime.site("restore", incoming=incoming)
                restored = runtime.guest("inspect", record, source)
                if record["original"]["facts"] is not None:
                    expected = {"facts": record["original"]["facts"], "metadata": record["original"]["metadata"]}
                    self.compare(expected, restored, backup=True)
                original_site = record["original"]["site"] or dict(restored["journal"], phase="READY")
                runtime.verify_empty_queue()
                self.publish(runtime, registry, record, source, state, original_site, rolled_back=True)
            except BaseException as error:
                self.block(runtime, record, error)
                raise
            return self.summary(record)


def runtime_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def metadata(path):
    from .runtime import verify_archive

    verify_archive(path)
    return {"id": path.parent.name, "sha256": runtime_digest(path), "bytes": path.stat().st_size}
