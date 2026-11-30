"""Reproduce the opening architecture findings using persisted synthetic evidence."""

from contextlib import contextmanager

import frappe

from formal_catalog_probe import denied
from identity import require
from opening_probe import NOTE, _all, _as, _count_book, _count_rows, _decisions, _id, _review_choices, _source_book, _step, _stock_equal
from haxpower_v1.access.config import set_scope
from haxpower_v1.access.policy import Mode, Operation as OP
from haxpower_v1.opening_inventory import formats as f, service
from probe import snapshot

WHEN = "2026-01-02T03:04:05+08:00"
DENIED = "Haxpower access is denied"
NONE = {"state": "NONE", "reason": NOTE}


@contextmanager
def _without(actor, operation):
    current = frappe.session.user
    frappe.set_user("Administrator")
    frappe.db.delete("Has Role", {"parent": actor, "role": operation.role})
    frappe.db.commit()
    frappe.set_user(actor)
    try:
        yield
    finally:
        frappe.set_user("Administrator")
        frappe.get_doc("User", actor).append("roles", {"role": operation.role}).db_insert()
        frappe.db.commit()
        frappe.set_user(current)


def _reference_rows(book, task):
    identity = book["id"]
    name, data = service.download(task, identity)
    return list(f.count((identity, name, data), task, "OPEN").values())


