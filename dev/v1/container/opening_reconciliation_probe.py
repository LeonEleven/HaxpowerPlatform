"""Exercise private reconciliation against committed synthetic MariaDB evidence."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from collections import defaultdict
from decimal import Decimal
from threading import Barrier
from unittest.mock import patch

import frappe

from access_probe import synthetic_user
from formal_catalog_probe import denied
from identity import require
from opening_probe import NOTE, _as, _id, _settings
from opening_signoff_probe import _stock_snapshot
from stock_probe import session

from haxpower_v1.access import policy
from haxpower_v1.access.config import set_scope
from haxpower_v1.adapters.erpnext import item, stock_entry
from haxpower_v1.catalog.sku_persistence import IDENTIFIER
from haxpower_v1.inventory import versions
from haxpower_v1.inventory.guard import lock_stock_writes
from haxpower_v1.inventory.operations import persistence as stock
from haxpower_v1.inventory.operations.transaction import connection
from haxpower_v1.inventory.read.facts import Facts
from haxpower_v1.migration.formats import digest
from haxpower_v1.opening_inventory import company_evidence, execution, formats as f
from haxpower_v1.opening_inventory import reconciliation as reconcile, service, signoff, store


def reconciler(company, actors):
    frappe.set_user("Administrator")
    actor, _ = synthetic_user(_id()[:8], "opening-reconciler", policy.Operation.OPENING_RECONCILE)
    set_scope(actor, company, policy.Mode.ALL)
    frappe.db.commit()
    actors["reconciler"] = actor
    _as(actors, "reconciler")
    return actor


def closed(company, actors, plan, *, count, zeros, physical=None, transit=None, full=False):
    args = company, plan["id"], plan["digest"]
    actor = reconciler(company, actors)
    before = _stock_snapshot()
    key = _id()
    report = reconcile.reconcile(*args, key)
    require(report["status"] == "VERIFIED" and report["state"] == "RECONCILED", str(report["checks"]))
    require(report["actor"] == actor and report["production_acceptance"] == "PENDING", "incorrect report identity")
    summary = report["summary"]
    require((summary["expected_buckets"], summary["explicit_zero_buckets"], summary["matched_buckets"],
             summary["differences"], summary["outside_buckets"], summary["unresolved_attempts"]) ==
            (count, zeros, count, 0, 0, 0), str(summary))
    pages, rows = 0, []
    while pages * 100 < count:
        page = reconcile.read_report(company, report["id"], offset=pages * 100, limit=100)
        require(page["total"] == count and page["current_validity"] == "RECHECK_REQUIRED", "incorrect report pagination")
        rows.extend(page["entries"])
        pages += 1
    require(sum(row["status"] == "EXPLICIT_ZERO" and not row["native"] for row in rows) == zeros,
            "explicit zero wrote native quantity")
    if physical is not None:
        require(sum(Decimal(row["actual"]) for row in rows) == physical, "physical quantity drift")
    handoffs = reconcile.read_report(company, report["id"], category="HANDOFFS")["entries"]
    require(sum(Decimal(row["actual"]["remaining"]) for row in handoffs) == (transit or 0), "transit quantity drift")
    require(all(row["status"] == "MATCHED" for row in handoffs), "transit ownership drift")
    replay = reconcile.reconcile(*args, key)
    require(replay["digest"] == report["digest"] and replay["replay"], "same request did not replay")
    denied(f.Error, lambda: reconcile.reconcile(company, plan["id"], "a" * 64, key),
           "OPENING_RECONCILIATION_REQUEST_CONFLICT")
    require(_stock_snapshot() == before, "reconciliation altered inventory evidence")
    if full:
        adverse(company, actors, plan, report)
    print(f"V1-17C verified: buckets={count} zero={zeros} transit={transit or 0} "
          f"groups={summary['success_records']} evidence={summary['evidence_counts']} "
          f"report_sha256={report['digest']} report_bytes={report['packed_bytes']} "
          f"timing={report['timing']} duration={report['duration']}", flush=True)
    return dict(company=company, plan=plan, actor=actor, report=report["id"])


@contextmanager
def _change(company, table, identity, field, value):
    with _changes(company, [(table, identity, field, value)]):
        yield


@contextmanager
def _changes(company, updates):
    previous = []
    with connection(read_committed=True) as db:
        lock_stock_writes(company)
        for table, identity, field, value in updates:
            previous.append((table, identity, field, db.get_value(table, identity, field, for_update=True)))
            db.set_value(table, identity, field, value, update_modified=False)
        db.commit()
    try:
        yield
    finally:
        with connection(read_committed=True) as db:
            lock_stock_writes(company)
            for table, identity, field, prior in reversed(previous):
                db.set_value(table, identity, field, prior, update_modified=False)
            db.commit()


@contextmanager
def _inserted(company, table, records):
    with connection(read_committed=True) as db:
        lock_stock_writes(company)
        for record in records:
            doc = frappe.get_doc(doctype=table, **record)
            doc.db_insert()
        db.commit()
    try:
        yield
    finally:
        with connection(read_committed=True) as db:
            lock_stock_writes(company)
            db.delete(table, {"name": ("in", [record["name"] for record in records])})
            db.commit()


@contextmanager
def _cloned(company, records):
    def mutate(insert):
        with connection(read_committed=True) as db:
            lock_stock_writes(company)
            for table, original, changes in records if insert else reversed(records):
                if insert:
                    columns = db.get_table_columns(table)
                    require(set(changes) <= set(columns), f"unknown synthetic fault fields for {table}")
                    targets = ", ".join(f"`{column}`" for column in columns)
                    values = ", ".join("%s" if column in changes else f"`{column}`" for column in columns)
                    db.sql(f"INSERT INTO `tab{table}` ({targets}) SELECT {values} FROM `tab{table}` WHERE name=%s",
                           (*[changes[column] for column in columns if column in changes], original))
                    require(db.exists(table, changes["name"]), f"synthetic source row missing for {table}")
                else:
                    db.delete(table, {"name": changes["name"]})
            db.commit()

    mutate(True)
    try:
        yield
    finally:
        mutate(False)


def original_receipt_history(company, plan):
    native = stock_entry
    args = company, plan["id"], plan["digest"]
    with connection(read_committed=True):
        voucher, = frappe.db.get_values(native.ENTRY, {"company": company, "purpose": native.RECEIPT,
                                                     "is_opening": "No"}, "name", pluck=True)
        sle, = frappe.db.get_values(native.SLE, {"voucher_type": native.ENTRY, "voucher_no": voucher},
                                   ("name", "voucher_detail_no", "serial_and_batch_bundle", "item_code", "warehouse"),
                                   as_dict=True)
        child, = frappe.db.get_values(native.BUNDLE_ROW, {"parent": sle.serial_and_batch_bundle},
                                     ("name", "batch_no", "idx", "qty"), as_dict=True)
        transit_bundle = frappe.db.get_value(native.SLE, {"company": company, "actual_qty": -5},
                                             "serial_and_batch_bundle")
        original_after = frappe.db.get_value(native.SLE, sle.name, "qty_after_transaction")
        sealed, _ = signoff._sealed(signoff.PLAN, plan["id"], company)
        progress = execution.verified_progress(signoff._control(company), sealed)
    data = sealed["evidence"]
    handoffs = {(row["handoff"]["transfer"], row["handoff"]["line"]): row["handoff"]
                for row in data["baseline"]["handoffs"].values()}

    def native_baseline():
        with connection(read_committed=True):
            lock_stock_writes(company)
            return company_evidence.stock_baseline(
                company, data["positions"], handoffs, execution=progress,
                facts=Facts(company, entries=versions._entries(company=company)),
            )

    def quantities():
        with connection(read_committed=True):
            facts = Facts(company, entries=versions._entries(company=company))
            return (facts.balances, facts.movements, facts.transfers,
                    frappe.db.get_value("Bin", {"item_code": sle.item_code, "warehouse": sle.warehouse}, "actual_qty"),
                    frappe.db.get_value("Batch", child.batch_no, "batch_qty"))

    before = quantities()
    require(native_baseline() == data["baseline"], "uncorrupted native receipt did not match the signed baseline")
    snapshot = _stock_snapshot()

    def blocked(label, check, code=None):
        report = reconcile.reconcile(*args, _id())
        result = report["checks"][check]
        require(report["status"] == "BLOCKED" and result["status"] == "BLOCKED"
                and (code is None or result["code"] == code), str(report["checks"]))
        print(f"V1-17C original receipt fault {label}: {result['code']}", flush=True)
        return report

    def bundle_copy(**changes):
        return native.BUNDLE, sle.serial_and_batch_bundle, dict(name="HP-fault-" + _id(), **changes)

    copies = []
    for direction, amount in (("Inward", 1), ("Outward", -1)):
        bundle = bundle_copy(type_of_transaction=direction, total_qty=amount)
        identity = bundle[2]["name"]
        copies.extend((
            bundle,
            (native.BUNDLE_ROW, child.name, dict(name="HP-fault-" + _id(), parent=identity, qty=amount)),
            (native.SLE, sle.name, dict(name="HP-fault-" + _id(), actual_qty=amount, serial_and_batch_bundle=identity,
                                       qty_after_transaction=original_after + (1 if amount > 0 else 0))),
        ))
    native_link = "OPENING_BASELINE_RECEIPT_NATIVE_LINK"
    with _cloned(company, copies):
        require(quantities() == before, "compensating native legs changed bucket, movement, transit, Bin or Batch totals")
        # The frozen-history digest can block the full report before it reaches
        # the baseline reader. Exercise the structural check independently too.
        denied(f.Error, native_baseline, native_link)
        report = blocked("compensating +1/-1 Bundles and SLEs under one Detail", "inventory_versions",
                         "INVENTORY_QUANTITY_HISTORY_CHANGED")
        require(all(report["checks"][key]["status"] == "VERIFIED"
                    for key in ("native_quantities", "domain_movements", "physical_buckets", "transit_ownership")),
                "compensating native legs changed independent quantity checks")
        print(f"V1-17C unchanged bucket, Bin, Batch, business and transit totals; baseline reader: {native_link}",
              flush=True)
    with _change(company, native.BUNDLE_ROW, child.name, "qty", child.qty - 1), _cloned(company, [
        (native.BUNDLE_ROW, child.name, dict(name="HP-fault-" + _id(), idx=child.idx + 1, qty=1)),
    ]):
        require(quantities() == before, "an extra Bundle entry changed the allocation totals")
        denied(f.Error, native_baseline, native_link)
        blocked("same batch split across two children of one Bundle", "inventory_versions",
                "INVENTORY_QUANTITY_HISTORY_CHANGED")
    with _cloned(company, [(native.SLE, sle.name, dict(name="HP-fault-" + _id()))]):
        blocked("one Bundle referenced by two SLEs", "native_quantities")
    with _change(company, native.DETAIL, sle.voucher_detail_no, "serial_and_batch_bundle", transit_bundle):
        require(quantities() == before, "Detail pointer damaged quantity readers")
        blocked("Detail points to the transfer Bundle", "inventory", native_link)
    with _change(company, native.BUNDLE, sle.serial_and_batch_bundle, "voucher_detail_no", "HP-fault-missing-detail"):
        blocked("Bundle identifies another Detail", "native_quantities")
    with _change(company, native.SLE, sle.name, "serial_and_batch_bundle", transit_bundle):
        blocked("SLE references the transfer Bundle", "native_quantities")
    with _change(company, native.BUNDLE, sle.serial_and_batch_bundle, "type_of_transaction", "Outward"):
        blocked("outward Bundle for positive receipt SLE", "native_quantities")
    with _cloned(company, [bundle_copy(company="", warehouse="")]):
        require(quantities() == before, "an orphan Bundle changed quantity readers")
        blocked("unreferenced Bundle for the same Detail", "inventory", "OPENING_COMPANY_NATIVE_HISTORY")
    require(_stock_snapshot() == snapshot and quantities() == before, "fault cleanup changed native history")
    require(reconcile.reconcile(*args, _id())["status"] == "VERIFIED", "baseline did not recover after fault cleanup")


def recovery_history(company, actors, plan, initial, recovered, recoverer):
    args = company, plan["id"], plan["digest"]
    group = recovered["receipt"]["group"]
    with connection(read_committed=True) as db:
        lock_stock_writes(company)
        original, _ = signoff._sealed(signoff.DECISION, recovered["receipt"]["id"], company, execution.GROUP)
        signature, _ = signoff._sealed(signoff.DECISION, original["signature"], company, "SIGN")
        unknown = _id()
        execution._seal(dict(id=unknown, kind=execution.UNCERTAIN, company=company, plan=plan["id"],
                             digest=plan["digest"], group=group, actor=original["actor"], status="UNKNOWN",
                             code="OPENING_COMMIT_UNKNOWN", at=signoff._stamp(signoff._now())), plan["id"])
        db.commit()
    group_row, = reconcile.read_report(company, initial["report"], category="GROUPS")["entries"]
    require((group_row["executed_at"], group_row["signed_at"]) == (original["at"], signature["at"]),
            "report omitted actual execution or signoff time")
    blocked = reconcile.reconcile(*args, _id())
    require(blocked["checks"]["execution_attempts"]["code"] == "OPENING_COMMIT_RECOVERY_REQUIRED", str(blocked))

    def recoveries(report):
        def read(offset):
            return reconcile.read_report(company, report, category="RECOVERIES", offset=offset, limit=2)

        total = read(0)["total"]
        rows = []
        for offset in range(0, total, 2):
            page = read(offset)
            require(page["total"] == total and 0 < len(page["entries"]) <= 2, str(page))
            rows.extend(page["entries"])
        require(len({row["id"] for row in rows}) == total and not read(total)["entries"], "recovery page overlap")
        require(rows == sorted(rows, key=lambda row: (row["at"], row["id"])), "recovery page order changed")
        return {row["id"]: row for row in rows}

    pending = recoveries(blocked["id"])[unknown]
    require(pending["status"] == "UNKNOWN" and pending["resolution"] is None, str(pending))
    frappe.set_user(recoverer)
    confirmation = execution.recover_group(*args, group, _id())
    _as(actors, "reconciler")
    settled = reconcile.reconcile(*args, _id())
    require(settled["status"] == "VERIFIED" and settled["summary"]["unresolved_attempts"] == 0, str(settled))
    rows = recoveries(settled["id"])
    resolved = rows[unknown]["resolution"]
    require(resolved["id"] == digest([execution.RESOLVED, unknown])
            and resolved["actor"] == recoverer and resolved["status"] == "COMMITTED" and resolved["at"] >= pending["at"],
            str(resolved))
    with connection(read_committed=True):
        event, checksum = signoff._sealed(signoff.DECISION, confirmation["confirmation"], company, execution.CONFIRMATION)
    row = rows[event["id"]]
    require((row["at"], row["actor"], row["evidence_digest"]) == (event["at"], recoverer, checksum),
            "recovery report lost the confirmation identity, actor or timestamp")
    require(recoveries(blocked["id"])[unknown] == pending and unknown not in recoveries(initial["report"]),
            "subsequent recovery rewrote historical reports")
    print(f"V1-17C recovery audit: {len(rows)} paged rows, legacy UNKNOWN and COMMITTED resolution, "
          "actual actors/times and immutable prior reports verified.", flush=True)


def _swap_quantities(company, rows, *, same_leaf):
    candidates = [row for row in rows if row["status"] == "MATCHED"]
    left, right = next(
        (left, right) for left in candidates for right in candidates if left["expected"] != right["expected"] and (
            left["sku"] == right["sku"] and left["location"] == right["location"] if same_leaf else
            left["location"] != right["location"]
        )
    )
    updates = []
    deltas = defaultdict(Decimal)
    with connection(read_committed=True):
        for bucket, wanted in ((left, right["expected"]), (right, left["expected"])):
            for index, entry in enumerate(bucket["native"]):
                amount = Decimal(wanted) if index == 0 else Decimal(0)
                difference = amount - Decimal(entry["quantity"])
                batch = frappe.db.get_value(stock_entry.BUNDLE_ROW, entry["entry"], "batch_no")
                item_code, warehouse = frappe.db.get_value(stock_entry.SLE, entry["sle"], ("item_code", "warehouse"))
                bin_id = frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "name")
                deltas["Batch", batch, "batch_qty"] += difference
                deltas["Bin", bin_id, "actual_qty"] += difference
                updates.extend(((stock_entry.SLE, entry["sle"], "actual_qty", str(amount)),
                                (stock_entry.BUNDLE_ROW, entry["entry"], "qty", str(amount))))
        for (table, identity, field), delta in deltas.items():
            if delta:
                value = Decimal(str(frappe.db.get_value(table, identity, field))) + delta
                updates.append((table, identity, field, str(value)))
    return updates


def adverse(company, actors, plan, verified):
    args = company, plan["id"], plan["digest"]
    actor = actors["reconciler"]
    with connection(read_committed=True):
        stored, _ = signoff._sealed(signoff.PLAN, plan["id"], company)
        current = signoff._control(company)
        entries = execution.verified_progress(current, stored).receipts
        group, entry = next(iter(entries.items()))
        sle = frappe.db.get_value(stock_entry.SLE, {"voucher_no": entry["parent"]}, "name")
        part = frappe.db.get_value(stock_entry.BUNDLE_ROW, {
            "parent": frappe.db.get_value(stock_entry.SLE, sle, "serial_and_batch_bundle"),
        }, "name")
        link = frappe.db.get_value(stock.LINK, {"operation_id": entry["operation"]}, "name")
        item_code, warehouse = frappe.db.get_value(stock_entry.SLE, sle, ("item_code", "warehouse"))
        bin_id = frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "name")
        outcome = digest([execution.OUTCOME, entry["attempt"]])
        outside_company = frappe.db.get_value("Company", {"name": ("!=", company), "is_group": 0})
        reference = stored["evidence"]["references"][0]
        frozen = service._version(reference["task"], reference["version"])
        file_id = frozen["files"][0]["id"]
    initial = _stock_snapshot()
    tested = []
    for table, name, field, value, label in (
        (signoff.DECISION, entry["id"], "reference", "a" * 32, "missing group reference"),
        (signoff.DECISION, outcome, "checksum", "a" * 64, "damaged attempt outcome"),
        (stock_entry.SLE, sle, "actual_qty", 0, "missing native quantity"),
        (stock_entry.SLE, sle, "valuation_rate", 1, "nonzero valuation"),
        (stock_entry.SLE, sle, "posting_datetime", "2001-01-01 00:00:00", "wrong T0"),
        (stock_entry.BUNDLE_ROW, part, "qty", 0, "bundle inconsistency"),
        ("Bin", bin_id, "actual_qty", 0, "Bin inconsistency"),
        (stock.LINK, link, "role", "Synthetic altered link", "domain link inconsistency"),
        (store.FILE, file_id, "checksum", "a" * 64, "damaged file seal"),
        (signoff.PLAN, plan["id"], "checksum", "a" * 64, "damaged plan seal"),
        ("Company", company, "enable_perpetual_inventory", 1, "configuration drift"),
    ):
        with _change(company, table, name, field, value):
            report = reconcile.reconcile(*args, _id())
            require(report["status"] == "BLOCKED" and report["state"] == "RECONCILIATION_BLOCKED",
                    f"{label} was accepted")
            tested.append((label, sorted(name for name, result in report["checks"].items() if result["status"] == "BLOCKED")))
    rows = reconcile.read_report(company, verified["id"], limit=100)["entries"]
    for same_leaf, label in ((True, "equal total across swapped batches"), (False, "equal total across swapped leaves")):
        with _changes(company, _swap_quantities(company, rows, same_leaf=same_leaf)):
            report = reconcile.reconcile(*args, _id())
            require(report["state"] == reconcile.BLOCKED and report["summary"]["differences"] == 2,
                    f"the independent bucket comparison missed {label}: {report['checks']}")
            tested.append((label, ["physical_buckets"]))
    from haxpower_v1.reporting import private_files

    filename = private_files.filename(file_id, area=store.AREA)
    intact = filename.read_bytes()
    try:
        filename.write_bytes(intact + b"Synthetic damaged attachment")
        report = reconcile.reconcile(*args, _id())
        require(report["state"] == reconcile.BLOCKED and report["checks"]["frozen"]["status"] == "BLOCKED",
                "modified file contents were accepted")
    finally:
        filename.write_bytes(intact)
    tested.append(("modified attachment contents", ["frozen"]))
    for table, label, code in (
        ("GL Entry", "unexpected GL", "OPENING_RECONCILIATION_FINANCIAL"),
        ("Payment Ledger Entry", "unexpected Payment Ledger", "OPENING_RECONCILIATION_FINANCIAL"),
        ("Repost Item Valuation", "unexpected repost", "OPENING_RECONCILIATION_REPOST"),
    ):
        with _inserted(company, table, [dict(name=_id(), company=company,
                                             voucher_type=stock_entry.ENTRY, voucher_no=entry["parent"])]):
            report = reconcile.reconcile(*args, _id())
            require(report["state"] == reconcile.BLOCKED and report["checks"]["financial_and_repost"]["code"] == code,
                    f"{label} was accepted")
            tested.append((label, ["financial_and_repost"]))
    duplicate = dict(entry, id=_id())
    with _inserted(company, signoff.DECISION, [dict(
        name=duplicate["id"], subject=signoff._subject(company), kind=execution.GROUP, reference=plan["id"],
        checksum=digest(duplicate), evidence=store.pack(duplicate),
    )]):
        report = reconcile.reconcile(*args, _id())
        require(report["state"] == reconcile.BLOCKED and report["checks"]["group_receipts"]["status"] == "BLOCKED",
                "duplicate successful group was accepted")
        tested.append(("duplicate successful group", ["group_receipts"]))
    with connection(read_committed=True):
        native_row = dict(frappe.db.get_value(stock_entry.SLE, sle, (
            "company", "item_code", "warehouse", "voucher_type", "voucher_no", "voucher_detail_no",
            "posting_datetime", "docstatus",
        ), as_dict=True))
    with _inserted(company, stock_entry.SLE, [
        dict(native_row, name=_id(), actual_qty=amount) for amount in (1, -1)
    ]):
        report = reconcile.reconcile(*args, _id())
        require(report["state"] == reconcile.BLOCKED and report["checks"]["native_quantities"]["status"] == "BLOCKED",
                "unlinked positive and negative history with zero net quantity was accepted")
        tested.append(("unlinked zero-net native history", ["native_quantities"]))
    require(_stock_snapshot() == initial, "corruption checks did not restore stock evidence")
    page = reconcile.read_report(company, verified["id"])
    require(page["status"] == "VERIFIED" and not page["latest"]
            and page["current_control_state"] == "RECONCILIATION_BLOCKED", "historical evidence disappeared")
    with _inserted(company, "GL Entry", [dict(name=_id(), company=outside_company,
                                              voucher_type="Purchase Invoice", voucher_no=entry["parent"])]):
        require(reconcile.reconcile(*args, _id())["status"] == "VERIFIED",
                "unrelated accounting document with a coincident voucher name blocked the target company")

    def latest():
        with connection(read_committed=True):
            return reconcile._latest(company, plan["id"]), signoff._control(company).state

    baseline = latest()
    for obj, attr in ((execution, "_seal"), (signoff, "_update")):
        with patch.object(obj, attr, side_effect=RuntimeError("synthetic report transaction failure")):
            denied(RuntimeError, lambda: reconcile.reconcile(*args, _id()), "synthetic report transaction failure")
        require(latest() == baseline, "failed report survived an incomplete transaction")
    original_commit = reconcile._commit

    def lose_response(db):
        original_commit(db)
        raise OSError("synthetic reconciliation COMMIT response lost")

    with patch.object(reconcile, "_commit", lose_response):
        recovered = reconcile.reconcile(*args, _id())
    require(recovered["replay"] and recovered["status"] == "VERIFIED"
            and latest() == (recovered["id"], "RECONCILED"), "COMMIT did not recover the durable report")
    same = _id()
    barrier = Barrier(2)
    site = frappe.local.site

    def worker():
        with session(site, actor, company):
            frappe.conf[item.SETTINGS] = _settings()
            barrier.wait(timeout=15)
            return reconcile.reconcile(*args, same)

    with ThreadPoolExecutor(max_workers=2) as pool:
        workers = [pool.submit(worker) for _ in range(2)]
        outcomes = [task.result(timeout=180) for task in workers]
    require(len({report["digest"] for report in outcomes}) == 1 and sum(report["replay"] for report in outcomes) == 1,
            "concurrent report duplicated")
    for name in ("executor", "signer", "freezer"):
        _as(actors, name)
        denied(frappe.PermissionError, lambda: reconcile.reconcile(*args, _id()), "access is denied")
        denied(frappe.PermissionError, lambda: reconcile.read_report(company, verified["id"]), "access is denied")
    _as(actors, "reconciler")
    require(policy.granted_operations() == {policy.Operation.OPENING_RECONCILE}, "reconciliation granted additional roles")
    denied(frappe.PermissionError, lambda: reconcile.reconcile(outside_company, *args[1:], _id()), "access is denied")
    denied(frappe.PermissionError, lambda: execution.execute_group(*args, group, _id()), "access is denied")
    denied(frappe.PermissionError, lambda: signoff.sign(company, _id(), plan["id"], plan["digest"], NOTE), "access is denied")
    denied(frappe.PermissionError, lambda: service.download(reference["task"], file_id), "access is denied")
    for mode in (policy.Mode.SELECTED, policy.Mode.NONE, policy.Mode.ALL):
        frappe.set_user("Administrator")
        warehouse_ids = sorted({row["warehouse"] for row in stored["evidence"]["buckets"].values()})
        set_scope(actor, company, mode, warehouse_ids if mode == policy.Mode.SELECTED else ())
        if mode == policy.Mode.ALL:
            frappe.db.set_value("User", actor, "enabled", 0)
        frappe.db.commit()
        _as(actors, "reconciler")
        denied(frappe.PermissionError, lambda: reconcile.reconcile(*args, _id()), "access is denied")
    frappe.set_user("Administrator")
    frappe.db.set_value("User", actor, "enabled", 1)
    frappe.db.commit()
    _as(actors, "executor")
    require(execution.recover_group(*args, group, _id())["group_status"] == "COMMITTED",
            "completed history became unavailable")
    _as(actors, "signer")
    denied(f.Error, lambda: signoff.create_plan(company, _id(), stored["evidence"]["t0_approval"]), "OPENING_COMPANY_PLAN_EXISTS")
    denied(f.Error, lambda: signoff.sign(company, _id(), plan["id"], plan["digest"], NOTE), "OPENING_PLAN_INACTIVE")
    require(_stock_snapshot() == initial, "reconciliation or historical recovery changed quantity")
    print(f"V1-17C blocked committed fault fixtures: {tested}. Atomic rollback, concurrent replay and permission checks passed.", flush=True)


def restore_verify(fixture):
    company, plan, actor, original = (fixture[key] for key in ("company", "plan", "actor", "report"))
    frappe.set_user(actor)
    frappe.conf[item.SETTINGS] = _settings()
    before = reconcile.read_report(company, original, limit=100)
    fresh = reconcile.reconcile(company, plan["id"], plan["digest"], _id())
    after = reconcile.read_report(company, fresh["id"], limit=100)
    require(fresh["status"] == "VERIFIED" and fresh["previous"] == original
            and all(before[field] == after[field] for field in ("metadata", "facts", "entries", "summary")),
            "restored reconciliation does not match frozen and actual facts")
    for category in reconcile.CATEGORIES:
        head = reconcile.read_report(company, original, category=category, limit=1)
        for offset in range(0, head["total"], 100):
            pages = [reconcile.read_report(company, identity, category=category, offset=offset, limit=100)
                     for identity in (original, fresh["id"])]
            require(pages[0]["entries"] == pages[1]["entries"], f"restored {category} differs at {offset}")
    from hashlib import sha256

    from haxpower_v1.inventory.read.query import Page
    from haxpower_v1.inventory.read.service import inventory_data
    from haxpower_v1.reporting import exports

    frappe.set_user(fixture["exporter"])
    result, _ = inventory_data("ledger", {"company": company, "action": execution.ACTION}, Page.parse(page_size=100))
    require(result["total"] == fixture["movements"], "restored employee ledger quantity facts differ")
    _, payload = exports.download(fixture["export"])
    require(sha256(payload).hexdigest() == fixture["export_digest"], "restored private export bytes differ")
    denied(frappe.PermissionError, lambda: reconcile.read_report(company, fresh["id"]), "access is denied")
    frappe.set_user(fixture["executor"])
    denied(frappe.PermissionError, lambda: execution.execute_group(
        company, plan["id"], plan["digest"], fixture["first_group"], _id(),
    ), "access is denied")
    print(f"V1-17C restored evidence: buckets={after['total']} original={before['digest']} "
          f"current={after['digest']} facts={after['facts']['actual']}", flush=True)


def prepare_restore(fixture, *, movement_count):
    from hashlib import sha256

    from haxpower_v1.reporting import exports

    company = fixture["company"]
    frappe.set_user("Administrator")
    employee, _ = synthetic_user(_id()[:8], "opening-scale-export", policy.Operation.INVENTORY_READ,
                                 policy.Operation.EXPORT)
    set_scope(employee, company, policy.Mode.ALL)
    frappe.db.commit()
    with connection(read_committed=True):
        control = signoff._control(company)
        completed, _ = signoff._sealed(signoff.DECISION, control.first_group, company, execution.GROUP)
    frappe.set_user(employee)
    exported = exports.generate("ledger", {"company": company, "action": execution.ACTION})
    require(exported["status"] == "Ready" and exported["rows"] == movement_count, "scale export is incomplete")
    _, content = exports.download(exported["export_id"])
    return dict(fixture, export=exported["export_id"], exporter=employee, export_digest=sha256(content).hexdigest(),
                movements=movement_count, first_group=completed["group"], executor=completed["actor"])


def query_opening(company, data, movement_count):
    from io import BytesIO

    from openpyxl import load_workbook
    from haxpower_v1.catalog import history
    from haxpower_v1.inventory.read.query import Page
    from haxpower_v1.inventory.read.service import inventory_data, product_data
    from haxpower_v1.reporting import exports

    frappe.set_user("Administrator")
    employee, _ = synthetic_user(_id()[:8], "opening-read-export", policy.Operation.PRODUCT_READ,
                                 policy.Operation.INVENTORY_READ, policy.Operation.EXPORT)
    set_scope(employee, company, policy.Mode.ALL)
    frappe.db.commit()
    frappe.set_user(employee)
    page = Page.parse(page_size=100)
    base = {"company": company}
    stock_view, _ = inventory_data("stock", base, page)
    all_stock, _ = inventory_data("stock", base | {"include_zero": True}, page)
    require(stock_view["total"] <= all_stock["total"] and all(Decimal(row["physical"]) > 0 for row in stock_view["rows"]),
            "default stock view did not filter empty SKUs")
    distribution, _ = inventory_data("distribution", base, page)
    batch_view, _ = inventory_data("batches", base, page)
    require(distribution["total"] and any(row.get("batch_id") is None for row in batch_view["rows"]),
            "physical distribution or NO_BATCH projection is missing")
    transit, _ = inventory_data("transit", base, page)
    require(transit["total"] == 0, "physical opening leaked into transit")
    identifiers = frappe.get_all(IDENTIFIER, filters={"kind": "LEGACY"}, fields=["parent", "value", "legacy_v1"])
    plans_skus = {row["sku"] for row in data["buckets"].values()}
    sample = next(row for row in identifiers if row.parent in plans_skus)
    historical_code = history.decode(sample.legacy_v1)["value"] if sample.legacy_v1 else sample.value
    products, _ = product_data({"query": historical_code}, page)
    require(any(row["id"] == sample.parent for row in products["rows"]), "legacy SKU search lost a real opening SKU")
    exported = exports.generate("ledger", base | {"action": execution.ACTION})
    require(exported["status"] == "Ready" and exported["rows"] == movement_count, "opening ledger export lost rows")
    _, content = exports.download(exported["export_id"])
    workbook = load_workbook(BytesIO(content), read_only=True)
    try:
        require(sum(1 for _ in workbook.active.iter_rows()) == movement_count + 1, "opening workbook row count differs")
    finally:
        workbook.close()
    frappe.set_user("Administrator")
    set_scope(employee, company, policy.Mode.NONE)
    frappe.db.commit()
    frappe.set_user(employee)
    denied(frappe.PermissionError, lambda: exports.download(exported["export_id"]), "access is denied")
    print("V1-17C query and export: genuine opening stock, legacy SKU search, physical distribution, NO_BATCH, "
          "zero filtering, ledger workbook, and revoked download verified.", flush=True)
