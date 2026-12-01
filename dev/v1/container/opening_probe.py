"""Exercise the opening workflow on isolated sites and compare stock facts."""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from threading import Barrier
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

import frappe

from access_probe import synthetic_user
from formal_catalog_probe import _ensure_native_units, denied
from identity import require
from migration_probe import _approved, _drain, book
from probe import snapshot

from haxpower_v1.access.config import set_scope
from haxpower_v1.access.policy import Mode, Operation as OP
from haxpower_v1.adapters.erpnext import item
from haxpower_v1.catalog.initial_configuration import initialize
from haxpower_v1.inventory.operations.dto import StockError
from haxpower_v1.migration import demo as catalog_demo, formats as catalog_formats, xlsx
from haxpower_v1.migration.formats import digest
from haxpower_v1.opening_inventory import demo, formats as f, service, store
from haxpower_v1.warehouse import service as warehouses
from haxpower_v1.warehouse.test_warehouse import make_company

NOTE = "Synthetic reconciliation evidence"
WHAT = ("sku", "warehouse", "batch", "posted", "operations", "inventory", "approval", "corrections")


def _id():
    return uuid4().hex


def _step(action, task, *args, **kwargs):
    return action(task["task"], task["id"], _id(), *args, **kwargs)


def _settings():
    return {"item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
            "uom_precision": {"PC": 0, "SET": 0}}


def _stock_equal(before):
    frappe.db.rollback()
    after = snapshot()
    for key in WHAT:
        require(after[key] == before[key], f"opening workflow changed inventory facts: {key}")


def _source_book(tables):
    stream = BytesIO()
    xlsx.write(stream, {name: catalog_demo._table(f.LEGACY_HEADERS[name], rows)
                        for name, rows in tables.items()})
    return stream.getvalue()


def _count_book(state, mode, entries):
    stream = BytesIO()
    f.write_count(stream, state["task"], mode, entries, revision=state["id"])
    return stream.getvalue()


def _all(reader, task):
    output = {}
    offset = 0
    while True:
        page = reader(task["task"], task["id"], offset=offset)
        output.update(page["entries"])
        offset += len(page["entries"])
        if offset >= page["total"]:
            return output


def _catalog_subset(dataset, records):
    origin, _ = catalog_demo._synthetic(second=True)
    if len(records) < 100:
        ids = {row["material_id"] for row in records}
        origin[catalog_formats.LEGACY_SKU] = [row for row in origin[catalog_formats.LEGACY_SKU] if row["id"] in ids]
        specs = {row["material_spec_id"] for row in origin[catalog_formats.LEGACY_SKU]}
        origin[catalog_formats.LEGACY_SPEC] = [row for row in origin[catalog_formats.LEGACY_SPEC] if row["id"] in specs]
        origin[catalog_formats.LEGACY_ATTR] = [row for row in origin[catalog_formats.LEGACY_ATTR]
                                               if row["material_spec_id"] in specs]
        selectable = {row["display_name"] for row in catalog_formats.CONFIG["attributes"]
                      if row["data_type"].endswith("_SELECT")}
        for attribute in origin[catalog_formats.LEGACY_ATTR]:
            if attribute["prop_name"] in selectable:
                attribute["prop_value"] += " " + dataset
        for sku in origin[catalog_formats.LEGACY_SKU]:
            sku["factory_brand"] += " " + dataset
    approved = _approved(catalog_formats.LEGACY, dataset, book(origin, catalog_formats.LEGACY))
    _drain(approved)