def run(company, dataset, locations, actors, tables, before):
    source = next(row for row in tables[f.STOCK] if row["wh_area_id"] == "L2" and row["warehouse_id"] == "W1")
    outside = next(row for row in tables[f.STOCK] if row["wh_area_id"] == "L7" and row["warehouse_id"] == "W3")
    source = dict(source, product_no="Opening evidence A")
    old = [
        dict(source, id="REV-1", quantity="2"), dict(source, id="REV-2", quantity="3"),
        dict(source, id="REV-3", product_no="Opening mixed", quantity="11"),
        dict(source, id="REV-4", product_no="Opening mixed", quantity="13", unit="unverified"),
        dict(source, id="REV-5", product_no=None, quantity="8", wh_area_id=None),
        dict(outside, id="REV-6", quantity="9"),
        dict(source, id="REV-7", product_no=None, material_id="MISSING", quantity="5"),
    ]
    _as(actors, "operator")
    state = service.create(_id(), company, [locations["L2"]], "OPEN", dataset=dataset, source_company="DEMO")
    task = state["task"]
    state = _step(service.ingest_legacy, state, [("opening-review.xlsx", _source_book(dict(tables, **{f.STOCK: old})))])
    _as(actors, "reviewer")
    proposed, choices = _decisions(state, locations)
    ids = {row["source_id"]: key for key, row in proposed.items()}
    choices[ids["REV-5"]] = {"action": "OUT_OF_SCOPE", "reason": NOTE}
    choices[ids["REV-6"]] = {"action": "OUT_OF_SCOPE", "reason": NOTE}
    state = _step(service.review_sources, state, choices, batch_field_reason=NOTE)
    _as(actors, "operator")
    denied(f.Error, lambda: _step(service.start_count, state, NOTE), "OPENING_SOURCE_DISPOSITION")
    _as(actors, "reviewer")
    state = _step(service.review_sources, state, {ids["REV-5"]: {"action": "INVALID_SOURCE", "reason": NOTE}})
    _as(actors, "operator")
    state = _step(service.start_count, state, NOTE)
    _as(actors, "counter")
    denied(frappe.PermissionError, lambda: service.export_template(task, state["id"]), DENIED)
    _as(actors, "open-basic")
    basic = service.export_template(task, state["id"])
    basic_rows = _reference_rows(basic, task)
    require(any(f.value(row, "old_reference") == "5" for row in basic_rows)
            and not f.count_product_fields({str(i): row for i, row in enumerate(basic_rows)})
            and not basic["product_fields"], "basic OPEN leaked product fields or omitted real reference")
    denied(frappe.PermissionError, lambda: service.export_template(task, state["id"], product=True), DENIED)
    _as(actors, "open-book")
    product = service.export_template(task, state["id"], product=True)
    rows = _reference_rows(product, task)
    require(set(product["product_fields"]) == set(f.PRODUCT_FIELDS)
            and any(all(f.value(row, field) for field in f.PRODUCT_FIELDS) for row in rows),
            "authorized historical code and attribute values were absent")
    with _without(actors["open-book"], OP.PRODUCT_READ):
        denied(frappe.PermissionError, lambda: service.download(task, product["id"]), DENIED)
        service.download(task, basic["id"])
    with _without(actors["open-book"], OP.OPENING_OPEN_BOOK):
        denied(frappe.PermissionError, lambda: service.download(task, basic["id"]), DENIED)
    with _without(actors["open-book"], OP.EXPORT):
        denied(frappe.PermissionError, lambda: service.download(task, product["id"]), DENIED)
    _as(actors, "none")
    denied(frappe.PermissionError, lambda: service.download(task, basic["id"]), DENIED)
    _as(actors, "open-book")
    frappe.set_user("Administrator")
    set_scope(actors["open-book"], company, Mode.NONE)
    frappe.db.commit()
    _as(actors, "open-book")
    denied(frappe.PermissionError, lambda: service.download(task, basic["id"]), DENIED)
    frappe.set_user("Administrator")
    set_scope(actors["open-book"], company, Mode.ALL)
    frappe.db.commit()
    _as(actors, "open-book")

    entries = [{key: cell["value"] for key, cell in row["cells"].items()} for row in rows]
    for row in entries:
        row.update(actual="0", counter="Synthetic counter", counted_at=WHEN, old_reference="999999")
    independent = dict(entries[0], row_key=None, discovery_key=_id(), actual="50",
                       batch_type="BATCH", batch_no="Independent packages")
    entries.extend([independent, dict(independent, discovery_key=_id())])
    payload = _count_book(state, "OPEN", entries)
    entered = _step(service.upload_count, state, "actual.xlsx", payload)
    replay = _step(service.upload_count, entered, "same-content.xlsx", payload)
    require(service.count_view(task)["total"] == 4, "exact workbook replay duplicated rows")
    changed = [dict(row, note="Spreadsheet edited") for row in entries]
    denied(f.Error, lambda: _step(service.upload_count, replay, "stale.xlsx", _count_book(state, "OPEN", changed)),
           "OPENING_TEMPLATE_STALE")
    denied(f.Error, lambda: _step(service.upload_count, replay, "rediscovered.xlsx", _count_book(replay, "OPEN", changed)),
           "OPENING_DISCOVERY_ALREADY_RECORDED")
    accepted_rows = _all(service.count_view, replay)
    revised = _count_rows(accepted_rows)
    for row in revised:
        row.update(actual=accepted_rows[row["row_key"]]["actual"], counter="Synthetic counter", counted_at=WHEN)
    state = _step(service.upload_count, replay, "stable-keys.xlsx", _count_book(replay, "OPEN", revised))
    require(service.count_view(task)["total"] == 4, "stable-key revision created extra physical lines")
    state = _step(service.submit, state, {locations["L2"]: NOTE})

    _as(actors, "reviewer")
    review_view = service.inspect_review(task)
    attached = next(file for file in review_view["files"] if file["name"] == "actual.xlsx")
    require(set(attached["product_fields"]) == set(f.PRODUCT_FIELDS), "raw upload lost actual classification")
    denied(frappe.PermissionError, lambda: service.download(task, attached["id"]), DENIED)
    _as(actors, "product-reviewer")
    denied(frappe.PermissionError, lambda: service.download(task, attached["id"]), DENIED)
    _as(actors, "raw-reviewer")
    require(service.download(task, attached["id"])[1] == payload, "authorized raw file changed")
    _as(actors, "reviewer")

    details = _all(service.inspect_review, state)
    require(all("legacy_sku_code" not in source["source"] for row in details.values() for source in row["sources"]),
            "review projection leaked historical product fields")
    decisions = _review_choices(details)
    do_approve = lambda version, groups=decisions: _step(service.approve, version, rows={}, buckets=groups,
                                                         scope_reason=NOTE, transit=NONE)
    omitted = {key: {field: value for field, value in decision.items() if field != "duplicate_evidence"}
               for key, decision in decisions.items()}
    denied(f.Error, lambda: do_approve(state, omitted), "OPENING_COUNT_DUPLICATE_EVIDENCE")
    denied(f.Error, lambda: do_approve(state), "OPENING_PHYSICAL_DISPOSITION_REQUIRED")
    absent = dict(outcome="ABSENT", location=locations["L2"], observer="Synthetic field observer",
                  observed_at=WHEN, evidence="Field sweep and matching stock labels confirmed that these units were absent")
    decisions_by_source = {
        ids["REV-5"]: absent,
        ids["REV-6"]: dict(absent, outcome="OUTSIDE", location=locations["L7"],
                           evidence="Goods were identified at a verified leaf in the third warehouse"),
        ids["REV-7"]: {"outcome": "UNRESOLVED", "location": locations["L2"],
                       "evidence": "Item labels were found and await catalog verification"},
    }
    state = _step(service.review_exclusions, state, decisions_by_source)
    denied(f.Error, lambda: do_approve(state), "OPENING_PHYSICAL_DISPOSITION_REQUIRED")
    state = _step(service.review_exclusions, state, {ids["REV-7"]: dict(absent, evidence=(
        "Catalog investigation and the follow-up site sweep confirmed a misidentified legacy observation with no goods"
    ))})
    approved = do_approve(state)
    _as(actors, "freezer")
    frozen = _step(service.freeze, approved)
    verified = service.verify_frozen(task, frozen["id"])
    require(verified["status"] == "VALID", "verified OPEN manifest did not validate")
    saved = verified["manifest"]["review"]
    require(saved["source_coverage"][ids["REV-6"]]["outcome"] == "OUTSIDE"
            and saved["source_coverage"][ids["REV-7"]]["observed_quantity"] == "0",
            "physical evidence did not survive freezing")
    by_batch = {group["bucket"]["batch"]["batchNo"]: group["result"] for group in saved["groups"].values()}
    require(by_batch["Opening evidence A"]["reference"] == "5" and by_batch["Opening evidence A"]["actual"] == "0"
            and by_batch["Opening evidence A"]["difference"] == "-5"
            and by_batch["Opening mixed"]["reference"] is None
            and by_batch["Opening mixed"]["trusted_subtotal"] == "11"
            and by_batch["Independent packages"]["actual"] == "100", "reconciliation accepted a forged old total")
    from unittest.mock import patch

    with patch.object(service, "_bindings", side_effect=AssertionError("used a live historical binding")):
        _as(actors, "open-book")
        history = service.export_template(task, frozen["id"], product=True)
        require(any(f.value(row, "old_reference") == "5" for row in _reference_rows(history, task)),
                "historical workbook did not use sealed reference")
        _as(actors, "reviewer")
        service.inspect_review(task, frozen["id"])
        service.export_report(task, frozen["id"])
    no_reference(company, locations["L2"], actors, entries[0])
    _stock_equal(before)
    print("V1-16C review: OPEN old reference, product and download revocation, sealed historical projection, "
          "typed exclusions, stale templates, distinct same-time packages, and exact replay verified.", flush=True)


