"""Exercise the real opening writer at the V1 business fixture scale."""

from collections import defaultdict
from decimal import Decimal
from time import monotonic
from unittest.mock import patch

import frappe

from formal_catalog_probe import denied
from identity import require
from opening_probe import NOTE, _as, _id
from opening_signoff_probe import _stock_snapshot
from haxpower_v1.inventory.operations.transaction import connection
from haxpower_v1.inventory.read.facts import Facts
from haxpower_v1.opening_inventory import execution, formats as f, signoff


def run(company, actors, plan, stored):
    data = stored["evidence"]
    groups = sorted(data["groups"], key=lambda group: (-len(data["groups"][group]["lines"]), group))
    require(len(groups) > 2 and len(data["buckets"]) == 1000, "unexpected scale grouping")
    _as(actors, "executor")
    args = company, plan["id"], plan["digest"]
    before = _stock_snapshot()
    commit = execution.kernel._commit
    realized = []

    def write(group, request=None):
        timestamps = {}
        validate = signoff.validate_execution_in_transaction
        quantity = execution._stage_quantity
        lock = signoff.lock_stock_writes

        def acquire(target):
            lock(target)
            timestamps["guard"] = monotonic()

        def revalidate(*args, **kwargs):
            result = validate(*args, **kwargs)
            timestamps["verified"] = monotonic()
            return result

        def post(*args, **kwargs):
            started = monotonic()
            result = quantity(*args, **kwargs)
            timestamps["native_and_audit"] = monotonic() - started
            return result

        with (
            patch.object(signoff, "lock_stock_writes", acquire),
            patch.object(signoff, "validate_execution_in_transaction", revalidate),
            patch.object(execution, "_stage_quantity", post),
        ):
            started = monotonic()
            result = execution.execute_group(*args, group, request or _id())
            end = monotonic()
        if "native_and_audit" in timestamps:
            allocation = data["groups"][group]
            print(f"Opening scale group {result['sequence']}: pairs={len(allocation['units'])}, "
                  f"buckets={len(allocation['buckets'])}, documents=1, rows={len(allocation['lines'])}, "
                  f"revalidation={timestamps['verified']-timestamps['guard']:.2f}s, "
                  f"post_and_reconcile={timestamps['native_and_audit']:.2f}s, "
                  f"guard={end-timestamps['guard']:.2f}s, total={end-started:.2f}s", flush=True)
        return result

    started = monotonic()
    realized.append(write(groups[0]))
    retained = _stock_snapshot()
    require(retained != before, "first group did not persist quantity facts")
    failed_at = monotonic()
    record = execution.kernel._record

    def fail_after_quantity(*args, **kwargs):
        record(*args, **kwargs)
        raise RuntimeError("synthetic failure after native submit, audit and inventory-version changes")

    rollback_request = _id()
    with patch.object(execution.kernel, "_record", fail_after_quantity):
        denied(f.Error, lambda: write(groups[1], rollback_request), "OPENING_EXECUTION_FAILED")
    require(_stock_snapshot() == retained, "failed group leaked inventory or domain facts")
    state = execution.recover_group(*args, groups[1], rollback_request)
    require(state == {"status": "NOT_COMMITTED"}, str(state))

    _as(actors, "signer")
    revoked = signoff.revoke(company, _id(), plan["id"], plan["digest"], NOTE)
    require(revoked["state"] == execution.PAUSED, str(revoked))
    _as(actors, "executor")
    denied(f.Error, lambda: write(groups[1], rollback_request), "OPENING_SIGNOFF_REQUIRED")
    _as(actors, "signer")
    renewed = signoff.sign(company, _id(), plan["id"], plan["digest"], NOTE)
    require(renewed["digest"] == plan["digest"] and renewed["state"] == execution.EXECUTING,
            "renewal changed immutable plan")
    _as(actors, "executor")
    realized.append(write(groups[1], rollback_request))
    print(f"Opening scale rollback, recovery and renewed signature: {monotonic() - failed_at:.2f}s", flush=True)

    def lose_response(db):
        commit(db)
        raise OSError("synthetic COMMIT response lost")

    lost_request = _id()
    with patch.object(execution.kernel, "_commit", lose_response):
        realized.append(write(groups[2], lost_request))
    require(execution.recover_group(*args, groups[2], lost_request) == realized[-1],
            "commit response recovery differed from durable result")
    for group in groups[3:]:
        realized.append(write(group))
    require(realized[-1]["status"] == execution.COMPLETE
            and [receipt["sequence"] for receipt in realized] == list(range(1, len(groups) + 1)),
            "group was missing or repeated")

    with connection(read_committed=True):
        control = signoff._control(company)
        progress = execution.verified_progress(control, stored)
        facts = Facts(company)
        expected = defaultdict(Decimal)
        for bucket in data["buckets"].values():
            expected[bucket["sku"], bucket["location"], bucket["batch"].get("batchNo")] += Decimal(bucket["total"])
        observed = {(bucket.sku_id, bucket.location_id, facts.batch(bucket.batch_id)): qty
                    for bucket, qty in facts.balances.items() if qty}
        require(observed == {key: qty for key, qty in expected.items() if qty},
                "physical quantities differ from signed buckets")
        rows = sum(len(entry["lines"]) for entry in progress.receipts.values())
        require(len(facts.movements) == rows and len(progress.parents) == len(progress.operations) == len(groups),
                "unexpected native or domain fact count")
        print(f"V1-17B scale: buckets={len(data['buckets'])}, positive={len(observed)}, rows={rows}, "
              f"groups={len(groups)}, mappings_created={len(progress.created)}, "
              f"elapsed={monotonic()-started:.2f}s. Per-bucket quantities and durable facts verified.", flush=True)