def _setup(tag):
    company, parent = make_company("OI" + tag[:5].upper())
    positions, locations = [], {}
    parent_ids = {}
    for source in ("W1", "W2", "W3"):
        target = warehouses.create_warehouse(company=company, native_parent=parent, code=source,
                                             display_name="Synthetic " + source)
        parent_ids[source] = target.id
        positions.append(dict(kind=f.WAREHOUSE, source_id=source, target=target.id, reason=NOTE))
    for parent_key, source in demo.LOCATIONS:
        target = warehouses.create_location(parent_ids[parent_key], code=source, display_name="Synthetic " + source)
        locations[source] = target.id
        positions.append(dict(kind=f.AREA, source_id=source, target=target.id, reason=NOTE))
    actors = {}
    privileges = {
        "operator": (OP.OPENING_PREPARE, OP.MIGRATION_OPERATE, OP.MIGRATION_REVIEW, OP.MIGRATION_EXECUTE,
                     OP.PRODUCT_READ, OP.PRODUCT_MAINTAIN, OP.PARAMETER_MAINTAIN),
        "reviewer": (OP.OPENING_REVIEW, OP.EXPORT), "freezer": (OP.OPENING_FREEZE,),
        "counter": (OP.OPENING_COUNT, OP.EXPORT), "open-book": (OP.OPENING_COUNT, OP.OPENING_OPEN_BOOK, OP.EXPORT,
                                                              OP.PRODUCT_READ),
        "open-basic": (OP.OPENING_COUNT, OP.OPENING_OPEN_BOOK, OP.EXPORT),
        "product-reviewer": (OP.OPENING_REVIEW, OP.PRODUCT_READ, OP.EXPORT),
        "raw-reviewer": (OP.OPENING_REVIEW, OP.PRODUCT_READ, OP.EXPORT, OP.OPENING_OPEN_BOOK),
        "no-export": (OP.OPENING_COUNT,), "selected": (OP.OPENING_COUNT, OP.EXPORT, OP.OPENING_PREPARE),
        "none": (OP.OPENING_COUNT, OP.EXPORT), "product": (OP.PRODUCT_READ,),
        "inventory": (OP.INVENTORY_READ,), "master": (OP.MIGRATION_OPERATE, OP.MIGRATION_REVIEW), "guest-cap": (),
    }
    for label, operations in privileges.items():
        actor, _ = synthetic_user(tag, "opening-" + label, *operations)
        actors[label] = actor
        mode = Mode.SELECTED if label == "selected" else Mode.NONE if label == "none" else Mode.ALL
        set_scope(actor, company, mode, [parent_ids["W1"]] if mode == Mode.SELECTED else ())
    frappe.db.commit()
    return company, positions, locations, actors


def _as(actors, label):
    frappe.set_user(actors[label])


def _decisions(task, locations):
    proposed = _all(service.inspect_sources, task)
    decisions = {}
    kept = {}
    for key, row in proposed.items():
        action = "INCLUDE"
        location = row["location"]
        batch = row["batch"]
        issues = row["issues"]
        if row["source_id"] in kept and "DUPLICATE_SOURCE" in issues:
            decisions[key] = dict(action="DUPLICATE", duplicate_of=kept[row["source_id"]], reason=NOTE)
            continue
        if not row["sku"] or "SOURCE_ID_INVALID" in issues:
            decisions[key] = dict(action="MISSING_MASTER" if row["sku"] is None else "INVALID_SOURCE", reason=NOTE)
            continue
        if "SOURCE_LOCATION_CONFLICT" in issues or not location:
            location = locations["L1"]
        if batch is None:
            batch = {"mode": "NO_BATCH"} if "BATCH_EXCEL_BLANK" in issues else {"mode": "BATCH", "batchNo": "Confirmed Z"}
        decisions[key] = dict(action=action, reason=NOTE, acknowledge=issues, batch=batch, location=location,
                              reference=row["old"] is not None and not {"SOURCE_UNIT_UNCOMPARABLE",
                                                                       "SOURCE_QUANTITY_PRECISION"}.intersection(issues))
        kept[row["source_id"]] = key
    return proposed, decisions