def no_reference(company, location, actors, entry):
    _as(actors, "operator")
    state = service.create(_id(), company, [location], "BLIND")
    state = _step(service.start_count, state, NOTE)
    _as(actors, "counter")
    row = dict(entry, row_key=None, discovery_key=_id(), actual=None)
    state = _step(service.upload_count, state, "uncounted.xlsx", _count_book(state, "BLIND", [row]))
    state = _step(service.submit, state, {location: NOTE})
    _as(actors, "reviewer")
    approve = lambda version, buckets: _step(service.approve, version, rows={}, buckets=buckets,
                                             scope_reason=NOTE, transit=NONE)
    denied(f.Error, lambda: approve(state, {}), "OPENING_COUNT_INCOMPLETE")
    state = _step(service.revise, state, NOTE)
    _as(actors, "counter")
    key, = _all(service.count_view, state)
    row.update(row_key=key, discovery_key=None, actual="0")
    state = _step(service.upload_count, state, "zero.xlsx", _count_book(state, "BLIND", [row]))
    state = _step(service.submit, state, {location: NOTE})
    _as(actors, "reviewer")
    approved = approve(state, _review_choices(_all(service.inspect_review, state)))
    _as(actors, "freezer")
    frozen = _step(service.freeze, approved)
    evidence = service.verify_frozen(frozen["task"], frozen["id"])
    require(evidence["status"] == "VALID", "explicit zero without reference was blocked")
    group, = evidence["manifest"]["review"]["groups"].values()
    require(group["result"]["actual"] == "0" and group["result"]["comparison"] == "NO_REFERENCE",
            "missing legacy reference was treated as a quantity")


