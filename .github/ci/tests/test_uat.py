"""Offline safety tests for production admission and durable coordinator state."""

from copy import deepcopy
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

CI = Path(__file__).resolve().parents[1]
ROOT = CI.parents[1]
sys.path[:0] = [str(CI), str(ROOT / "dev/v1")]

import workspace
from uat_upgrade import admission
from uat_upgrade.contract import LEGACY, fingerprints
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

    def test_source_checkout_cli_has_no_test_admission_flag(self):
        result = subprocess.run([sys.executable, str(ROOT / "dev/v1/uat.py"), "plan", "--target", "a" * 40,
                                 "--test-admission"], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unrecognized arguments", result.stderr)