def _concurrent_count(site, task, actor, data, settings):
    gate = Barrier(2)
    request = _id()

    def submit():
        frappe.init(site=site, sites_path=str(Path.cwd()))
        frappe.connect()
        frappe.set_user(actor)
        frappe.conf[item.SETTINGS] = settings
        try:
            gate.wait(timeout=15)
            return service.upload_count(task["task"], task["id"], request, "actual.xlsx", data)
        finally:
            frappe.destroy()

    with ThreadPoolExecutor(2) as pool:
        pending = [pool.submit(submit) for _ in range(2)]
        results = [future.result(timeout=60) for future in pending]
    require(results[0] == results[1], "concurrent count replay did not return original revision")
    denied(f.Error, lambda: _step(service.upload_count, task, "actual.xlsx", data), "OPENING_VERSION_INACTIVE")
    return results[0]


def _competing_edits(site, state, actors, row, settings):
    gate = Barrier(2)

    def edit(label):
        frappe.init(site=site, sites_path=str(Path.cwd()))
        frappe.connect()
        frappe.set_user(actors[label])
        frappe.conf[item.SETTINGS] = settings
        try:
            content = _count_book(state, "BLIND", [dict(row, note="independent edit by " + label)])
            gate.wait(timeout=15)
            return _step(service.upload_count, state, "edit.xlsx", content)
        except f.Error as exc:
            require(str(exc) == "OPENING_VERSION_INACTIVE", "unexpected competing edit failure")
            return None
        finally:
            frappe.destroy()

    with ThreadPoolExecutor(2) as pool:
        pending = [pool.submit(edit, label) for label in ("counter", "no-export")]
        result, = [receipt for future in pending if (receipt := future.result(timeout=60))]
    return result


def _review_choices(details):
    return {key: dict(source_merge=NOTE, count_merge=NOTE, difference=NOTE,
                      duplicate_evidence={row: "Synthetic distinct tally " + row
                                          for row in item.get("suspected_duplicates", [])})
            for key, item in details.items()}


def _count_rows(rows):
    def stock_order(entry):
        bucket = entry[1]["bucket"]
        return (bucket["product"], bucket["brand"] or "", bucket["location_name"],
                bucket["batch_key"], bucket["sku_code"])

    values = []
    # Count row keys include generated IDs and do not define the fixture order.
    for index, (key, item) in enumerate(sorted(rows.items(), key=stock_order)):
        bucket = item["bucket"]
        values.append(dict(row_key=key, sku_code=bucket["sku_code"], location_id=bucket["location"],
                           batch_type=bucket["batch"]["mode"], batch_no=bucket["batch"].get("batchNo"),
                           unit=bucket["unit"], actual="0" if index % 23 == 0 else str(index % 197 + 1),
                           counter="Synthetic physical counter", counted_at="2026-01-02T03:04:05+08:00"))
    return values