def handoff(company, dataset, locations, actors, tables, *, site=None):
    from access_probe import synthetic_user
    from stock_probe import actor_session
    from transfer_probe import command
    from haxpower_v1.adapters.erpnext import stock_entry as stock
    from haxpower_v1.inventory.read.facts import Facts
    from haxpower_v1.inventory.receipt import service as receipt
    from haxpower_v1.inventory.receipt.dto import ReceiptDraftInput, ReceiptLineInput, SubmitReceipt
    from haxpower_v1.inventory.transfer import service as transfer
    from haxpower_v1.inventory.transfer.dto import TransferLineInput
    from haxpower_v1.opening_inventory.targets import Targets
    from haxpower_v1.warehouse import service as warehouse
    from haxpower_v1.warehouse.persistence import LOCATION, WAREHOUSE

    source = next(row for row in tables[f.STOCK] if row["wh_area_id"] == "L2" and row["warehouse_id"] == "W1")
    source = dict(source, id="TRANSIT-SYNTHETIC", product_no="Opening transport fixture", quantity="5")
    first, second = locations["L2"], locations["L4"]
    selection = {"mode": "BATCH", "batchNo": source["product_no"]}
    frappe.set_user("Administrator")
    parent = frappe.db.get_value(WAREHOUSE, frappe.db.get_value(LOCATION, first, "warehouse"), "native_parent")
    warehouse.provision_system_transit(company=company, native_parent=parent, warehouse_code="TRANSIT",
                                       location_code="TRANSIT", display_name="Synthetic verified transfer")
    worker, _ = synthetic_user(_id()[:8], "opening-transit-fixture", OP.RECEIVE, OP.TRANSFER)
    set_scope(worker, company, Mode.ALL)
    for kind, add_to_transit in ((stock.TRANSFER, 0), (stock.DISPATCH_TYPE, 1)):
        if not frappe.db.exists("Stock Entry Type", kind):
            frappe.get_doc(doctype="Stock Entry Type", purpose=stock.TRANSFER,
                           add_to_transit=add_to_transit, is_standard=int(not add_to_transit)).insert(set_name=kind)
    frappe.db.commit()
    sku, _ = Targets(company, {}).source_sku(dataset + "/DEMO", source["material_id"])
    unit = source["unit"]
    limits = {unit: "100"}
    # Existing native transfer fixture established before the opening comparison.
    with actor_session(worker, company):
        with receipt.synthetic_candidate(company, limits=limits):
            draft = receipt.create_draft(ReceiptDraftInput(company, (ReceiptLineInput(sku, first, selection, "5", unit),)))
            receipt.submit(SubmitReceipt(draft, _id()))
        with transfer.synthetic_candidate(company, limits=limits):
            transfer.dispatch(command(company, TransferLineInput(sku, first, second, selection, "5", unit)))
    frappe.db.rollback()
    owned, = Facts(company).transfers
    require(owned["remaining"] == "5", "verified transportation fixture was not established")
    before = snapshot()

    def freeze_handoff(source):
        _as(actors, "operator")
        task = service.create(_id(), company, [first], "BLIND", dataset=dataset, source_company="DEMO")
        task = _step(service.ingest_legacy, task, [("transport.xlsx", _source_book(dict(tables, **{f.STOCK: [source]})))])
        _as(actors, "reviewer")
        key, = service.inspect_sources(task["task"])["entries"]
        task = _step(service.review_sources, task, {key: dict(action="TRANSIT", reason=NOTE)}, batch_field_reason=NOTE)
        _as(actors, "operator")
        task = _step(service.start_count, task, NOTE)
        _as(actors, "counter")
        task = _step(service.submit, task, {first: NOTE})
        _as(actors, "reviewer")
        approve = lambda version: _step(service.approve, version, rows={}, buckets={}, scope_reason=NOTE,
                                        transit={"state": "EXCLUDED_WITH_HANDOFF", "reason": NOTE})
        denied(f.Error, lambda: approve(task), "OPENING_PHYSICAL_DISPOSITION_REQUIRED")
        proof = dict(outcome="HANDOFF", transfer=owned["document_id"], line=owned["line_id"], batch_type="BATCH",
                     batch_no=source["product_no"], quantity="5", custodian="Synthetic receiving custodian",
                     reference="Synthetic handoff receipt", evidence="Reconciled dispatch and outstanding receipt in the verified transfer")
        task = _step(service.review_exclusions, task, {key: dict(proof, line=_id())})
        denied(f.Error, lambda: approve(task), "OPENING_TRANSIT_UNVERIFIED")
        task = _step(service.review_exclusions, task, {key: proof})
        approved = approve(task)
        _as(actors, "freezer")
        frozen = _step(service.freeze, approved)
        result = service.verify_frozen(task["task"], frozen["id"])
        require(result["status"] == "VALID" and result["manifest"]["review"]["handoffs"] == [key]
                and result["coverage"]["company_readiness"] == "NOT_EVALUATED"
                and result["coverage"]["handoff_count"] == 1 and not result["manifest"]["review"]["groups"],
                "handoff was not kept separate from physical readiness")
        return result

    result = freeze_handoff(source)
    _stock_equal(before)
    if site:
        from opening_signoff_probe import verify_handoff

        missing = freeze_handoff(dict(source, id=None))
        verify_handoff(company, locations, first, actors, result, missing)
        _stock_equal(before)
    print("V1-16C review: unsupported TRANSIT rejected and verified native handoff preserved without quantity changes.",
          flush=True)


