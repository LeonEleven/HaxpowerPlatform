"""Offline safety tests for production admission and durable coordinator state."""

from contextlib import nullcontext
from copy import deepcopy
import gzip
from io import BytesIO
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

CI = Path(__file__).resolve().parents[1]
ROOT = CI.parents[1]
sys.path[:0] = [str(CI), str(ROOT / "dev/v1")]

import workspace
from uat_upgrade import admission
from uat_upgrade.contract import LEGACY, fingerprints
from uat_upgrade import controller
from uat_upgrade.controller import Controller
from uat_upgrade.runtime import verify_archive
from uat_upgrade.state import Store


def receipt():
    candidate = "a" * 40
    tree = "b" * 40
    binding = "c" * 64
    context = dict(schema=1, event="push", repository=workspace.REPOSITORY, tree=tree,
                   head=candidate, candidate=candidate, run_id="100", run_attempt="1")
    common = {"risk": "L3", "binding": binding, "candidate": candidate}
    outputs = {f"{suite}_{key}": common[key] for suite in ("install", "scale", "demo")
               for key in ("candidate", "binding")}
    return dict(kind="baseline", risk="L3", context=context, candidate=candidate, binding=binding, result="success",
                needs={name: {"result": "success", "outputs": outputs if name == "full" else common}
                       for name in ("classify", "lightweight", "full")})


