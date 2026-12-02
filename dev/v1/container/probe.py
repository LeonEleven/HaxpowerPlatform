"""Collect narrowly scoped, credential-free integration evidence."""

import json
from pathlib import Path
import sys

import frappe
import haxpower_v1

from bench import IS_DEMO, LOCK, PROJECT, TARGETS, check_targets, require


DOCTYPE = "HP V1 Migration Sample"
PATCH = "haxpower_v1.patches.backfill_migration_sample"
FAULT_PATCH = "haxpower_v1.patches.rehearsal_failure"
SAMPLE_ID = "v1-synthetic-001"
SAMPLE_TEXT = "Synthetic V1 migration sample"


def identity_evidence(site):
    schema, user, version = frappe.db.sql("SELECT DATABASE(), CURRENT_USER(), VERSION()")[0]
    require(schema == user.split("@")[0] == TARGETS[site], "incorrect live database identity")
    require(version.split("-", 1)[0] == LOCK["tools"]["mariadb"], "unexpected server version")
    require(set(frappe.get_installed_apps()) == {"frappe", "erpnext", "haxpower_v1"}, "unexpected installed apps")
    require(frappe.get_hooks("app_name", app_name="haxpower_v1") == ["haxpower_v1"]
            and frappe.get_hooks("app_title", app_name="haxpower_v1") == ["HaxpowerPlatform"],
            "unexpected App hooks")
    require(frappe.db.get_value("Module Def", "HP V1", "app_name") == "haxpower_v1"
            and frappe.get_meta(DOCTYPE).module == "HP V1", "unexpected module or DocType owner")
    return {"site": site, "database": schema, "database_user": user.split("@")[0],
            "mariadb": version, "apps": frappe.get_installed_apps(),
            "module": "HP V1", "doctype": DOCTYPE, "app_version": haxpower_v1.__version__}


