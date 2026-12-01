"""Exercise the real opening writer at the V1 business fixture scale."""

from collections import defaultdict
from datetime import timedelta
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
    from opening_reconciliation_probe import closed, prepare_restore, reconciler
    from haxpower_v1.opening_inventory.reconciliation import reconcile

    reconciler(company, actors)
    diagnostic = reconcile(*args, _id())
    require(diagnostic["status"] == "BLOCKED" and diagnostic["state"] == "SIGNED",
            "an incomplete reconciliation changed execution state")
    _as(actors, "executor")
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
            timestamps["last_guard"] = monotonic()

        def revalidate(*args, **kwargs):
            guard_at = timestamps.get("last_guard")
            result = validate(*args, **kwargs)
            timestamps.setdefault("guard", timestamps.get("last_guard", guard_at))
            timestamps.setdefault("verified", monotonic())
            return result

        def post(*args, **kwargs):
            started = monotonic()
            result = quantity(*args, **kwargs)
            timestamps["native_and_audit"] = monotonic() - started
            return result

        def record_commit(db):
            current_time = monotonic()
            if "native_and_audit" in timestamps:
                timestamps.setdefault("commit", current_time)
            else:
                timestamps.setdefault("registration_start", timestamps.get("last_guard", current_time))
            current_commit(db)
            if "native_and_audit" not in timestamps:
                timestamps.setdefault("registration", monotonic() - timestamps["registration_start"])

        current_commit = execution.kernel._commit
        with (
            patch.object(execution.kernel, "_commit", record_commit),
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
                  f"registration={timestamps['registration']:.3f}s, "
                  f"revalidation={timestamps['verified']-timestamps['guard']:.2f}s, "
                  f"post_and_reconcile={timestamps['native_and_audit']:.2f}s, "
                  f"guard_to_commit={timestamps['commit']-timestamps['guard']:.2f}s, total={end-started:.2f}s", flush=True)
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
    require(state["group_status"] == "NOT_COMMITTED" and state["request_status"] == "BOUND"
            and state["attempts"][-1]["status"] == "ROLLED_BACK", str(state))

    _as(actors, "signer")
    revoked = signoff.revoke(company, _id(), plan["id"], plan["digest"], NOTE)
    require(revoked["state"] == execution.PAUSED, str(revoked))
    _as(actors, "executor")
    after_revoke = execution.recover_group(*args, groups[0], _id())
    require(after_revoke["receipt"] == realized[0] and after_revoke["execution_block"] == "OPENING_SIGNOFF_REQUIRED",
            str(after_revoke))
    denied(f.Error, lambda: write(groups[1], rollback_request), "OPENING_SIGNOFF_REQUIRED")
    _as(actors, "authority")
    grant = signoff.grant_exception(
        company, _id(), plan["id"], plan["digest"], actors["counter"],
        expires=(signoff._now().replace(microsecond=0) + timedelta(days=1)).isoformat(), reason=NOTE,
    )
    _as(actors, "counter")
    renewed = signoff.sign(company, _id(), plan["id"], plan["digest"], NOTE, exception=grant["id"])
    require(renewed["digest"] == plan["digest"] and renewed["state"] == execution.EXECUTING
            and renewed["method"] == "EXCEPTION", "renewal changed immutable plan or skipped fresh exception")
    _as(actors, "executor")
    realized.append(write(groups[1], rollback_request))
    print(f"Opening scale rollback, recovery and renewed signature: {monotonic() - failed_at:.2f}s", flush=True)

    expiry = signoff.review.count_time(grant["expires"]) + timedelta(seconds=1)
    with patch.object(signoff, "_now", return_value=expiry):
        expired = execution.recover_group(*args, groups[1], rollback_request)
        require(expired["receipt"] == realized[1] and expired["execution_block"] == "OPENING_EXCEPTION_EXPIRED",
                str(expired))
        denied(f.Error, lambda: write(groups[2]), "OPENING_EXCEPTION_EXPIRED")
    _as(actors, "authority")
    signoff.revoke_exception(company, _id(), grant["id"], NOTE)
    _as(actors, "executor")
    revoked_exception = execution.recover_group(*args, groups[1], _id())
    require(revoked_exception["receipt"] == realized[1]
            and revoked_exception["execution_block"] == "OPENING_EXCEPTION_REVOKED", str(revoked_exception))
    denied(f.Error, lambda: write(groups[2]), "OPENING_EXCEPTION_REVOKED")
    _as(actors, "signer")
    renewed = signoff.sign(company, _id(), plan["id"], plan["digest"], NOTE)
    require(renewed["digest"] == plan["digest"] and renewed["method"] == "INDEPENDENT",
            "independent renewal changed immutable plan")
    _as(actors, "executor")

    commit_calls = 0

    def lose_response(db):
        nonlocal commit_calls
        commit_calls += 1
        commit(db)
        if commit_calls == 2:
            raise OSError("synthetic COMMIT response lost")

    lost_request = _id()
    with patch.object(execution.kernel, "_commit", lose_response):
        realized.append(write(groups[2], lost_request))
    require(execution.recover_group(*args, groups[2], lost_request)["receipt"] == realized[-1],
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
    fixture = closed(company, actors, plan, count=1000, zeros=44)
    print(f"V1-17C scale execution and reconciliation: {monotonic()-started:.2f}s", flush=True)
    return prepare_restore(fixture, movement_count=rows)


def small(company, actors, plan, stored, *, partial=False):
    from haxpower_v1.inventory.read.query import Page
    from haxpower_v1.inventory.read.service import inventory_data

    data = stored["evidence"]
    bucket_count = len(data["buckets"])
    zero_count = sum(Decimal(bucket["total"]) == 0 for bucket in data["buckets"].values())
    large_key, = [key for key, row in data["buckets"].items() if row["total"] == "110001"]
    first, = [identity for identity, group in data["groups"].items() if large_key in group["buckets"]]
    unit, = [unit for unit in data["groups"][first]["units"] if large_key in unit["buckets"]]
    require({"Discovery", "Another opening lot", None} <= {
        data["buckets"][key]["batch"].get("batchNo") for key in unit["buckets"]
    }, "same Item and leaf were split by batch")
    _as(actors, "executor")
    request = _id()
    args = company, plan["id"], plan["digest"]
    remaining = sorted(set(data["groups"]) - {first})
    require(remaining, "mixed case needs a continuation group")
    if partial:
        result = execution.execute_group(*args, first, request)
        return dict(company=company, actors=actors, plan=plan, first=first, request=request, receipt=result,
                    remaining=remaining, buckets=bucket_count, zeros=zero_count)
    before = _stock_snapshot()
    post_opening = execution.receipt.post_opening

    def premature_commit(posting, permit):
        post_opening(posting, permit)
        frappe.db.commit()
        raise AssertionError("unreachable commit guard")

    from frappe.model.document import Document
    from haxpower_v1.adapters.erpnext import batch as native_batch
    from haxpower_v1.inventory.operations.dto import StockError

    def after(obj, method, applies):
        original = getattr(obj, method)

        def call(*args, **kwargs):
            result = original(*args, **kwargs)
            if applies(*args, **kwargs):
                raise RuntimeError(f"synthetic failure after {method}")
            return result

        return patch.object(obj, method, call)

    def opening_voucher(doc, *args, **kwargs):
        return doc.doctype == "Stock Entry" and doc.is_opening == "Yes"

    def add_financial_record(doctype):
        def post(posting, permit):
            result = post_opening(posting, permit)
            # An actual transaction-local record injected after submit on the disposable site.
            frappe.db.sql(f"INSERT INTO `tab{doctype}` (name) VALUES (%s)", (_id(),))
            return result

        return post

    original_post = execution.receipt._post

    def nonzero_rate(posting, **kwargs):
        return original_post(posting, **dict(kwargs, rate=Decimal(1)))

    def background_callback(posting, permit):
        post_opening(posting, permit)
        frappe.enqueue("frappe.ping")
        raise AssertionError("unreachable enqueue guard")

    cases = (
        (after(native_batch, "create_mapping", lambda *args, **kwargs: True), "OPENING_EXECUTION_FAILED"),
        (after(Document, "insert", opening_voucher), "OPENING_EXECUTION_FAILED"),
        (after(Document, "submit", opening_voucher), "OPENING_EXECUTION_FAILED"),
        (patch.object(execution.receipt, "_verify_posting", side_effect=StockError("TEST_NATIVE_RECONCILIATION")),
         "TEST_NATIVE_RECONCILIATION"),
        (after(execution.stock, "insert", lambda doctype, **kwargs: doctype == execution.stock.LINK),
         "OPENING_EXECUTION_FAILED"),
        (after(execution.versions, "advance", lambda *args, **kwargs: True), "OPENING_EXECUTION_FAILED"),
        (after(execution.store, "seal", lambda *args, **kwargs: kwargs.get("kind") == execution.GROUP),
         "OPENING_EXECUTION_FAILED"),
        (after(signoff, "_update", lambda *args, **kwargs: "first_group" in kwargs), "OPENING_EXECUTION_FAILED"),
        (patch.object(execution.receipt, "post_opening", premature_commit), "STOCK_ADAPTER_SIDE_EFFECT"),
        (patch.object(execution.receipt, "post_opening", background_callback), "STOCK_ADAPTER_SIDE_EFFECT"),
        (patch.object(execution.receipt, "_post", nonzero_rate), "OPENING_NATIVE_VALUATION_OR_TIME"),
        *((patch.object(execution.receipt, "post_opening", add_financial_record(doctype)),
           "OPENING_NATIVE_FINANCIAL_NOT_ALLOWED") for doctype in ("GL Entry", "Payment Ledger Entry")),
    )
    for inject, reason in cases:
        with inject:
            denied(f.Error, lambda: execution.execute_group(*args, first, request), reason)
        require(_stock_snapshot() == before, f"{reason} left native or domain stock facts")
        with connection(read_committed=True):
            require(not signoff._control(company).first_group, "failed group initialized Company")

    frappe.set_user("Administrator")
    frappe.db.set_value("Company", company, "enable_perpetual_inventory", 1)
    frappe.db.commit()
    try:
        _as(actors, "executor")
        denied(f.Error, lambda: execution.execute_group(*args, first, request),
               "OPENING_CONFIG_")
    finally:
        frappe.set_user("Administrator")
        frappe.db.set_value("Company", company, "enable_perpetual_inventory", 0)
        frappe.db.commit()

    _as(actors, "executor")
    result = execution.execute_group(*args, first, request)
    from opening_reconciliation_probe import reconciler
    from opening_recovery_probe import abandon
    from haxpower_v1.opening_inventory.reconciliation import reconcile

    suspended = _id()
    abandon((*args, remaining[0]), suspended, "before_stock_transaction")
    reconciler(company, actors)
    diagnostics = reconcile(*args, _id())
    require(diagnostics["state"] == "EXECUTING" and diagnostics["status"] == "BLOCKED"
            and diagnostics["summary"]["unresolved_attempts"] == 1
            and diagnostics["checks"]["execution_attempts"]["code"] == "OPENING_COMMIT_RECOVERY_REQUIRED",
            f"pending attempt did not block reconciliation: {diagnostics['checks']}")
    _as(actors, "executor")
    settled = execution.recover_group(*args, remaining[0], suspended)
    require(settled["attempts"][-1]["status"] == "ROLLED_BACK", "operator did not resolve the abandoned attempt")
    denied(f.Error, lambda: execution.execute_group(*args, remaining[0], request),
           "OPENING_EXECUTION_REQUEST_CONFLICT")
    denied(f.Error, lambda: execution.recover_group(*args, remaining[0], request),
           "OPENING_EXECUTION_REQUEST_CONFLICT")
    for other in remaining:
        result = execution.execute_group(*args, other, _id())
    require(result["status"] == execution.COMPLETE, str(result))
    with connection(read_committed=True):
        progress = execution.verified_progress(signoff._control(company), stored)
        exact = progress.receipts[first]
        relevant = [row for row in exact["lines"] if row["bucket"] == large_key]
        require([row["quantity"] for row in relevant] in (["60000", "50001"], ["50001", "60000"]),
                "legal large bucket was merged or truncated")
        facts = Facts(company)
        moves = facts.movements
        require(len(moves) == sum(len(group["lines"]) for group in data["groups"].values())
                and {row.action for row in moves} == {execution.ACTION}, "native ledger evidence is incomplete")
        no_batch = [row for row in moves if row.bucket.batch_kind == "NO_BATCH"]
        require(no_batch and all(row.bucket.batch_id is None and facts.batch(row.bucket.batch_id) is None
                                 for row in no_batch), "no-batch domain identity leaked native mappings")
    _as(actors, "inventory")
    page, _ = inventory_data("ledger", {"company": company, "action": execution.ACTION}, Page.parse(page_size=100))
    require(page["total"] == len(moves), "employee ledger did not project Opening Inventory")
    from opening_reconciliation_probe import closed, query_opening

    query_opening(company, data, len(moves))
    closed(company, actors, plan, count=bucket_count, zeros=zero_count, full=True)
    print("Opening mixed: 110001 large bucket, two real batches plus NO_BATCH, 13 rollback and side-effect "
          "probes passed, same-T0 continuation and employee ledger verified.", flush=True)


def resume_upgraded(fixture):
    from opening_reconciliation_probe import closed

    company, actors, plan = (fixture[key] for key in ("company", "actors", "plan"))
    args = company, plan["id"], plan["digest"]
    _as(actors, "executor")
    prior = execution.recover_group(*args, fixture["first"], fixture["request"])
    require(prior["receipt"] == fixture["receipt"], "upgrade changed the first successful group")
    for group in fixture["remaining"]:
        result = execution.execute_group(*args, group, _id())
    require(result["status"] == execution.COMPLETE, "upgrade did not safely resume the original plan")
    closed(company, actors, plan, count=fixture["buckets"], zeros=fixture["zeros"])