class UatContracts(unittest.TestCase):
    def test_exact_deployed_fingerprints_reproduced_from_git(self):
        self.assertEqual(fingerprints(ROOT, LEGACY), (
            "04940cde7810606800b462d1504c87e54a80df48b3359eba61bd6d6eddf3c7ec",
            "5c7e1067e231a68ad230c291c640755fc2003652928b9af3e2f194f0b799404e",
        ))

    def test_receipt_rejects_wrong_attempt_candidate_and_full_receipt(self):
        run = {"id": 100, "run_attempt": 1}
        data = receipt()
        args = (run, "push", "a" * 40, "b" * 40)
        self.assertEqual(admission.verify_receipt(data, *args), "v1-baseline-result")
        for field, wrong in (("run_attempt", "2"), ("run_id", "101"), ("event", "workflow_dispatch"),
                             ("candidate", "d" * 40), ("tree", "e" * 40), ("repository", "another/repo")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                mutate = deepcopy(data)
                mutate["context"][field] = wrong
                admission.verify_receipt(mutate, *args)
        data["needs"]["full"]["outputs"]["demo_binding"] = "d" * 64
        with self.assertRaises(ValueError):
            admission.verify_receipt(data, *args)

    def test_unknown_transition_and_duplicate_or_invalid_state(self):
        with TemporaryDirectory() as parent:
            store = Store(Path(parent) / "uat", create=True)
            plan = store.new()
            store.step(plan, "QUIESCING", intent="fence")
            store.point(pending=plan["id"], latest=None)
            self.assertEqual(store.record(plan["id"])["intent"], "fence")
            with store.lock(), self.assertRaises(BlockingIOError), store.lock():
                self.fail("acquired a competing lock")
            with self.assertRaises(ValueError):
                store.record("../private")
            store.active.write_text('{"schema":1,"schema":1,"pending":null,"latest":null}')
            with self.assertRaises(ValueError):
                store.pointer()

    def test_partially_opened_committed_target_requires_displaced_snapshot(self):
        state = {"target": {"sha": "a" * 40}, "displaced": None, "completed": ["VERSION_COMMITTED"]}
        self.assertTrue(Controller.preserve_current(state, "a" * 40, False))
        self.assertFalse(Controller.preserve_current(state, "b" * 40, False))
        self.assertTrue(Controller.preserve_current(state, "b" * 40, True))
        self.assertFalse(Controller.preserve_current(dict(state, displaced={"id": "saved"}), "a" * 40, True))

    def test_framework_setup_derivation_is_bound_to_migration(self):
        before = {
            "facts": {"documents": "stable"},
            "metadata": {"config": "stable", "assets": "stable",
                         "setup": {"apps": {"frappe": 0, "erpnext": 0}, "modified": "2026-12-07T08:00:00"}},
        }
        after = deepcopy(before)
        after["metadata"]["setup"] = {"apps": {"frappe": 1, "erpnext": 1}, "modified": "2026-12-07T08:00:01"}
        Controller.compare(before, after, migration=True)
        with self.assertRaisesRegex(ValueError, "setup completion"):
            Controller.compare(before, after)
        after["facts"]["documents"] = "different"
        with self.assertRaisesRegex(ValueError, "business facts differ"):
            Controller.compare(before, after, migration=True)

    def test_native_dump_integrity_and_archive_paths(self):
        def fixture(path, sql, *, additional=None):
            with tarfile.open(path, "w") as archive:
                for name in ("public/files", "private/files", "private/haxpower_v1"):
                    info = tarfile.TarInfo(name)
                    info.type = tarfile.DIRTYPE
                    archive.addfile(info)
                files = {"facts.json": b"{}", "site-config.json": b"{}", "site.sql.gz": gzip.compress(sql)}
                if additional:
                    files[additional] = b"invalid path"
                for name, data in files.items():
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    archive.addfile(info, BytesIO(data))

        with TemporaryDirectory() as parent:
            path = Path(parent) / "site.tar"
            sql = b"-- begin frappe metadata\nCREATE TABLE `__Auth` (name char(20));"
            fixture(path, sql)
            verify_archive(path)
            for content, name in ((sql, "private/files/../../wrong"), (sql, "unexpected"),
                                  (b"-- Partial Backup\n" + sql, None), (b"-- Missing table\n", None)):
                fixture(path, content, additional=name)
                with self.assertRaises(ValueError):
                    verify_archive(path)

    def test_transition_failures_keep_the_fence_and_never_auto_restore(self):
        cases = (
            ("freeze", "fence"),
            ("backup", "pre-upgrade-snapshot"),
            ("deploy", "deploy-app-and-migrate"),
            ("facts", "compare-business-facts"),
            ("checkpoint", "checkpoint"),
            ("site-journal", "publish-site-journal"),
            ("registry", "publish-workspace-registry"),
            ("smoke", "internal-runtime-smoke"),
        )
        for fault, intent in cases:
            with self.subTest(fault=fault), TemporaryDirectory() as directory:
                self.check_blocked_transition(Path(directory), fault, intent)

    def check_blocked_transition(self, directory, fault, intent):
        manager = object.__new__(Controller)
        manager.store = Store(directory / "uat", create=True)
        life = Mock()
        life.pending, life.journal = directory / "pending.json", directory / "demo.json"
        source, target = {"sha": "a" * 40, "host": "c" * 64}, {"sha": "b" * 40, "host": "d" * 64, "site": "e" * 64}
        original = {"baseline": "e" * 32, "source": source["host"]}
        environment = {"baseline_bytes": 1}
        proof = {"risk": "L3"}
        plan = dict(source=source, target=target, environment=environment, evidence=proof)
        record = manager.store.new(**plan, binding=controller.digest(plan), previous=None)
        facts = {"files": {}, "columns": {}, "demo": {}}
        initial = {"journal": {"phase": "READY"}, "metadata": {"config": "one", "assets": "assets",
                                                              "config_without_backup_key": "one", "setup": {"apps": {"frappe": 1, "erpnext": 1}, "modified": "2026-12-07T00:00:00"}},
                   "database_bytes": 1, "facts": facts}
        inspection_count = 0

        def failure(*_args, **_options):
            raise ValueError("isolated stage fault")

        def guest(action, *_args, **_options):
            nonlocal inspection_count
            if action == "migrate" and fault == "deploy":
                failure()
            if action == "inspect":
                inspection_count += 1
                if fault == "facts" and inspection_count == 2:
                    return dict(initial, facts=dict(facts, unexpected=1))
                return initial
            return {}

        def publication(_runtime, _registry, current, *_args, **_options):
            stage = {"site-journal": "publish-site-journal", "registry": "publish-workspace-registry",
                     "smoke": "internal-runtime-smoke"}[fault]
            manager.store.step(current, "COMMITTING", intent=stage)
            failure()

        life.guest.side_effect = guest
        life.archive.return_value = {"id": uuid4().hex, "sha256": "f" * 64, "bytes": 1}
        if fault == "backup":
            life.archive.side_effect = failure
        if fault == "checkpoint":
            life.make_backup.side_effect = failure

        with patch.multiple(manager, locked=lambda: nullcontext((life, directory / "registry.json")),
                            inspect=lambda *_: (original, environment), pin_objects=lambda *_: None,
                            freeze=(lambda *_: failure()) if fault == "freeze" else lambda *_: initial,
                            guard_persistence=lambda *_: None, publish=publication), patch.multiple(
                                controller, version=lambda _root, sha: source if sha == source["sha"] else target,
                                compatible=lambda *_: None, admit=lambda *_: proof, account_hash=lambda *_: "hash",
                                switch=lambda *_: None, metadata=lambda _: {"id": "f" * 32},
                            ):
            with self.assertRaises(ValueError):
                manager.apply(record["id"], manager.confirmation(record, "apply"))
        blocked = manager.store.record(record["id"])
        self.assertEqual(blocked["phase"], "BLOCKED")
        self.assertEqual(blocked["intent"], intent)
        self.assertEqual(manager.store.pointer()["pending"], record["id"])
        self.assertEqual(workspace.private_json(life.pending)["action"], "uat-upgrade")
        life.stop_runtime.assert_called_once()
        life.site.assert_not_called()
        self.assertNotIn("ROLLED_BACK", blocked["completed"])
        if fault in {"freeze", "backup"}:
            self.assertNotIn("SOURCE_SWITCHED", blocked["completed"])
            life.prepare_source_mounts.assert_not_called()

    def test_source_checkout_cli_has_no_test_admission_flag(self):
        result = subprocess.run([sys.executable, str(ROOT / "dev/v1/uat.py"), "plan", "--target", "a" * 40,
                                 "--test-admission"], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unrecognized arguments", result.stderr)