def snapshot():
    schema = frappe.db.sql("SHOW CREATE TABLE `tabHP V1 Migration Sample`")[0][1]
    columns = frappe.db.get_table_columns(DOCTYPE)
    fields = ["name", "sample_id", "sample_text", "creation", "modified"]
    if "baseline_revision" in columns:
        fields.append("baseline_revision")
    rows = frappe.get_all(DOCTYPE, fields=fields, order_by="name")
    logs = frappe.get_all("Patch Log", filters={"patch": ["in", [PATCH, FAULT_PATCH]]},
                          fields=["name", "patch", "skipped", "creation"], order_by="name")
    catalog = {}
    if frappe.db.table_exists("HP V1 Product Specification"):
        from catalog_probe import snapshot as catalog_snapshot

        catalog = catalog_snapshot()
    sku = {}
    if frappe.db.table_exists("HP V1 Stock Item"):
        from sku_probe import snapshot as sku_snapshot

        sku = sku_snapshot()
    warehouse = {}
    if frappe.db.table_exists("HP V1 Warehouse"):
        from warehouse_probe import snapshot as warehouse_snapshot

        warehouse = warehouse_snapshot()
    access = {}
    if frappe.db.table_exists("HP V1 Warehouse Access"):
        from access_probe import snapshot as access_snapshot

        access = access_snapshot()
    batch = {}
    if frappe.db.table_exists("HP V1 Batch Mapping"):
        from batch_probe import snapshot as batch_snapshot

        batch = batch_snapshot()
    operations = {}
    if frappe.db.table_exists("HP V1 Stock Document"):
        from stock_probe import snapshot as stock_snapshot

        operations = stock_snapshot()
    inventory = {}
    for table in ('HP V1 Inventory Epoch','HP V1 Inventory Version','HP V1 Stock Count','HP V1 Stock Count Line'):
        if frappe.db.table_exists(table):
            inventory[table] = dict(schema=frappe.db.sql(f'SHOW CREATE TABLE `tab{table}`')[0][1],
                                    rows=frappe.get_all(table,fields=['*'],order_by='name'))
    approval = {}
    for table in ("Approval Settings", "Approval Setting Change", "Approval Submission", "Approval Event", "Approval Request"):
        doctype = f"HP V1 {table}"
        if frappe.db.table_exists(doctype):
            approval[doctype] = {
                "schema": frappe.db.sql(f"SHOW CREATE TABLE `tab{doctype}`")[0][1],
                "rows": frappe.get_all(doctype, fields=["*"], order_by="name"),
            }
    corrections = {}
    for table in ("HP V1 Stock Correction", "HP V1 Correction Review"):
        if frappe.db.table_exists(table):
            corrections[table] = {
                "schema": frappe.db.sql(f"SHOW CREATE TABLE `tab{table}`")[0][1],
                "rows": frappe.get_all(table, fields=["*"], order_by="name"),
            }
    reporting = {}
    for doctype in ("HP V1 Export", "HP V1 Export Download"):
        if frappe.db.table_exists(doctype):
            reporting[doctype] = frappe.get_all(doctype, fields=["*"], order_by="name")
    formal_catalog = {
        table: frappe.get_all(table, fields=["*"], order_by="name")
        for table in ("HP V1 Specification Identifier", "HP V1 Catalog Number", "HP V1 Catalog Configuration")
        if frappe.db.table_exists(table)
    }
    migrations = {}
    for kind in ("Task", "Version", "File", "Source", "Approval", "Result", "Identity"):
        table = f"HP V1 Migration {kind}"
        if frappe.db.table_exists(table) and (records := frappe.get_all(table, fields=["*"], order_by="name")):
            migrations[table] = records
    opening = {}
    for kind in ("Task", "Version", "File", "Binding"):
        table = f"HP V1 Opening {kind}"
        if frappe.db.table_exists(table) and (records := frappe.get_all(
            table, fields=["name", "checksum", *(["current_version"] if kind == "Task" else [])], order_by="name",
        )):
            opening[table] = records
    opening_signoff = {
        kind: records for kind in ("Control", "Plan", "Decision")
        if frappe.db.table_exists(f"HP V1 Opening {kind}") and (records := frappe.get_all(
            f"HP V1 Opening {kind}", fields=["*"], order_by="name",
        ))
    }
    posted = {table: frappe.get_all(table, fields=["*"], order_by="name") for table in (
        "Stock Entry", "Stock Entry Detail", "Serial and Batch Bundle", "Serial and Batch Entry",
        "Stock Ledger Entry", "Bin", "GL Entry", "Payment Ledger Entry", "Repost Item Valuation",
        "Stock Reconciliation", "Stock Reconciliation Item",
    )}
    return {"access": access, "approval": approval, "batch": batch, "operations": operations, "schema": schema, "rows": rows,
            "patches": logs, "catalog": catalog, "sku": sku,
            "warehouse": warehouse, "posted": posted, "inventory": inventory, "corrections": corrections,
            "reporting": reporting, "formal_catalog": formal_catalog, "migrations": migrations, "opening": opening,
            "opening_signoff": opening_signoff}