def _freeze_sources(company, dataset, scope, actors, book, dispositions, *, discovery=None):
    """Prepare, audit and freeze the supplied workbook through the regular services."""
    _as(actors, "operator")
    state = service.create(_id(), company, sorted(scope), "BLIND", dataset=dataset, source_company="DEMO")
    state = _step(service.ingest_legacy, state, [("company-review.xlsx", book)])
    _as(actors, "reviewer")
    candidates = _all(service.inspect_sources, state)
    assigned = {}
    for (key, candidate), (action, _) in zip(sorted(candidates.items()), dispositions, strict=True):
        decision = dict(action=action, reason=NOTE)
        if action == "INCLUDE":
            decision.update(acknowledge=candidate["issues"], batch=candidate["batch"], reference=True)
        assigned[key] = decision
    state = _step(service.review_sources, state, assigned, batch_field_reason=NOTE)
    _as(actors, "operator")
    state = _step(service.start_count, state, NOTE)
    _as(actors, "counter")
    entries = [dict(row, actual="3") for row in _count_rows(_all(service.count_view, state))]
    if discovery:
        entries.append(dict(discovery, discovery_key=_id()))
    if entries:
        state = _step(service.upload_count, state, "physical.xlsx", _count_book(state, "BLIND", entries))
    counted = _all(service.count_view, state)
    state = _step(service.submit, state, {location: NOTE for location in scope})
    _as(actors, "reviewer")
    physical = {}
    for key, (_, outcome) in zip(sorted(candidates), dispositions, strict=True):
        if outcome:
            physical[key] = dict(outcome, evidence=NOTE)
            if outcome["outcome"] == "COVERED":
                physical[key]["row"], = counted
    if physical:
        state = _step(service.review_exclusions, state, physical)
    approved = _step(service.approve, state, rows={}, buckets=_review_choices(_all(service.inspect_review, state)),
                     scope_reason=NOTE, transit=NONE)
    _as(actors, "freezer")
    frozen = _step(service.freeze, approved)
    verified = service.verify_frozen(frozen["task"], frozen["id"])
    require(verified["status"] == "VALID", "source disposition fixture was not accepted by V1-16C")
    return verified


