"""Probe the locked native opening paths on a disposable V1 CI site."""

import os
from pathlib import Path
import sys
from traceback import extract_tb
from datetime import timedelta
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from access_probe import synthetic_user
from formal_catalog_probe import _ensure_native_units
from bench import check_targets
from identity import identity, require
from probe import identity_evidence
from opening_probe import (NOTE, _all, _as, _catalog_subset, _count_book, _id, _review_choices,
                           _settings, _setup, _source_book, _step)
from opening_signoff_probe import _configure, _freeze_empty, _now, _ref, _round_trip, _stock_snapshot, _users
from stock_probe import actor_session

from haxpower_v1.access.config import set_scope
from haxpower_v1.access.policy import Mode, Operation as OP
from haxpower_v1.adapters.erpnext import item, receipt as native_receipt, stock_entry, transfer as native_transfer
from haxpower_v1.approval import service as approval_service
from haxpower_v1.catalog.sku_persistence import SKU
from haxpower_v1.catalog.initial_configuration import initialize
from haxpower_v1.inventory.batch.dto import BatchKind
from haxpower_v1.inventory.batch.persistence import MAPPING
from haxpower_v1.inventory.operations.dto import Line
from haxpower_v1.inventory.operations.transaction import adapter_transaction, connection
from haxpower_v1.inventory.read.facts import Facts
from haxpower_v1.inventory.receipt import service as receipt
from haxpower_v1.inventory.receipt.dto import ReceiptDraftInput, ReceiptLineInput, SubmitReceipt
from haxpower_v1.inventory.transfer import service as transfer
from haxpower_v1.inventory.transfer.dto import DispatchTransfer, TransferDraftInput, TransferLineInput
from haxpower_v1.opening_inventory import demo, formats as f, service, signoff
from haxpower_v1.opening_inventory.targets import Targets
from haxpower_v1.warehouse import service as warehouse
from haxpower_v1.warehouse.persistence import LOCATION, WAREHOUSE

def post_opening(company, sku, unit, mapping, location, t0, quantities):
    lines = tuple(
        Line(_id(), index, sku, str(qty), unit, BatchKind.BATCH, mapping, target=location)
        for index, qty in enumerate(quantities, start=1)
    )
    bucket = stock_entry.Bucket(company, sku, location, BatchKind.BATCH, mapping)
    plan = SimpleNamespace(
        command=SimpleNamespace(company=company, document_id=_id(), lines=lines),
        locations={location: frappe.db.get_value(LOCATION, location, "native_warehouse", as_dict=True)},
        target_demand={bucket: sum(quantities)},
    )
    get_doc = frappe.get_doc

    def opening_doc(*args, **kwargs):
        if kwargs.get("doctype") == stock_entry.ENTRY:
            kwargs["is_opening"] = "Yes"
        return get_doc(*args, **kwargs)

    # Exercise the existing adapter; change only the submitted header and clock.
    with (
        patch.object(native_receipt, "now_datetime", return_value=t0.replace(tzinfo=None)),
        patch.object(frappe, "get_doc", opening_doc),
    ):
        links = native_receipt.post(plan, rate=Decimal(0), allow_gl=False)
    parent = links[0].parent_id
    opening, date, time, explicit = frappe.db.get_value(
        stock_entry.ENTRY, parent, ("is_opening", "posting_date", "posting_time", "set_posting_time"),
    )
    require(
        (opening, date, time, explicit) == (
            "Yes", t0.date(), timedelta(hours=t0.hour, minutes=t0.minute, seconds=t0.second), 1,
        ),
        "native header changed the approved timestamp",
    )
    sles = frappe.db.get_values(stock_entry.SLE, {"voucher_no": parent},
                                ("posting_datetime", "actual_qty", "valuation_rate", "stock_value"))
    require(sorted(qty for _, qty, _, _ in sles) == sorted(quantities)
            and all(at == t0.replace(tzinfo=None) and rate == value == 0 for at, _, rate, value in sles),
            "native quantity, valuation, or timestamp differed")
    for doctype in ("GL Entry", "Payment Ledger Entry", "Repost Item Valuation"):
        require(not frappe.db.exists(doctype, {"voucher_no": parent}), f"unexpected {doctype} side effect")


