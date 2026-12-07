"""Offline safety tests for production admission and durable coordinator state."""

from copy import deepcopy
import gzip
from io import BytesIO
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest

CI = Path(__file__).resolve().parents[1]
ROOT = CI.parents[1]
sys.path[:0] = [str(CI), str(ROOT / "dev/v1")]

import workspace
from uat_upgrade import admission
from uat_upgrade.contract import LEGACY, fingerprints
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

    def test_source_checkout_cli_has_no_test_admission_flag(self):
        result = subprocess.run([sys.executable, str(ROOT / "dev/v1/uat.py"), "plan", "--target", "a" * 40,
                                 "--test-admission"], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unrecognized arguments", result.stderr)
