"""Initialize one empty, verified DEMO with the formal migration and opening services."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from io import BytesIO
import json
import time
from uuid import uuid4

import frappe

from identity import require
from haxpower_v1.access import demo, policy
from haxpower_v1.access.config import set_scope
from haxpower_v1.adapters.erpnext import item, stock_entry
from haxpower_v1.catalog.initial_configuration import initialize
from haxpower_v1.inventory.operations.transaction import connection
from haxpower_v1.inventory.read.facts import Facts
from haxpower_v1.inventory.receipt import service as receipts
from haxpower_v1.inventory.receipt.dto import ReceiptDraftInput, ReceiptLineInput, SubmitReceipt
from haxpower_v1.inventory.transfer import service as transfers
from haxpower_v1.inventory.transfer.dto import DispatchTransfer, TransferDraftInput, TransferLineInput
from haxpower_v1.migration import demo as master_data, formats as master_formats, service as migration, xlsx
from haxpower_v1.catalog.persistence import SPECIFICATION
from haxpower_v1.catalog.sku_persistence import SKU
from haxpower_v1.opening_inventory import demo as opening_data, execution, formats, reconciliation, service, signoff
from haxpower_v1.opening_inventory.targets import Targets
from haxpower_v1.warehouse import service as warehouse


NOTE = "V1-17D synthetic demonstration"
COUNTER = "Synthetic physical counter"
CUSTODIAN = "Synthetic receiving custodian"
COMPANY = demo.COMPANY
EVIDENCE = demo.REGISTRY.with_name("demo-initialization.json")


@contextmanager
def as_account(label):
    previous = frappe.session.user
    frappe.db.rollback()
    frappe.set_user(demo.address(label))
    try:
        yield
    finally:
        frappe.db.rollback()
        frappe.set_user(previous)


def workbook(tables, headers):
    stream = BytesIO()
    xlsx.write(stream, {name: master_data._table(headers[name], rows) for name, rows in tables.items()})
    return stream.getvalue()


def archive(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("x") as handle:
        path.chmod(0o600)
        json.dump(value, handle, sort_keys=True)
        handle.write("\n")


def provision(generation, passwords):
    require(not frappe.db.exists("Company") and not frappe.db.exists(SKU), "DEMO must start without business data")
    if not frappe.db.exists("Warehouse Type", "Transit"):
        frappe.get_doc(doctype="Warehouse Type").insert(set_name="Transit")
    company = frappe.get_doc(
        doctype="Company", company_name=COMPANY, abbr="HPD", default_currency="USD", country="United States",
        enable_perpetual_inventory=0, enable_provisional_accounting_for_non_stock_items=0, valuation_method="FIFO",
    ).insert()
    require(company.name == COMPANY, "unexpected company identity")
    parent = frappe.db.get_value("Warehouse", {
        "company": COMPANY, "is_group": 1, "parent_warehouse": ("is", "not set"),
    })
    positions, parents, locations = [], {}, {}
    for key in sorted({key for key, _ in opening_data.LOCATIONS}):
        current = warehouse.create_warehouse(company=COMPANY, native_parent=parent, code=key, display_name=f"Demo {key}")
        parents[key] = current.id
        positions.append(dict(kind=formats.WAREHOUSE, source_id=key, target=current.id, reason=NOTE))
    for key, leaf in opening_data.LOCATIONS:
        current = warehouse.create_location(parents[key], code=leaf, display_name=f"Demo {leaf}")
        locations[leaf] = current.id
        positions.append(dict(kind=formats.AREA, source_id=leaf, target=current.id, reason=NOTE))
    warehouse.provision_system_transit(company=COMPANY, native_parent=parent, warehouse_code="TRANSIT",
                                       location_code="TRANSIT", display_name="Demo Transit")
    for entry_type, transit in ((stock_entry.RECEIPT, 0), (stock_entry.ISSUE, 0),
                                (stock_entry.TRANSFER, 0), (stock_entry.DISPATCH_TYPE, 1)):
        if not frappe.db.exists("Stock Entry Type", entry_type):
            frappe.get_doc(doctype="Stock Entry Type", purpose=stock_entry.TRANSFER if transit else entry_type,
                           add_to_transit=transit, is_standard=int(not transit)).insert(set_name=entry_type)
    for label, operations in demo.ACCOUNTS.items():
        address = demo.address(label)
        frappe.get_doc(
            doctype="User", email=address, first_name=f"Demo {label}", new_password=passwords[label],
            user_type="System User", enabled=1, send_welcome_email=0,
            roles=[{"role": role} for role in ("Employee", *(operation.role for operation in operations))],
        ).insert()
        selected = label in {"selected", "selected-operator"}
        mode = policy.Mode.SELECTED if selected else policy.Mode.NONE if label == "none" else policy.Mode.ALL
        set_scope(address, COMPANY, mode, [parents["W1"]] if selected else ())
    frappe.db.commit()
    archive(demo.REGISTRY, {
        "generation": generation, "company": COMPANY, "users": {demo.address(label): label for label in demo.ACCOUNTS},
    })
    return positions, parents, locations


def setup_catalog():
    today = signoff._now().date()
    for year in {today.year, (today - timedelta(days=1)).year}:
        start, end = f"{year}-01-01", f"{year}-12-31"
        if not frappe.db.exists("Fiscal Year", {"year_start_date": start, "year_end_date": end}):
            frappe.get_doc(doctype="Fiscal Year", year=f"Demo {year}", year_start_date=start, year_end_date=end).insert()
    system = frappe.get_single("System Settings")
    system.update({"float_precision": "3", "time_zone": "Asia/Shanghai", "language": "en"})
    system.save()
    frappe.db.set_single_value("Stock Settings", {
        "valuation_method": "FIFO", "allow_negative_stock": 0, "allow_negative_stock_for_batch": 0,
        "enable_serial_and_batch_no_for_item": 1, "auto_create_serial_and_batch_bundle_for_outward": 0,
        "auto_reserve_serial_and_batch": 0, "stock_frozen_upto_days": 0,
    })
    for unit in ("PC", "SET"):
        existing = frappe.db.get_value("UOM", unit, "name")
        if existing and existing != unit:
            temp = f"Demo Unit {unit}"
            frappe.rename_doc("UOM", existing, temp, force=True)
            frappe.rename_doc("UOM", temp, unit, force=True)
        doc = (frappe.get_doc("UOM", unit) if existing else frappe.new_doc("UOM"))
        doc.update({"uom_name": unit, "enabled": 1, "must_be_whole_number": 1})
        doc.save()
    group_root = frappe.db.get_value("Item Group", {"is_group": 1, "parent_item_group": ("is", "not set")})
    if not group_root:
        group_root = frappe.get_doc(doctype="Item Group", item_group_name="Demo Item Groups", is_group=1).insert().name
    group = frappe.get_doc(doctype="Item Group", item_group_name="Demo Stock Items", parent_item_group=group_root).insert()
    config_path = demo.ROOT / "site_config.json"
    config = json.loads(config_path.read_text())
    config.update({
        item.SETTINGS: {"item_group": group.name, "uom_precision": {"PC": 0, "SET": 0}},
        "hp_v1_opening_site_config_approvers": [demo.address("maintainer")],
        "disable_scheduler": 1, "mute_emails": 1,
    })
    frappe.conf.update(config)
    temp = config_path.with_suffix(".tmp")
    archive(temp, config)
    temp.replace(config_path)
    frappe.db.commit()
    with as_account("catalog"):
        initialize()
        frappe.db.commit()


def import_catalog():
    tables, _ = master_data._synthetic(second=True)
    headers = {name: fields.split() for name, fields in master_formats.LEGACY_FIELDS.items()}
    with as_account("migration-operator"):
        task = migration.upload(master_formats.LEGACY, demo.DATASET, [("master.xlsx", workbook(tables, headers))])
    with as_account("migration-reviewer"):
        offset, keys = 0, []
        while True:
            page = migration.preview(task["task"], task["version"], offset=offset, limit=100)
            keys.extend(group["key"] for group in page["groups"] if "LEGACY_STATUS_REVIEW_REQUIRED" in group["issues"]
                        and group["source"]["historical_status"] == ["text", "ACTIVE"])
            offset += len(page["groups"])
            if offset >= page["total"]:
                break
        if keys:
            task = migration.revise(task["task"], task["version"], [
                {"keys": keys, "reason": NOTE, "legacy_status": "activate"},
            ])
        require(not task["blocked"], "synthetic master review left blocked candidates")
        migration.approve(task["task"], task["version"], task["digest"], NOTE)
    with as_account("migration-operator"):
        while True:
            rows = migration.execute(task["task"], task["version"], max_groups=25)
            require(rows and all(row["state"] in {"Completed", "Executing"} for row in rows), "master import failed")
            if "group" not in rows[-1]:
                break
        require(migration.preview(task["task"])["state"] == "Completed", "incomplete master import")
    expected = (len(tables[master_formats.LEGACY_SPEC]), len(tables[master_formats.LEGACY_SKU]))
    require((frappe.db.count(SPECIFICATION), frappe.db.count(SKU)) == expected, "unexpected imported master facts")
    print(f"DEMO migrated {expected[0]} specifications and {expected[1]} SKUs.", flush=True)
    return dict(task=task["task"], version=task["version"], digest=task["digest"],
                specifications=expected[0], skus=expected[1])


def _step(action, state, *args, **kwargs):
    return action(state["task"], state["id"], uuid4().hex, *args, **kwargs)


def _entries(reader, state):
    output = {}
    while True:
        page = reader(state["task"], state["id"], offset=len(output), limit=100)
        require(not (output.keys() & page["entries"].keys()), "opening returned duplicate page entries")
        output.update(page["entries"])
        if len(output) >= page["total"]:
            return output
        require(page["entries"], "opening returned empty page before end")


def create_handoff(source, locations):
    first, second = locations["L2"], locations["L4"]
    chosen = {"mode": "BATCH", "batchNo": source["product_no"]}
    sku, _ = Targets(COMPANY, {}).source_sku(demo.DATASET + "/DEMO", source["material_id"])
    with as_account("operator"):
        with demo.scope(demo.Capability.HISTORY_RECEIVE):
            draft = receipts.create_draft(ReceiptDraftInput(COMPANY, (
                ReceiptLineInput(sku, first, chosen, source["quantity"], source["unit"], NOTE),
            )))
            result = receipts.submit(SubmitReceipt(draft, uuid4().hex))
            require(result.operation_id, "historical receipt was not effective")
        time.sleep(1.05)
        with demo.scope(demo.Capability.HISTORY_TRANSFER):
            draft = transfers.create_draft(TransferDraftInput(COMPANY, (
                TransferLineInput(sku, first, second, chosen, source["quantity"], source["unit"], NOTE),
            )))
            submitted = transfers.submit(DispatchTransfer(draft, uuid4().hex))
            require(submitted.status == "Ready to Dispatch", "historical transfer requires exempt submission")
            result = transfers.dispatch(DispatchTransfer(replace(draft, revision=submitted.revision), uuid4().hex))
            require(result.operation_id, "historical move was not dispatched")
    with connection(snapshot=True):
        owned, = Facts(COMPANY).transfers
    return dict(outcome="HANDOFF", transfer=owned["document_id"], line=owned["line_id"], batch_type="BATCH",
                batch_no=source["product_no"], quantity=source["quantity"], custodian=CUSTODIAN,
                reference=NOTE, evidence="Verified native dispatch and outstanding receipt in the synthetic transfer")


def prepare_opening(positions, locations):
    tables = opening_data.sources()
    source = next(row for row in tables[formats.STOCK] if row["wh_area_id"] == "L2")
    handoff = dict(source, id="TRANSIT-DEMO", product_no="Demo in transit", quantity="5")
    handoff_proof = create_handoff(handoff, locations)
    held = signoff._now().replace(microsecond=0)
    count_time = held.isoformat()
    tables[formats.STOCK].append(handoff)
    with as_account("preparer"):
        state = service.create(uuid4().hex, COMPANY, list(locations.values()), "BLIND",
                               dataset=demo.DATASET, source_company="DEMO")
        state = _step(service.ingest_legacy, state, [("opening.xlsx", workbook(tables, formats.LEGACY_HEADERS))])
    with as_account("reviewer"):
        state = _step(service.bind_positions, state, positions)
        sources = _entries(service.inspect_sources, state)
        decisions = {}
        for key, row in sources.items():
            if row["source_id"] == handoff["id"]:
                carry = key
                decisions[key] = dict(action="TRANSIT", reason=NOTE)
            else:
                require(row["sku"] and row["location"], "unmapped synthetic stock source")
                batch = row["batch"]
                if batch is None and "BATCH_EXCEL_BLANK" in row["issues"]:
                    batch = {"mode": "NO_BATCH"}
                require(batch is not None, "unconfirmed synthetic batch")
                decisions[key] = dict(action="INCLUDE", reason=NOTE, acknowledge=row["issues"], batch=batch,
                                      location=row["location"], reference=row["old"] is not None)
        state = _step(service.review_sources, state, decisions, batch_field_reason=NOTE)
    with as_account("preparer"):
        state = _step(service.start_count, state, NOTE)
    with as_account("counter"):
        rows = _entries(service.count_view, state)
        require(len(rows) == len(tables[formats.STOCK]) - 1, "unexpected synthetic bucket grouping")
        def ordering(pair):
            bucket = pair[1]["bucket"]
            return (bucket["product"], bucket["brand"] or "", bucket["location_name"],
                    bucket["batch_key"], bucket["sku_code"])

        entries = []
        for index, (key, row) in enumerate(sorted(rows.items(), key=ordering)):
            bucket = row["bucket"]
            entries.append(dict(row_key=key, sku_code=bucket["sku_code"], location_id=bucket["location"],
                                batch_type=bucket["batch"]["mode"], batch_no=bucket["batch"].get("batchNo"),
                                unit=bucket["unit"], actual="0" if index % 23 == 0 else str(index % 197 + 1),
                                counter=COUNTER, counted_at=count_time))
        stream = BytesIO()
        formats.write_count(stream, state["task"], "BLIND", entries, revision=state["id"])
        state = _step(service.upload_count, state, "physical.xlsx", stream.getvalue())
        state = _step(service.submit, state, {loc: NOTE for loc in locations.values()})
    with as_account("reviewer"):
        state = _step(service.review_exclusions, state, {carry: handoff_proof})
        details = _entries(service.inspect_review, state)
        choices = {key: dict(source_merge=NOTE, count_merge=NOTE, difference=NOTE, duplicate_evidence={
            row: NOTE for row in value.get("suspected_duplicates", [])
        }) for key, value in details.items()}
        state = _step(service.approve, state, rows={}, buckets=choices, scope_reason=NOTE,
                      transit={"state": "EXCLUDED_WITH_HANDOFF", "reason": NOTE})
        state = _step(service.freeze, state)
        frozen = service.verify_frozen(state["task"], state["id"])
    require(frozen["status"] == "VALID", "synthetic physical freeze did not verify")
    return frozen, held, (len(entries), sum(entry["actual"] == "0" for entry in entries))


def sign_and_execute(frozen, held):
    manifest = frozen["manifest"]
    reference = {"task": manifest["task"], "version": manifest["id"], "digest": frozen["digest"]}
    t0 = held + timedelta(seconds=2)
    time.sleep(max(0, (t0 - signoff._now()).total_seconds()) + 0.1)
    with as_account("maintainer"):
        for target in (None, COMPANY):
            signoff.approve_configuration(target, uuid4().hex, NOTE)
        approved = signoff.approve_t0(
            COMPANY, uuid4().hex, [reference], t0.isoformat(), approval_reference=NOTE, movement_control=NOTE,
            held_since=held.isoformat(), confirmations={manifest["task"]: {
                label: {"user": demo.address("counter" if label == COUNTER else "operator"), "evidence": NOTE}
                for label in (COUNTER, CUSTODIAN)
            }},
        )
    with as_account("signer"):
        plan = signoff.create_plan(COMPANY, uuid4().hex, approved["id"])
        signed = signoff.sign(COMPANY, uuid4().hex, plan["id"], plan["digest"], NOTE)
        require(signed["method"] == "INDEPENDENT", "DEMO signoff must be independent")
        with connection(read_committed=True):
            stored, checksum = signoff._sealed(signoff.PLAN, plan["id"], COMPANY)
            require(checksum == plan["digest"], "opening plan checksum changed")
    groups = sorted(stored["evidence"]["groups"]) or [execution.ZERO]
    with as_account("executor"), demo.scope(demo.Capability.OPENING):
        for index, group in enumerate(groups, 1):
            receipt = execution.execute_group(COMPANY, plan["id"], plan["digest"], group, uuid4().hex)
            require(receipt["sequence"] == index, "opening execution sequence differs from plan")
            print(f"DEMO opening group {index}/{len(groups)} committed.", flush=True)
        require(receipt["status"] == execution.COMPLETE, "incomplete native opening execution")
    return dict(plan=plan["id"], plan_digest=plan["digest"], signature=signed["id"], t0=approved["t0"],
                freeze=reference, groups=len(groups))


def verify_baseline(evidence):
    with as_account("reconciler"), demo.scope(demo.Capability.RECONCILE):
        report = reconciliation.reconcile(COMPANY, evidence["plan"], evidence["plan_digest"], uuid4().hex)
    require(report["status"] == "VERIFIED" and report["state"] == "RECONCILED"
            and report["production_acceptance"] == "PENDING", "independent opening reconciliation failed")
    summary = report["summary"]
    require((summary["expected_buckets"], summary["matched_buckets"], summary["explicit_zero_buckets"],
             summary["differences"], summary["outside_buckets"], summary["unresolved_attempts"]) ==
            (evidence["buckets"], evidence["buckets"], evidence["zeros"], 0, 0, 0),
            "independent reconciliation does not match the frozen scope")
    return {"report": report["id"], "report_digest": report["digest"]}


def run(generation, passwords):
    require(set(passwords) == set(demo.ACCOUNTS), "invalid DEMO account list")
    positions, parents, locations = provision(generation, passwords)
    setup_catalog()
    master = import_catalog()
    manifest, held, (buckets, zeros) = prepare_opening(positions, locations)
    opening = sign_and_execute(manifest, held)
    evidence = dict(generation=generation, master=master, warehouses=parents, locations=locations,
                    buckets=buckets, zeros=zeros, **opening)
    evidence.update(verify_baseline(evidence))
    archive(EVIDENCE, evidence)
    print(f"DEMO RECONCILED: buckets={buckets}, explicit_zero={zeros}, report_sha256={evidence['report_digest']}",
          flush=True)