def expect_repost(call):
    try:
        call()
    except frappe.PermissionError as error:
        frames = [frame.name for frame in extract_tb(error.__traceback__)]
        require("repost_future_sle_and_gle" in frames and "guard_repost" in frames, str(frames))
        print("Native denial:", " -> ".join(name for name in frames if "repost" in name), flush=True)
    else:
        raise AssertionError("same-T0 Item and leaf warehouse overlap was not blocked")


def run(*, architecture=False):
    project = os.environ["HP_V1_PROJECT"]
    site, _ = identity(project)
    require(project.startswith("haxpower-v1-ci-") and site == os.environ["HP_V1_SITE"]
            and check_targets(site), "disposable V1 CI site required")
    frappe.init(site=site, sites_path=str(Path.cwd()))
    try:
        frappe.connect()
        identity_evidence(site)
        with patch.dict(frappe.conf, {"max_queued_jobs": 10000, "throttle_user_limit": 256}):
            probe(architecture=architecture)
    finally:
        frappe.destroy()


def probe(*, architecture=False):
    frappe.set_user("Administrator")
    _ensure_native_units()
    tag = _id()[:8]
    company, positions, locations, actors = _setup(tag)
    dataset = f"opening-t0-{tag}"
    tables = demo.sources(size=24, anomalies=False)
    source = next(row for row in tables[f.STOCK] if (row["warehouse_id"], row["wh_area_id"]) == ("W1", "L2"))
    source = dict(source, id="TRANSIT-SYNTHETIC", product_no="Opening transport fixture", quantity="5")
    first, second = locations["L2"], locations["L4"]
    unit = source["unit"]
    selection = {"mode": "BATCH", "batchNo": source["product_no"]}
    t0 = _now() - timedelta(minutes=2)
    earlier = t0 - timedelta(seconds=1)
    _configure(t0)
    with patch.dict(frappe.conf, {item.SETTINGS: _settings()}):
        initialize()
        _users(company, actors)
        parent = frappe.db.get_value(WAREHOUSE, frappe.db.get_value(LOCATION, first, "warehouse"), "native_parent")
        warehouse.provision_system_transit(company=company, native_parent=parent, warehouse_code="TRANSIT",
                                           location_code="TRANSIT", display_name="Synthetic verified transfer")
        worker, _ = synthetic_user(tag, "t0-transit-worker", OP.RECEIVE, OP.TRANSFER, OP.APPROVE)
        set_scope(worker, company, Mode.ALL)
        frappe.db.commit()
        _as(actors, "operator")
        _catalog_subset(dataset, [source])
        frappe.db.rollback()
        sku, _ = Targets(company, {}).source_sku(dataset + "/DEMO", source["material_id"])
        sku_code = frappe.db.get_value(SKU, sku, "code")
        leaf = frappe.db.get_value(LOCATION, first, "native_warehouse")

        def approve_if_required(result):
            if result.status == "Pending Approval":
                return approval_service.approve(approval_service.Decision(
                    company, result.document_id, result.submission_id, result.revision, _id(), NOTE,
                ))
            return result

        with actor_session(worker, company):
            with receipt.synthetic_candidate(company, limits={unit: "100"}):
                draft = receipt.create_draft(ReceiptDraftInput(company, (ReceiptLineInput(sku, first, selection, "5", unit),)))
                with patch.object(native_receipt, "now_datetime", return_value=earlier.replace(tzinfo=None)):
                    approve_if_required(receipt.submit(SubmitReceipt(draft, _id())))
            with transfer.synthetic_candidate(company, limits={unit: "100"}):
                draft = transfer.create_draft(TransferDraftInput(company, (
                    TransferLineInput(sku, first, second, selection, "5", unit),
                ), NOTE))
                ready = approve_if_required(transfer.submit(DispatchTransfer(draft, _id())))
                with patch.object(native_transfer, "now_datetime", return_value=t0.replace(tzinfo=None)):
                    transfer.dispatch(DispatchTransfer(replace(draft, revision=ready.revision), _id()))
        frappe.db.rollback()
        owned, = Facts(company).transfers
        print("Native receipt and transfer prepared", flush=True)
        require(owned["remaining"] == "5", "native in-transit quantity differs")
        history = frappe.db.get_values(stock_entry.SLE, {"company": company, "warehouse": leaf},
                                       ("posting_datetime", "actual_qty"), order_by="posting_datetime")
        require(tuple(sorted(history)) == ((earlier.replace(tzinfo=None), 5), (t0.replace(tzinfo=None), -5)), str(history))
        _as(actors, "operator")
        task = service.create(_id(), company, [first], "BLIND", dataset=dataset, source_company="DEMO")
        task = _step(service.ingest_legacy, task, [("transport.xlsx", _source_book(dict(tables, **{f.STOCK: [source]})))])
        _as(actors, "reviewer")
        task = _step(service.bind_positions, task,
                     [position for position in positions if position["source_id"] in {"W1", "L2"}])
        key, = service.inspect_sources(task["task"])["entries"]
        task = _step(service.review_sources, task, {key: dict(action="TRANSIT", reason=NOTE)}, batch_field_reason=NOTE)
        _as(actors, "operator")
        task = _step(service.start_count, task, NOTE)
        _as(actors, "counter")
        discovery = dict(discovery_key=_id(), sku_code=sku_code, location_id=first, batch_type="BATCH",
                         batch_no=selection["batchNo"], unit=unit, actual="3", counted_at=t0.isoformat(),
                         counter=actors["counter"])
        task = _step(service.upload_count, task, "physical.xlsx", _count_book(task, "BLIND", [discovery]))
        task = _step(service.submit, task, {first: NOTE})
        _as(actors, "reviewer")
        proof = dict(outcome="HANDOFF", transfer=owned["document_id"], line=owned["line_id"], batch_type="BATCH",
                     batch_no=selection["batchNo"], quantity="5", custodian=actors["counter"],
                     reference=NOTE, evidence=NOTE)
        task = _step(service.review_exclusions, task, {key: proof})
        approved = _step(service.approve, task, rows={}, buckets=_review_choices(_all(service.inspect_review, task)),
                         scope_reason=NOTE, transit={"state": "EXCLUDED_WITH_HANDOFF", "reason": NOTE})
        _as(actors, "freezer")
        frozen = _ref(_step(service.freeze, approved))
        empties = _ref(_freeze_empty(company, set(locations.values()) - {first}, actors))
        print("Positive physical freeze and empty coverage prepared", flush=True)
        _as(actors, "authority")
        with patch.dict(frappe.conf, {"hp_v1_opening_site_config_approvers": [actors["authority"]]}):
            with connection(read_committed=True):
                current = signoff._control(None)
            signoff.approve_configuration(None, _id(), NOTE, expected_previous=current.configuration if current else None)
            signoff.approve_configuration(company, _id(), NOTE)
        references = [frozen, empties]
        confirmations = {frozen["task"]: {actors["counter"]: dict(user=actors["counter"], evidence=NOTE)}}
        if architecture:
            verify_architecture(company, actors, references, confirmations, t0, earlier, sku, first)
            return
        approval = signoff.approve_t0(
            company, _id(), references, t0.isoformat(), approval_reference=NOTE,
            movement_control=NOTE, held_since=earlier.isoformat(), confirmations=confirmations,
        )
        _as(actors, "signer")
        plan = signoff.create_plan(company, _id(), approval["id"])
        require(plan["groups"] == plan["buckets"] == 1, str(plan))
        signoff.sign(company, _id(), plan["id"], plan["digest"], NOTE)
        stored, _ = _round_trip(company, plan)
        group, = stored["evidence"]["groups"]
        _as(actors, "executor")
        require(signoff.execution_readiness(company, plan["id"], plan["digest"], group)["status"] == "PRE_EXECUTION_VERIFIED",
                "existing transactional preflight did not accept the signed plan")
        before = _stock_snapshot()
        with connection(read_committed=True) as db:
            signoff.validate_execution_in_transaction(db, company, plan["id"], plan["digest"], group)
            mapping = frappe.db.get_value(MAPPING, {"sku": sku, "original_text": selection["batchNo"]}, "name")
            with adapter_transaction(db, native_orm=True):
                post_opening(company, sku, unit, mapping, locations["L5"], t0, (60000, 50001))
                post_opening(company, sku, unit, mapping, locations["L7"], t0, (3,))
                print("Two disjoint leaves shared exact T0, including one 110001-unit bucket", flush=True)
            with adapter_transaction(db, native_orm=True):
                expect_repost(lambda: post_opening(company, sku, unit, mapping, locations["L5"], t0, (1,)))
            db.rollback()
        require(before == _stock_snapshot(), "control transactions changed stock or audit facts")
        with connection(read_committed=True) as db:
            signed = signoff.validate_execution_in_transaction(db, company, plan["id"], plan["digest"], group)
            data = signed["evidence"]
            bucket, = data["buckets"].values()
            require((bucket["sku"], bucket["location"], bucket["batch"]["batchNo"], bucket["total"])
                    == (sku, first, selection["batchNo"], "3") and len(data["baseline"]["handoffs"]) == 1,
                    "signed plan does not match the native reproduction")
            with adapter_transaction(db, native_orm=True):
                expect_repost(lambda: post_opening(company, sku, unit, mapping, first, t0, (3,)))
            print("Signed plan with legal handoff and physical opening blocked at exact T0:", t0.isoformat(), flush=True)
            db.rollback()
        with connection(read_committed=True):
            candidate = frappe.get_doc(
                doctype="Stock Reconciliation", name=_id(), company=company, purpose="Opening Stock",
                posting_date=t0.date(), posting_time=t0.time(), set_posting_time=1,
            )
            candidate.append("items", dict(item_code=frappe.db.get_value(SKU, sku, "native_item"),
                                           warehouse=leaf, qty=3, valuation_rate=0, allow_zero_valuation_rate=1))
            try:
                candidate.validate_opening_stock()
            except frappe.ValidationError as error:
                require("already have stock transactions" in str(error), str(error))
                print("Stock Reconciliation / Opening Stock rejected by native existing-ledger validation", flush=True)
            else:
                raise AssertionError("Stock Reconciliation accepted the existing dispatch source ledger")
        require(before == _stock_snapshot(), "opening attempt left persistent stock or audit changes")
        print("Fresh independent connection confirms native and domain facts unchanged", flush=True)
        return dict(company=company, plan=plan, group=group, actors=actors, references=references,
                    confirmations=confirmations, t0=t0.isoformat(), earlier=earlier.isoformat(),
                    sku=sku, first=first)