def run(site, *, dataset=None, scale=False, with_signoff=False, preparation_only=False, execute_small=False, partial=False):
    _ensure_native_units()
    tag = _id()[:8]
    tables = demo.sources(size=1000 if scale else 24, anomalies=not scale)
    new_dataset = dataset is None
    dataset = dataset or "opening-" + tag
    company, positions, locations, actors = _setup(tag)
    started = monotonic()
    with patch.dict(frappe.conf, {item.SETTINGS: _settings()}):
        initialize()
        frappe.db.commit()
        _as(actors, "operator")
        if new_dataset:
            _catalog_subset(dataset, tables[f.STOCK])
        frappe.db.rollback()
        before = snapshot()
        state = service.create(_id(), company, list(locations.values()), "BLIND", dataset=dataset, source_company="DEMO")
        if not scale:
            denied(f.Error, lambda: _step(service.ingest_legacy, state, [("foreign.xlsx", _source_book(tables))]),
                   "OPENING_CROSS_COMPANY_SOURCE")
            tables[f.STOCK] = [row for row in tables[f.STOCK] if row["company_id"] == "DEMO"]
        state = _step(service.ingest_legacy, state, [("four-tables.xlsx", _source_book(tables))])
        task = state["task"]
        raw = service.inspect_sources(task)["files"][0]["id"]
        _stock_equal(before)
        _as(actors, "reviewer")
        state = _step(service.bind_positions, state, positions)
        proposed, dispositions = _decisions(state, locations)
        if not scale:
            codes = {code for row in proposed.values() for code in row["issues"]}
            require({"DUPLICATE_SOURCE", "SOURCE_QUANTITY_NEGATIVE", "SOURCE_LOCATION_CONFLICT",
                     "SOURCE_UNIT_CLEANUP", "OPENING_SKU_SOURCE_MISSING", "BATCH_TEXT_TOO_LONG"} <= codes,
                    f"missing historical exceptions: {codes}")
        _as(actors, "operator")
        denied(f.Error, lambda: _step(service.start_count, state, NOTE), "OPENING_BATCH_FIELD_UNCONFIRMED")
        _as(actors, "reviewer")
        state = _step(service.review_sources, state, dispositions, batch_field_reason=NOTE)
        _stock_equal(before)
        _as(actors, "operator")
        state = _step(service.start_count, state, NOTE)
        counting_started = monotonic()

        if not scale:
            for label in ("product", "inventory", "master", "none", "selected", "guest-cap"):
                _as(actors, label)
                denied(frappe.PermissionError, lambda: service.count_view(task), "Haxpower access is denied")
            _as(actors, "no-export")
            denied(frappe.PermissionError, lambda: service.export_template(task, state["id"]), "Haxpower access is denied")
        _as(actors, "counter")
        denied(frappe.PermissionError, lambda: service.download(task, raw), "Haxpower access is denied")
        denied(frappe.PermissionError, lambda: service.inspect_review(task), "Haxpower access is denied")
        blind = service.export_template(task, state["id"])
        name, payload = service.download(task, blind["id"])
        template = f.count(("blind", name, payload), task, "BLIND")
        require(all("old_reference" not in row["cells"] for row in template.values()), "blind workbook leaked old reference")
        denied(frappe.PermissionError, lambda: service.export_template(task, state["id"], product=True), "Haxpower access is denied")
        rows = _all(service.count_view, state)
        require(all(row["actual"] is None for row in rows.values()), "old reference was copied into physical counts")
        entries = _count_rows(rows)
        if with_signoff and not scale:
            entries[0]["counter"] = " Synthetic physical counter "
        if not scale:
            sample = entries[0]
            if execute_small:
                no_batch = [row for row in entries if row["batch_type"] == "NO_BATCH"]
                if partial:
                    # Keep the upgrade regression reproducible: the 3 PC discovery fills a counted zero bucket.
                    sample = no_batch[0]
                    entries[0]["actual"], sample["actual"] = sample["actual"], entries[0]["actual"]
                else:
                    # Keep the full exercise's NO_BATCH discovery in a new bucket.
                    occupied = {(row["sku_code"], row["location_id"]) for row in no_batch}
                    sample = next(row for row in entries if (row["sku_code"], row["location_id"]) not in occupied)
            for qty, code in (("-1", "STOCK_QUANTITY_SIGN"), ("100001", "STOCK_QUANTITY_LIMIT"),
                              ("1.25", "STOCK_QUANTITY_PRECISION")):
                invalid = _count_book(state, "BLIND", [dict(sample, actual=qty)])
                denied(StockError, lambda: _step(service.upload_count, state, "bad.xlsx", invalid), code)
            discovery = dict(sample, row_key=None, discovery_key=_id(), actual="100000", batch_type="BATCH", batch_no="Discovery",
                             counted_at="2026-01-02T03:10:05+08:00")
            entries.extend([discovery, dict(discovery, discovery_key=_id(), counted_at="2026-01-02T03:11:05+08:00")])
            if execute_small:
                entries[-2]["actual"], entries[-1]["actual"] = "60000", "50001"
                entries.extend([
                    dict(discovery, discovery_key=_id(), actual="2", batch_no="Another opening lot"),
                    dict(discovery, discovery_key=_id(), actual="3", batch_type="NO_BATCH", batch_no=None),
                ])
        actual = _count_book(state, "BLIND", entries)
        state = (_step(service.upload_count, state, "actual.xlsx", actual) if scale else
                 _concurrent_count(site, state, actors["counter"], actual, frappe.conf[item.SETTINGS]))
        if not scale:
            state = _competing_edits(site, state, actors, entries[0], frappe.conf[item.SETTINGS])
        _stock_equal(before)
        state = _step(service.submit, state, {loc: NOTE for loc in locations.values()})
        _as(actors, "reviewer")
        if not scale:
            uploaded = next(file for file in service.inspect_review(task)["files"] if file["name"] == "actual.xlsx")
            denied(frappe.PermissionError, lambda: service.download(task, uploaded["id"]), "Haxpower access is denied")
            _as(actors, "raw-reviewer")
            require(service.download(task, uploaded["id"])[1] == actual, "raw blind evidence changed")
            _as(actors, "counter")
            denied(frappe.PermissionError, lambda: service.download(task, uploaded["id"]), "Haxpower access is denied")
            _as(actors, "reviewer")
        details = _all(service.inspect_review, state)
        choices = _review_choices(details)
        decision = dict(rows={}, buckets=choices, scope_reason=NOTE, transit={"state": "NONE", "reason": NOTE})
        absent = {key: dict(outcome="ABSENT", location=proposed[key]["location"],
                            observer="Synthetic observer", observed_at="2026-01-02T03:04:05+08:00",
                            evidence="Synthetic field count found no corresponding physical units at the verified leaf")
                  for key, value in dispositions.items() if value["action"] == "MISSING_MASTER"}
        if absent:
            denied(f.Error, lambda: _step(service.approve, state, **decision), "OPENING_PHYSICAL_DISPOSITION_REQUIRED")
            state = _step(service.review_exclusions, state, absent)
        review_id = _id()
        approved = service.approve(task, state["id"], review_id, **decision)
        require(approved == service.approve(task, state["id"], review_id, **decision), "review replay differed")
        _stock_equal(before)
        report = service.export_report(task, approved["id"])
        require(service.download(task, report["id"])[1], "authorized reviewer could not download report")
        _as(actors, "freezer")
        freeze_id = _id()
        frozen = service.freeze(task, approved["id"], freeze_id)
        require(frozen == service.freeze(task, approved["id"], freeze_id), "freeze replay differed")
        verified = service.verify_frozen(task, frozen["id"])
        require(verified["status"] == "VALID", "initial frozen manifest not valid")
        decision_evidence = verified["manifest"]["review"]
        groups = decision_evidence["groups"]
        exclusions = decision_evidence["source_coverage"]
        zero = sum(f.Decimal(row["result"]["actual"]) == 0 for row in groups.values())
        require(zero > 0, "explicit counted zero disappeared")
        _stock_equal(before)

        if with_signoff:
            from opening_signoff_probe import run as signoff

            first_plan = signoff(site, company, actors, verified, scale=scale, execute_small=execute_small, partial=partial)
            _as(actors, "freezer")
        if not scale and not preparation_only and not execute_small:
            require(any(row["result"]["actual"] == "200000" for row in groups.values()),
                    "per-line limit was applied to the entire bucket")
            _negative_checks(task, frozen, approved, actors, company, locations, before)
            if with_signoff:
                from haxpower_v1.opening_inventory.signoff import review_plan

                _as(actors, "signer")
                archive = review_plan(company, first_plan["id"], first_plan["digest"], category="BUCKETS", limit=100)
                require(not archive["current"] and archive["state"] == "INVALIDATED" and
                        {row["bucket"]: row["quantity"] for row in archive["entries"]} ==
                        {key: group["result"]["actual"] for key, group in groups.items()},
                        "superseding the frozen version changed historical review")
                print("P2-01 historical review retained the exact superseded frozen evidence.", flush=True)
            from opening_review_probe import handoff, run as review_cases

            review_cases(company, dataset, locations, actors, tables, before)
            if with_signoff:
                from opening_review_probe import company_dispositions

                company_dispositions(company, dataset, locations, actors, tables)
            handoff(company, dataset, locations, actors, tables, site=site if with_signoff else None)
        outcome = ("Preparation kept stock facts unchanged before the execution probe."
                   if with_signoff and (scale or execute_small) else "Existing stock facts unchanged.")
        print(f"V1-16C opening: source={len(proposed)}, source issues={sum(bool(row['issues']) for row in proposed.values())}, "
              f"disposed={len(dispositions)}, physical exclusions={len(exclusions)}, final blockers=0, count rows={len(entries)}, buckets={len(groups)}, "
              f"zero buckets={zero}, preparation={counting_started - started:.2f}s, "
              f"end-to-end={monotonic() - started:.2f}s. {outcome}", flush=True)
    frappe.set_user("Administrator")
    if (scale or partial) and with_signoff:
        return first_plan