def company_dispositions(company, dataset, locations, actors, tables):
    from datetime import timedelta

    from opening_signoff_probe import _freeze_empty, _now, _ref, _stock_snapshot
    from haxpower_v1.opening_inventory import signoff

    local, remote = locations["L2"], locations["L7"]
    source = next(row for row in tables[f.STOCK] if row["wh_area_id"] == "L2" and row["warehouse_id"] == "W1")
    other = next(row for row in tables[f.STOCK] if row["wh_area_id"] == "L7" and row["warehouse_id"] == "W3")
    source = dict(source, id=None, product_no="Company physical fixture")
    outside = dict(other, id=None, product_no="Company outside fixture")
    rest = set(locations.values()) - {local}
    observed = {"observer": "Synthetic field observer", "observed_at": WHEN}
    absent = dict(observed, outcome="ABSENT", location=local)
    external = dict(observed, outcome="OUTSIDE", location=remote)
    covered = {"outcome": "COVERED"}

    def book(*rows):
        return _source_book(dict(tables, **{f.STOCK: list(rows)}))

    def discovery(row, location):
        from haxpower_v1.opening_inventory.targets import Targets
        from haxpower_v1.catalog.sku_persistence import SKU

        sku, _ = Targets(company, {}).source_sku(dataset + "/DEMO", row["material_id"])
        return dict(sku_code=frappe.db.get_value(SKU, sku, "code"), location_id=location, batch_type="BATCH",
                    batch_no=row["product_no"], unit=row["unit"], actual="3",
                    counted_at=WHEN, counter="Synthetic physical counter")

    def freeze(scope, payload, *decisions, count=None):
        return _freeze_sources(company, dataset, scope, actors, payload, decisions, discovery=count)

    before = _stock_snapshot()
    empty = _ref(_freeze_empty(company, rest, actors))
    missing_book = book(outside)
    missing_outside = freeze({local}, missing_book, ("OUT_OF_SCOPE", external))
    missing_covered = freeze(rest, missing_book, ("INVALID_SOURCE", covered), count=discovery(outside, remote))
    unrelated = freeze(rest, book(dict(outside, comments="Different workbook")), ("INVALID_SOURCE", covered),
                       count=discovery(outside, remote))
    duplicate = freeze({local}, book(source, dict(source, comments="Second physical claim")),
                       ("INVALID_SOURCE", covered), ("INVALID_SOURCE", covered), count=discovery(source, local))
    missing_absent = freeze({local}, book(source), ("INVALID_SOURCE", absent))
    valid = dict(outside, id="COMPANY-OUTSIDE")
    valid_outside = freeze({local}, book(valid), ("OUT_OF_SCOPE", external))
    counted_elsewhere = freeze(rest, book(dict(valid, comments="Independent export")), ("INCLUDE", None))

    def approve(*manifests, other_refs=()):
        refs = list(other_refs)
        confirmations = {}
        for checked in manifests:
            manifest = checked["manifest"]
            task = manifest["task"]
            refs.append(dict(task=task, version=manifest["id"], digest=checked["digest"]))
            labels = {line["counter"] for line in manifest["counts"].values() if line["actual"] is not None}
            labels.update(row["observer"] for row in manifest["review"]["source_coverage"].values() if "observer" in row)
            confirmations[task] = {label: dict(user=actors["counter"], evidence=NOTE) for label in labels}
        _as(actors, "authority")
        result = signoff.approve_t0(
            company, _id(), refs, (_now() + timedelta(minutes=20)).isoformat(), approval_reference=NOTE,
            movement_control=NOTE, held_since=WHEN, confirmations=confirmations,
        )
        _as(actors, "signer")
        return result["id"]

    for manifest, code in ((missing_outside, "OPENING_COMPANY_OUTSIDE_UNVERIFIED"),
                           (duplicate, "OPENING_COMPANY_DUPLICATE_PHYSICAL_CLAIM")):
        approved = approve(manifest, other_refs=[empty])
        require(signoff.readiness(company, approved)["dimensions"]["exclusions"]["code"] == code,
                "missing legacy ID bypassed company disposition checks")
        denied(f.Error, lambda: signoff.create_plan(company, _id(), approved), code)

    approved = approve(missing_outside, unrelated)
    denied(f.Error, lambda: signoff.create_plan(company, _id(), approved), "OPENING_COMPANY_OUTSIDE_UNVERIFIED")

    for manifests, refs in (((missing_absent,), [empty]), ((missing_outside, missing_covered), []),
                            ((valid_outside, counted_elsewhere), [])):
        approved = approve(*manifests, other_refs=refs)
        plan = signoff.create_plan(company, _id(), approved)
        require(signoff.readiness(company, approved)["dimensions"]["exclusions"]["status"] == "VERIFIED",
                "reviewed company disposition was rejected")
        signoff.revoke(company, _id(), plan["id"], plan["digest"], NOTE)

    require(_stock_snapshot() == before, "company disposition approval or rejection changed inventory facts")
    print("P1-01 real freezes: uncovered OUTSIDE and duplicate COVERED blocked; missing-ID ABSENT, exact workbook "
          "OUTSIDE/COVERED and legacy-ID OUTSIDE accepted. Native and domain stock unchanged.", flush=True)