def verify_legacy(fixture):
    from datetime import datetime

    from formal_catalog_probe import denied
    from haxpower_v1.opening_inventory import execution

    company, actors, plan = (fixture[key] for key in ("company", "actors", "plan"))
    identity, checksum = plan["id"], plan["digest"]
    with patch.dict(frappe.conf, {item.SETTINGS: _settings()}):
        _as(actors, "signer")
        page = signoff.review_plan(company, identity, checksum, category="BUCKETS")
        require(page["current"] and page["digest"] == checksum and page["entries"][0]["quantity"] == "3",
                "upgrade rewrote historical signed evidence")
        before = _stock_snapshot()
        _as(actors, "executor")
        denied(f.Error, lambda: execution.execute_group(company, identity, checksum, fixture["group"], _id()),
               "OPENING_T0_NOT_AFTER_NATIVE_BASELINE")
        require(_stock_snapshot() == before, "legacy conflict changed stock facts")
        _as(actors, "signer")
        signoff.revoke(company, _id(), identity, checksum, NOTE)
        completed = verify_architecture(company, actors, fixture["references"], fixture["confirmations"],
                                        datetime.fromisoformat(fixture["t0"]), datetime.fromisoformat(fixture["earlier"]),
                                        fixture["sku"], fixture["first"])
        _as(actors, "signer")
        history = signoff.review_plan(company, identity, checksum, category="BUCKETS")
        require(not history["current"] and history["entries"] == page["entries"],
                "replacement altered frozen history")
    print("V1-17B upgrade: sealed 0.20.0 plan preserved, conflict denied and new signed T0 executed.", flush=True)
    return completed