def _negative_checks(task, frozen, approved, actors, company, locations, before):
    _as(actors, "reviewer")
    denied(frappe.PermissionError, lambda: service.verify_frozen(task, frozen["id"]), "Haxpower access is denied")
    _as(actors, "freezer")
    entry = frappe.db.get_value(store.VERSION, frozen["id"], ("evidence", "checksum"), as_dict=True)
    frappe.db.set_value(store.VERSION, frozen["id"], "checksum", "0" * 64)
    frappe.db.commit()
    require(service.verify_frozen(task, frozen["id"])["status"] == "EVIDENCE_DAMAGED", "manifest mutation accepted")
    frappe.db.set_value(store.VERSION, frozen["id"], "checksum", entry.checksum)
    frappe.db.commit()

    evidence = service.verify_frozen(task, frozen["id"])["manifest"]
    stored = evidence["files"][0]["id"]
    from haxpower_v1.reporting import private_files

    path = private_files.filename(stored, area=store.AREA)
    original = path.read_bytes()
    try:
        path.write_bytes(original + b"tamper")
        require(service.verify_frozen(task, frozen["id"])["status"] == "EVIDENCE_DAMAGED",
                "mutated source file accepted")
    finally:
        path.write_bytes(original)
    location = locations["L1"]
    from haxpower_v1.warehouse.persistence import LOCATION

    old = frappe.db.get_value(LOCATION, location, "native_warehouse")
    frappe.db.set_value(LOCATION, location, "native_warehouse", "Synthetic missing native location")
    frappe.db.commit()
    require(service.verify_frozen(task, frozen["id"])["status"] == "DEPENDENCIES_CHANGED",
            "native location drift did not invalidate frozen manifest")
    frappe.db.set_value(LOCATION, location, "native_warehouse", old, update_modified=False)
    # Restore fixture evidence byte-for-byte for the stock facts comparison.
    original_location = next(row for row in before["warehouse"]["tables"][LOCATION]["rows"] if row.name == location)
    frappe.db.set_value(LOCATION, location, {"modified": original_location.modified,
                                           "modified_by": original_location.modified_by}, update_modified=False)
    frappe.db.commit()
    frappe.set_user("Administrator")
    set_scope(actors["freezer"], company, Mode.NONE)
    frappe.db.commit()
    _as(actors, "freezer")
    denied(frappe.PermissionError, lambda: service.verify_frozen(task, frozen["id"]), "Haxpower access is denied")
    denied(frappe.PermissionError, lambda: _step(service.freeze, approved), "Haxpower access is denied")
    frappe.set_user("Administrator")
    set_scope(actors["freezer"], company, Mode.ALL)
    frappe.db.commit()

    _as(actors, "reviewer")
    revision = _step(service.revise, frozen, "Reopen synthetic coverage")
    _as(actors, "freezer")
    require(service.verify_frozen(task, frozen["id"])["status"] == "SUPERSEDED", "old revision remained eligible")
    _as(actors, "counter")
    state = _step(service.submit, revision, {loc: NOTE for loc in locations.values()})
    _as(actors, "reviewer")
    details = _all(service.inspect_review, state)
    approved = _step(service.approve, state, rows={}, buckets=_review_choices(details), scope_reason=NOTE,
                     transit={"state": "NONE", "reason": NOTE})
    _as(actors, "freezer")
    _step(service.freeze, approved)

    _as(actors, "operator")
    open_task = service.create(_id(), company, [locations["L1"]], "OPEN")
    open_task = _step(service.start_count, open_task, NOTE)
    _as(actors, "counter")
    denied(frappe.PermissionError, lambda: service.export_template(open_task["task"], open_task["id"]),
           "Haxpower access is denied")
    _as(actors, "open-book")
    exported = service.export_template(open_task["task"], open_task["id"], product=True)
    name, content = service.download(open_task["task"], exported["id"])
    require(f.count(("file", name, content), open_task["task"], "OPEN") == {}, "empty physical task had reference rows")
    _as(actors, "selected")
    require(service.count_view(open_task["task"])["total"] == 0, "authorized selected warehouse was denied")
    _stock_equal(before)