def main(action, site):
    require(not IS_DEMO or action == "identity", "engineering probes cannot target the persistent DEMO")
    require(check_targets(site), "unexpected or missing probe site")
    frappe.init(site=site, sites_path=str(Path.cwd()))
    frappe.connect()
    try:
        if PROJECT.startswith("haxpower-v1-ci-"):
            # Upgrade and recovery share a site and create distinct identities.
            # Keep their fixture budget local to this CLI process.
            frappe.conf.throttle_user_limit = 256
            frappe.conf.max_queued_jobs = 10000
        if action == "identity":
            print(json.dumps(identity_evidence(site), sort_keys=True))
        elif action == "snapshot":
            print(frappe.as_json(snapshot()))
        elif action == "seed":
            require(not frappe.db.exists(DOCTYPE, SAMPLE_ID), "synthetic record already exists")
            frappe.get_doc(doctype=DOCTYPE, sample_id=SAMPLE_ID, sample_text=SAMPLE_TEXT).insert(
                ignore_permissions=True
            )
            frappe.db.commit()
        elif action in {"opening", "opening-signoff", "opening-upgrade-baseline", "opening-recovered", "opening-execution-small"}:
            from opening_probe import recovered, run as opening

            if action == "opening-recovered":
                recovered()
            else:
                opening(site, with_signoff=action in {"opening-signoff", "opening-execution-small"},
                        preparation_only=action == "opening-upgrade-baseline",
                        execute_small=action == "opening-execution-small")
        elif action in {"opening-native-t0", "opening-native-t0-historical", "opening-execution-upgrade"}:
            from opening_native_t0_probe import probe, verify_legacy

            if action == "opening-execution-upgrade":
                completed = verify_legacy(json.load(sys.stdin))
                print("OPENING_COMPLETED=" + json.dumps(completed), flush=True)
            else:
                fixture = probe(architecture=action == "opening-native-t0")
                if fixture:
                    print("OPENING_LEGACY_FIXTURE=" + json.dumps(fixture), flush=True)
        elif action == "opening-signoff-multi":
            from opening_signoff_probe import multi

            multi(site)
        elif action == "opening-scale-seed":
            require(PROJECT.startswith("haxpower-v1-ci-"), "opening scale seed requires a disposable project")
            identity_evidence(site)
            from haxpower_v1.adapters.erpnext.stock_entry import RECEIPT
            from haxpower_v1.catalog.test_sku import make_item_group

            if not frappe.db.exists("Item Group", {"is_group": 0}):
                make_item_group("SYNTHETIC-OPENING-SCALE")
            if not frappe.db.exists("Stock Entry Type", RECEIPT):
                frappe.get_doc(doctype="Stock Entry Type", purpose=RECEIPT, is_standard=1).insert(set_name=RECEIPT)
            frappe.db.commit()
        elif action in {"master-migration-review", "master-migration-scale"}:
            from migration_review_probe import run, scale

            if action.endswith("scale"):
                fixture = scale(site)
                print("OPENING_SCALE_REPORT=" + json.dumps(fixture), flush=True)
            else:
                run(site)
        elif action == "opening-reconciliation-upgrade":
            from opening_reconciliation_probe import closed
            from opening_probe import _settings
            from haxpower_v1.adapters.erpnext import item

            fixture = json.load(sys.stdin)
            frappe.conf[item.SETTINGS] = _settings()
            closed(fixture["company"], fixture["actors"], fixture["plan"], count=1, zeros=0, physical=3, transit=5)
        elif action == "opening-partial-upgrade":
            from opening_probe import run as opening

            partial = opening(site, with_signoff=True, execute_small=True, partial=True)
            print("OPENING_PARTIAL=" + json.dumps(partial), flush=True)
        elif action == "opening-reconciliation-resume":
            from opening_execution_probe import resume_upgraded
            from opening_probe import _settings
            from haxpower_v1.adapters.erpnext import item

            frappe.conf[item.SETTINGS] = _settings()
            resume_upgraded(json.load(sys.stdin))
        elif action == "opening-reconciliation-restored":
            from opening_reconciliation_probe import restore_verify

            restore_verify(json.load(sys.stdin))
        elif action in {"master-migration", "master-migration-recovered"}:
            from migration_probe import recovered, run

            recovered() if action.endswith("-recovered") else run(site)
        elif action == "formal-catalog":
            from formal_catalog_probe import run

            run(site)
        elif action in ("seed-formal-upgrade", "verify-formal-upgrade"):
            from formal_catalog_probe import seed_upgrade, verify_upgrade

            (seed_upgrade if action == "seed-formal-upgrade" else verify_upgrade)()
        elif action == "seed-catalog":
            from catalog_probe import seed

            seed()
        elif action == "seed-skus":
            from sku_probe import seed

            seed()
        elif action == "sku-concurrency":
            from sku_probe import verify_concurrency

            verify_concurrency(site)
        elif action == "catalog-permissions":
            from catalog_probe import verify_native_denials

            verify_native_denials(site)
        elif action == "verify-skus":
            from sku_probe import verify_seed

            verify_seed()
        elif action == "seed-warehouses":
            from warehouse_probe import seed

            seed()
        elif action in {"warehouse-concurrency", "warehouse-http"}:
            from warehouse_probe import verify_concurrency, verify_http

            (verify_concurrency if action == "warehouse-concurrency" else verify_http)(site)
        elif action == "seed-access":
            from access_probe import seed_existing_grant

            seed_existing_grant()
        elif action == "verify-access":
            from access_probe import verify_existing_grant

            verify_existing_grant()
        elif action in {"seed-batches", "batch-verify"}:
            from batch_probe import seed_existing, verify_concurrency

            seed_existing() if action == "seed-batches" else verify_concurrency(site)
        elif action in {"stock-execution", "verify-stock"}:
            from stock_probe import run, verify_persisted

            run(site) if action == "stock-execution" else verify_persisted()
        elif action in {"receipt-seed", "receipt-execution"}:
            from receipt_probe import run, seed

            seed() if action == "receipt-seed" else run(site)
        elif action in {"issue-execution", "issue-reconcile-history"}:
            from issue_probe import run, verify_receipts

            run(site) if action == "issue-execution" else verify_receipts()
        elif action in {"transfer-dispatch", "transfer-reconcile-history"}:
            from transfer_probe import run, verify_history

            run(site) if action == "transfer-dispatch" else verify_history()
        elif action == "seed-transfer-history":
            from transfer_probe import seed_history

            seed_history()
        elif action in {"transfer-followup", "settle-transfer-history", "resume-transfer-history"}:
            from transfer_followup_probe import run, settle_history

            if action == "transfer-followup":
                run(site)
            else:
                settle_history(recovered=action == "resume-transfer-history")
        elif action in {"continue-v112-history", "resume-v112-history"}:
            from transfer_followup_probe import continue_v112_history

            continue_v112_history(recovered=action == 'resume-v112-history')
        elif action == "verify-inventory-versions":
            from haxpower_v1.inventory import versions
            from haxpower_v1.inventory.guard import lock_stock_writes

            lock_stock_writes()
            history=versions.verify()
            require(bool(history), 'upgrade did not backfill any native quantity history')
            print(f'Inventory epoch ready: {len(history)} historical buckets, including zero/transit; native facts verified.')
        elif action == "version-backfill-fault":
            from count_probe import backfill_fault

            backfill_fault()
        elif action in {'count-recovery-prepare','count-recovery-finish'}:
            from count_probe import recovery_prepare, recovery_finish

            (recovery_prepare if action=='count-recovery-prepare' else recovery_finish)()
        elif action in {"approval", "approval-recovery-prepare", "approval-recovery-finish"}:
            from approval_probe import recovery_finish, recovery_prepare, run

            if action == "approval":
                run(site)
            else:
                (recovery_prepare if action.endswith("prepare") else recovery_finish)()
        elif action == "correction-baseline":
            from approval_probe import correction_baseline

            correction_baseline()
        elif action in {"stock-correction", "correction-recovery-prepare", "correction-recovery-finish"}:
            from correction_probe import recovery_finish, recovery_prepare, run

            if action == "stock-correction":
                run(site)
            else:
                (recovery_prepare if action.endswith("prepare") else recovery_finish)()
        elif action == "stock-count-native":
            from count_probe import native_boundaries

            native_boundaries(site)
        elif action == "stock-count-extended":
            from count_probe import extended

            extended(site)
        elif action == "stock-count":
            from count_probe import run

            run(site)
        elif action in ("inventory-reporting", "inventory-reporting-recovered"):
            from report_probe import run, verify_recovered

            (run if action == "inventory-reporting" else verify_recovered)(site)
        elif action == "inventory-history-scale":
            from report_probe import measure_native_history

            measure_native_history(site)
        elif action == "access-http":
            from access_probe import verify_http

            verify_http(site)
        else:
            raise ValueError("unknown probe action")
    finally:
        frappe.destroy()


if __name__ == "__main__":
    main(*sys.argv[1:])