def verify_architecture(company, actors, references, confirmations, t0, earlier, sku, location):
    from formal_catalog_probe import denied
    from haxpower_v1.opening_inventory import execution, grouping
    from haxpower_v1.inventory import versions

    def approve(at):
        _as(actors, "authority")
        return signoff.approve_t0(company, _id(), references, at.isoformat(),
                                  approval_reference=NOTE, movement_control=NOTE,
                                  held_since=earlier.isoformat(), confirmations=confirmations)["id"]

    for at in (earlier, t0):
        _as(actors, "authority")
        diagnosis = signoff.diagnose_t0(company, references, t0=at.isoformat())
        require(diagnosis["status"] == "BLOCKED" and diagnosis["native_latest"] == signoff._stamp(t0),
                str(diagnosis))
        if at == t0:
            rejected = approve(at)
            _as(actors, "signer")
            denied(f.Error, lambda: signoff.create_plan(company, _id(), rejected),
                   "OPENING_T0_NOT_AFTER_NATIVE_BASELINE")

    new_t0 = t0 + timedelta(seconds=1)
    approved = approve(new_t0)
    _as(actors, "signer")
    plan = signoff.create_plan(company, _id(), approved)
    require(plan["groups"] == plan["buckets"] == 1, str(plan))
    signoff.sign(company, _id(), plan["id"], plan["digest"], NOTE)
    stored, _ = _round_trip(company, plan)
    require(stored["evidence"]["group_rule"] == grouping.RULE, "missing new group rule")
    group, = stored["evidence"]["groups"]
    forbidden = (company, plan["id"], plan["digest"], group)
    for role in ("signer", "signer-selected", "authority"):
        _as(actors, role)
        denied(frappe.PermissionError, lambda: execution.execute_group(*forbidden, _id()), "access is denied")
    _as(actors, "executor")
    with patch.object(frappe.local, "request", object(), create=True):
        denied(frappe.PermissionError, lambda: execution.execute_group(*forbidden, _id()), "access is denied")
    with patch.dict(os.environ, {"HP_V1_PROJECT": "haxpower-v1-dev"}):
        denied(frappe.PermissionError, lambda: execution.execute_group(*forbidden, _id()), "access is denied")
    executor = actors["executor"]
    frappe.set_user("Administrator")
    visible_warehouses = frappe.get_all(WAREHOUSE, filters={"company": company, "kind": "Physical"}, pluck="name")
    for mode, warehouses in ((Mode.SELECTED, visible_warehouses), (Mode.NONE, [])):
        set_scope(executor, company, mode, warehouses)
        frappe.db.commit()
        _as(actors, "executor")
        denied(frappe.PermissionError, lambda: execution.execute_group(*forbidden, _id()), "access is denied")
        frappe.set_user("Administrator")
    set_scope(executor, company, Mode.ALL)
    frappe.db.set_value("User", executor, "enabled", 0)
    frappe.db.commit()
    _as(actors, "executor")
    denied(frappe.PermissionError, lambda: execution.execute_group(*forbidden, _id()), "access is denied")
    frappe.set_user("Administrator")
    frappe.db.set_value("User", executor, "enabled", 1)
    frappe.db.commit()
    _as(actors, "executor")
    with connection(read_committed=True):
        original = Facts(company)
        original_movements = original.movements
        original_transfers = original.transfers
    from opening_recovery_probe import abandon, interrupt_commit, recover_during_stock_transaction, resolve_in_registration_gap
    from haxpower_v1.inventory.operations import persistence as stock

    frappe.set_user("Administrator")
    observer, _ = synthetic_user(_id()[:8], "opening-recovery-peer", OP.OPENING_EXECUTE)
    set_scope(observer, company, Mode.ALL)
    frappe.db.commit()
    _as(actors, "executor")
    initial = _stock_snapshot()

    def check_absent(request, *, other_actor=False):
        if other_actor:
            frappe.set_user(observer)
        try:
            denied(f.Error, lambda: execution.execute_group(*forbidden, _id()), "OPENING_COMMIT_RECOVERY_REQUIRED")
            outcome = execution.recover_group(*forbidden, request)
            require(outcome["group_status"] == "NOT_COMMITTED" and outcome["can_execute"]
                    and outcome["attempts"][-1]["status"] == "ROLLED_BACK"
                    and outcome["attempts"][-1]["actor"] == executor
                    and outcome["attempts"][-1]["confirmed_by"] == frappe.session.user, str(outcome))
        finally:
            frappe.set_user(executor)
        require(_stock_snapshot() == initial, "an interrupted attempt changed stock or audit facts")
        with connection(read_committed=True):
            require(not signoff._control(company).first_group, "pending attempt initialized Company")

    request = _id()
    interrupt_commit(forbidden, request, phase="registration", committed=True)
    check_absent(request, other_actor=True)
    request = _id()
    interrupt_commit(forbidden, request, phase="registration", committed=False)
    absent = execution.recover_group(*forbidden, request)
    require(absent["request_status"] == "NOT_FOUND" and absent["group_status"] == "NOT_COMMITTED", str(absent))
    require(_stock_snapshot() == initial, "failed registration changed inventory facts")

    rolled_back_key = _id()
    interrupt_commit(forbidden, rolled_back_key, phase="stock", committed=False)
    rolled_back = execution.recover_group(*forbidden, rolled_back_key)
    require(rolled_back["request_status"] == "BOUND" and rolled_back["attempts"][-1]["status"] == "ROLLED_BACK",
            str(rolled_back))
    for phase in ("before_stock_transaction", "before_stock_commit"):
        request = _id()
        abandon(forbidden, request, phase)
        check_absent(request, other_actor=True)
    request = _id()
    interrupt_commit(forbidden, request, phase="stock", committed=False, recovery_unavailable=True)
    check_absent(request)
    resolve_in_registration_gap(forbidden, _id(), observer)
    recover_during_stock_transaction(forbidden, _id(), observer)

    request = _id()
    interrupt_commit(forbidden, request, phase="stock", committed=True, recovery_unavailable=True)
    with connection(read_committed=True):
        control = signoff._control(company)
        require(control.state == execution.COMPLETE, "committed attempt did not complete company")
        signer, _ = signoff._sealed(signoff.DECISION, control.signature, company, "SIGN")
        stored_entry, _ = signoff._sealed(signoff.DECISION, execution._group_id(plan["id"], group), company, execution.GROUP)
    frappe.set_user("Administrator")
    account = frappe.get_doc("User", signer["actor"])
    account.remove_roles(OP.OPENING_SIGNOFF.role)
    frappe.db.commit()
    _as(actors, "executor")
    confirmation_before = _stock_snapshot()
    try:
        historical = execution.recover_group(*forbidden, request)
        receipt = historical["receipt"]
        require(receipt["status"] == execution.COMPLETE and historical["request_status"] == "COMMITTED"
                and historical["execution_block"] == "OPENING_SIGNER_PERMISSION_CHANGED" and not historical["can_execute"],
                str(historical))
        require({row["status"] for row in historical["attempts"]} == {"ROLLED_BACK", "COMMITTED"}
                and sum(row["status"] == "COMMITTED" for row in historical["attempts"]) == 1, str(historical))
        different_key = execution.recover_group(*forbidden, _id())
        require(different_key["group_status"] == "COMMITTED" and different_key["request_status"] == "NOT_FOUND"
                and different_key["receipt"] == receipt, str(different_key))
        prior_key = execution.recover_group(*forbidden, rolled_back_key)
        require(prior_key["group_status"] == "COMMITTED" and prior_key["request_status"] == "BOUND"
                and [record["status"] for record in prior_key["attempts"] if record["request"] == prior_key["request"]]
                == ["ROLLED_BACK"], str(prior_key))
        frappe.set_user(observer)
        other = execution.recover_group(*forbidden, _id())
        require(other["group_status"] == "COMMITTED" and other["request_status"] == "NOT_FOUND"
                and other["receipt"] == receipt and not other["can_execute"], str(other))
        with connection(read_committed=True):
            confirmation, _ = signoff._sealed(signoff.DECISION, other["confirmation"], company, execution.CONFIRMATION)
            require(confirmation["actor"] == observer and confirmation["original_actor"] == executor
                    and confirmation["attempts"][-1]["request"] == historical["request"]
                    and not frappe.db.exists(signoff.DECISION, other["request"]), str(confirmation))
        frappe.set_user("Administrator")
        frappe.db.set_value("User", observer, "enabled", 0)
        frappe.db.commit()
        frappe.set_user(observer)
        denied(frappe.PermissionError, lambda: execution.recover_group(*forbidden, _id()), "access is denied")

        frappe.set_user("Administrator")
        with connection(read_committed=True):
            row = frappe.db.get_value(stock.LINK, {"operation_id": stored_entry["operation"]}, ("name", "role"))
        changed_link, role = row
        with connection(read_committed=True) as db:
            db.set_value(stock.LINK, changed_link, "role", "Synthetic damaged link", update_modified=False)
            db.commit()
        try:
            _as(actors, "executor")
            denied(f.Error, lambda: execution.recover_group(*forbidden, request), "OPENING_RECOVERY_UNVERIFIABLE")
        finally:
            frappe.set_user("Administrator")
            frappe.db.set_value(stock.LINK, changed_link, "role", role, update_modified=False)
            frappe.db.commit()
    finally:
        frappe.set_user("Administrator")
        frappe.get_doc("User", signer["actor"]).add_roles(OP.OPENING_SIGNOFF.role)
        frappe.db.commit()
    _as(actors, "executor")
    require(_stock_snapshot() == confirmation_before, "historical recovery changed posted facts")
    require(execution.execute_group(*forbidden, request) == receipt
            and execution.execute_group(*forbidden, _id()) == receipt, "committed request did not replay safely")
    with connection(read_committed=True):
        facts = Facts(company)
        require(facts.transfers == original_transfers and sum(facts.balances.values()) == 8,
                "original transit or total quantity changed")
        opening, = [move for move in facts.movements if move.action == execution.ACTION]
        require((opening.bucket.sku_id, opening.bucket.location_id, opening.date, opening.quantity)
                == (sku, location, new_t0.replace(tzinfo=None), 3), str(opening))
        require([move for move in facts.movements if move.action != execution.ACTION] == original_movements,
                "original movement history changed")
        versions.verify(company=company)
    print("V1-17B: equal T0 blocked, later T0 posted 3 physical plus 5 original transit, replay verified.", flush=True)
    print("V1-17B recovery: registration/stock COMMIT loss, unavailable recovery and failure logging, process exit, "
          "different request/actor, real lock race, revoked signer, disabled recoverer and damaged evidence verified.",
          flush=True)
    if hasattr(OP, "OPENING_RECONCILE"):
        from opening_reconciliation_probe import closed, original_receipt_history, recovery_history

        initial_report = closed(company, actors, plan, count=1, zeros=0, physical=3, transit=5)
        original_receipt_history(company, plan)
        frappe.set_user("Administrator")
        frappe.db.set_value("User", observer, "enabled", 1)
        frappe.db.commit()
        _as(actors, "reconciler")
        recovery_history(company, actors, plan, initial_report, historical, observer)
    return dict(company=company, actors=actors, plan=plan)


if __name__ == "__main__":
    run(architecture="--architecture" in sys.argv[1:])