def recovered():
    with patch.dict(frappe.conf, {item.SETTINGS: _settings()}):
        found = 0
        for header in frappe.get_all(store.TASK, fields=["name", "current_version"]):
            evidence = store.open_seal(store.record(store.VERSION, header.current_version))
            if evidence["state"] != "FROZEN":
                continue
            frappe.set_user(evidence["frozen"]["actor"])
            result = service.verify_frozen(header.name, header.current_version)
            if "source_coverage" not in evidence["review"]:
                require(result["status"] == "REVIEW_REQUIRED", "legacy manifest unexpectedly eligible")
                continue
            found += 1
            if result["status"] == "DEPENDENCIES_CHANGED":
                require(_verify_executed_freeze(evidence), "restored freeze has unrecognized dependency changes")
                continue
            require(result["status"] == "VALID" and result["digest"] == digest(evidence)
                    and result["manifest"]["files"] == evidence["files"]
                    and "uploads" not in result["manifest"]
                    and "template_product" not in result["manifest"]["review"],
                    "opening manifest, product boundary or private files did not survive restore")
        require(found, "no frozen opening manifest on recovered site")
    frappe.set_user("Administrator")
    print(f"V1-16C restore verified {found} intact frozen manifests with private source and count evidence.")


def _verify_executed_freeze(evidence):
    from haxpower_v1.inventory.guard import lock_stock_writes
    from haxpower_v1.inventory.operations.transaction import connection
    from haxpower_v1.opening_inventory import execution, signoff
    from haxpower_v1.opening_inventory.targets import FREEZE

    company, task, version = (evidence[key] for key in ("company", "task", "id"))
    reference = dict(task=task, version=version, digest=digest(evidence))
    with connection(read_committed=True):
        lock_stock_writes(company)
        control = signoff._control(company)
        if not control or not control.first_group:
            return False
        plan, _ = signoff._sealed(signoff.PLAN, control.active_plan, company)
        if reference not in plan["evidence"]["references"]:
            return False
        header = store.record(store.TASK, task, lock=True)
        grants = service._access(evidence, FREEZE, raw=True, locked=True)
        require(signoff.OP.PRODUCT_READ not in grants, "restored freezer unexpectedly gained product access")
        progress = execution.verified_progress(control, plan)
        status, actual = service._frozen_in_transaction(task, version, header, execution=progress)
        return status == "VALID" and actual == evidence
