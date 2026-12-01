"""Company scope, preparation provenance and first-initialization evidence."""

from collections import defaultdict
from datetime import datetime
from decimal import Decimal

import frappe

from ..access import policy
from ..adapters.erpnext import stock_entry, warehouse as native_warehouse
from ..approval import policy as approval
from ..catalog.dto import ACTIVE
from ..inventory.operations import persistence as stock
from ..inventory.operations.dto import StockError
from ..inventory.read.facts import Facts
from ..migration import formats as master, plan as migration_plan
from ..migration import service as migration_service, store as migration_store
from ..warehouse.persistence import LOCATION, PHYSICAL, WAREHOUSE
from . import formats as f, review, service, store
from .configuration import BUSINESS_TZ
from .targets import Targets

HISTORY_FIELDS = (
    "files", "dispositions", "field_confirmation", "scope_confirmation", "counts",
    "coverage", "source_coverage", "review", "frozen", "revision",
)


def actor_evidence(data, contacts, t0, held_since, now):
    """Follow the sealed ancestry. Workbook labels are resolved by a separate approval."""
    task = data["task"]
    base = (data["company"], data["locations"], data["mode"], data["source_company"], data["dataset"])
    visited, people, identities, accounts = set(), [], set(), set()
    reported = set()

    def person(actor, reference, at=None):
        if actor not in accounts:
            f.require(isinstance(actor, str) and actor != "Guest" and
                      frappe.db.get_value("User", actor, "name") == actor, "OPENING_PREPARER_IDENTITY_REQUIRED")
            accounts.add(actor)
        people.append([actor, reference, at])

    def physical(label, at, reference, *, effective=True):
        if effective and at is not None:
            when = review.count_time(at)
            f.require(when <= min(t0, now), "OPENING_PHYSICAL_AFTER_T0")
            f.require(held_since <= when, "OPENING_PHYSICAL_BEFORE_CUTOVER_HOLD")
        identity = (label, at, reference)
        if identity not in reported:
            reported.add(identity)
            identities.add(label)
            f.require(label in contacts, "OPENING_PREPARER_IDENTITY_REQUIRED")
            person(contacts[label]["user"], reference, at)

    def revision(identity):
        doc = frappe.db.get_value(store.VERSION, identity, ("name", "task_id"), as_dict=True)
        f.require(doc and doc.name == identity and doc.task_id == task, "OPENING_PREPARATION_CHAIN")
        return service._version(task, identity)

    current = data
    while True:
        identity = current["id"]
        f.require(identity not in visited and current["sequence"] > 0
                  and base == (current["company"], current["locations"], current["mode"],
                               current["source_company"], current["dataset"]), "OPENING_PREPARATION_CHAIN")
        visited.add(identity)
        parent = current["parent"]
        prior = revision(parent) if parent else None
        f.require(current["sequence"] == (prior["sequence"] + 1 if prior else 1),
                  "OPENING_PREPARATION_CHAIN")
        if prior is None or any(current.get(key) != prior.get(key) for key in HISTORY_FIELDS):
            last = current["last_actor"]
            person(last["actor"], identity, last["at"])
        if prior is None or current["counts"] != prior["counts"] or identity == data["id"]:
            for key, row in sorted(current["counts"].items()):
                if row["actual"] is not None:
                    upload = row.get("uploaded") or {}
                    person(upload.get("actor"), row.get("upload") or key, upload.get("at"))
                    physical(row["counter"], row["counted_at"], row.get("upload") or key,
                             effective=identity == data["id"])
        if prior is None or current.get("source_coverage") != prior.get("source_coverage"):
            for key, entry in sorted(current.get("source_coverage", {}).items()):
                for field in ("observer", "custodian"):
                    if field in entry:
                        physical(entry[field], entry.get("observed_at"), key, effective=False)
        if not prior:
            f.require(current["state"] == "DRAFT" and current["prepared"]["actor"] == current["last_actor"]["actor"],
                      "OPENING_PREPARATION_CHAIN")
            break
        current = prior

    for key, entry in sorted(data["review"]["source_coverage"].items()):
        for field in ("observer", "custodian"):
            if field in entry:
                physical(entry[field], entry.get("observed_at"), key)
    for key, entry in sorted(data["review"]["dependencies"]["bindings"].items()):
        seen = {key}
        binding = entry
        while True:
            person(binding["actor"], binding["id"], binding["at"])
            parent = binding.get("previous")
            if not parent:
                break
            f.require(parent not in seen and frappe.db.exists(store.BINDING, parent), "OPENING_PREPARATION_CHAIN")
            seen.add(parent)
            binding = store.open_seal(store.record(store.BINDING, parent))
            f.require(binding.get("original_id") == key and all(
                binding[field] == entry[field] for field in ("company", "dataset", "source_company", "source_id", "kind")
            ), "OPENING_PREPARATION_CHAIN")
    if data["source_company"]:
        # Historical mapping approvals and applications can be shared across opening tasks.
        materials = {f.source_id(row, "material_id") for row in data["sources"].get(f.STOCK, {}).values()}
        namespace = data["dataset"] + "/" + data["source_company"]
        origin_id = master.digest(["legacy-material", data["dataset"], data["source_company"], "company"])
        f.require(frappe.db.exists(store.BINDING, origin_id), "OPENING_PREPARATION_CHAIN")
        origin = store.open_seal(store.record(store.BINDING, origin_id))
        f.require(origin["company"] == data["company"] and origin["source"] == [data["dataset"], data["source_company"]],
                  "OPENING_PREPARATION_CHAIN")
        person(origin["actor"], origin_id, origin["at"])
        migration_versions = {}
        for identity in sorted(materials - {None, ""}):
            entry = dict(namespace=namespace, kind="SKUs", source_id=identity)
            try:
                mapped, mapping = migration_plan._map(master.LEGACY, entry)
                if mapped:
                    key = migration_plan.mapping_key(master.LEGACY, entry)
                    version = frappe.db.get_value(migration_store.IDENTITY, key, "latest_version")
                    f.require(version, "OPENING_PREPARATION_CHAIN")
                    if version in migration_versions:
                        f.require(migration_versions[version] == mapping["plan_digest"], "OPENING_PREPARATION_CHAIN")
                    else:
                        migration_versions[version] = mapping["plan_digest"]
                        for author, reference, created in _migration_history(
                            version, data["dataset"], mapping["plan_digest"],
                        ):
                            person(author, reference, created)
                    fingerprint = master.digest([key, mapped, mapping])
                    person(mapping["reviewer"], fingerprint, mapping["reviewed_at"])
                    person(mapping["executor"], fingerprint)
            except (migration_plan.Blocked, KeyError, ValueError, TypeError, migration_store.DecodeError):
                raise f.Error("OPENING_PREPARATION_CHAIN") from None
    return people, identities



def _migration_history(version, dataset, checksum):
    """Verify the immutable preview chain which supplied a legacy SKU mapping."""
    row = frappe.db.get_value(migration_store.VERSION, version, ("name", "task_id"), as_dict=True)
    f.require(row and row.name == version, "OPENING_PREPARATION_CHAIN")
    task = migration_store.record(migration_store.TASK, row.task_id)
    f.require(task.dataset == dataset and task.source_version == master.LEGACY, "OPENING_PREPARATION_CHAIN")
    seen = set()
    while version:
        f.require(version not in seen, "OPENING_PREPARATION_CHAIN")
        seen.add(version)
        try:
            entry, content = migration_service._version(task, version)
        except (f.Error, frappe.PermissionError, frappe.DoesNotExistError):
            raise f.Error("OPENING_PREPARATION_CHAIN") from None
        if checksum:
            f.require(entry.plan_digest == checksum, "OPENING_PREPARATION_CHAIN")
        yield entry.owner, entry.name, str(entry.creation)
        version = content["parent"]
        checksum = None

def physical_locations(company):
    warehouses = frappe.db.get_values(
        WAREHOUSE, {"company": company, "kind": PHYSICAL, "status": ACTIVE},
        "name", pluck=True, order_by="name", for_update=True,
    )
    targets = Targets(company, {}, locked=True)
    result = {}
    for warehouse in warehouses:
        targets.warehouse(warehouse)
        leaves = frappe.db.get_values(LOCATION, {"warehouse": warehouse, "status": ACTIVE},
                                      "name", pluck=True, order_by="name", for_update=True)
        for identity in leaves:
            leaf, parent = targets.physical_location(identity)
            result[identity] = [warehouse, parent.native_parent, leaf.native_warehouse]
    marked = frappe.db.sql(
        f"""SELECT w.name,w.`{native_warehouse.MARKER}` FROM tabWarehouse w
             WHERE w.company=%s AND COALESCE(w.`{native_warehouse.MARKER}`, '') != '' FOR UPDATE""", (company,),
    )
    bindings = frappe.db.sql(
        f"""SELECT l.native_warehouse,l.name FROM `tab{LOCATION}` l
             JOIN `tab{WAREHOUSE}` w ON w.name=l.warehouse WHERE w.company=%s FOR UPDATE""", (company,),
    )
    f.require(set(marked) == set(bindings), "OPENING_COMPANY_LOCATION_MAPPING")
    native_leaves = [row[-1] for row in result.values()]
    f.require(result and len(set(native_leaves)) == len(native_leaves), "OPENING_COMPANY_LOCATION_MAPPING")
    return result


def tally(data):
    """Freeze row provenance and deterministic warehouse groups with a versioned identity."""
    buckets, groups = {}, defaultdict(list)
    for task in data:
        for key, evidence in sorted(task["review"]["groups"].items()):
            bucket = evidence["bucket"]
            f.require(key not in buckets, "OPENING_COMPANY_DUPLICATE_BUCKET")
            physical = sorted(evidence["physical"], key=lambda row: row["row_key"])
            total = Decimal(f.total(row["actual"] for row in physical))
            f.require(total == Decimal(evidence["result"]["actual"]), "OPENING_COMPANY_BUCKET_TOTAL")
            buckets[key] = {
                **{field: bucket[field] for field in ("sku", "warehouse", "location", "batch", "batch_key", "unit")},
                "task": task["task"],
                "total": f.quantity(total),
                "lines": [{field: row[field] for field in ("row_key", "actual", "upload", "counted_at", "counter", "expected_bucket", "note")}
                          for row in physical],
            }
            if total:
                groups[bucket["warehouse"]].append(key)
    output = {}
    rule = "warehouse-by-bucket-v1"
    for warehouse, keys in sorted(groups.items()):
        # Actual write batches may be sized by a later rule on a new plan.
        keys.sort()
        identity = master.digest([rule, warehouse, [(key, buckets[key]) for key in keys]])[:32]
        output[identity] = dict(
            warehouse=warehouse, buckets=keys,
            lines=[[key, row["row_key"]] for key in keys for row in buckets[key]["lines"] if Decimal(row["actual"]) > 0],
        )
    return buckets, output, rule


def exclusions_and_handoffs(data, locations, buckets):
    references, outside, handoffs = {}, [], {}
    claimed_rows = set()
    for task in data:
        outcomes = task["review"]["source_coverage"]
        stock_rows = task["sources"].get(f.STOCK, {})
        if not stock_rows and not outcomes:
            continue
        targets = Targets(task["company"], task["locations"], locked=True)
        candidates = review.candidates(task, targets, service._bindings(task))
        credited = {source["row"]: bucket for bucket, group in task["review"]["groups"].items()
                    for source in group["sources"]}
        counted = {line["row_key"]: (bucket, line["actual"])
                   for bucket, group in task["review"]["groups"].items() for line in group["physical"]}
        files = {entry["id"]: entry["sha256"] for entry in task["files"] if entry["purpose"] == "legacy"}
        dispositions = task["dispositions"]
        f.require(candidates.keys() == dispositions.keys() and outcomes.keys() <= candidates.keys(),
                  "OPENING_COMPANY_PHYSICAL_EVIDENCE")
        for key, candidate in sorted(candidates.items()):
            raw = stock_rows[key]
            f.require(raw["file"] in files, "OPENING_COMPANY_PHYSICAL_EVIDENCE")
            # The normal key follows the business record across exports. A
            # missing legacy ID can only point to the exact same uploaded row.
            old_id = candidate["source_id"]
            provenance = ("legacy", old_id) if old_id else ("workbook", files[raw["file"]], raw["sheet"], raw["number"])
            identity = (task["dataset"], task["source_company"], provenance)
            outcome = outcomes.get(key, {})
            kind, action = outcome.get("outcome"), dispositions[key]["action"]
            bucket = credited.get(key)
            if kind == "OUTSIDE":
                f.require(action == "OUT_OF_SCOPE", "OPENING_COMPANY_PHYSICAL_EVIDENCE")
                outside.append((identity, task["task"], candidate, outcome))
                continue
            if kind == "DUPLICATE_COVERED":
                f.require(action == "DUPLICATE" and outcome["retained"] == dispositions[key]["duplicate_of"]
                          and credited.get(outcome["retained"]) == outcome["bucket"], "OPENING_COMPANY_PHYSICAL_EVIDENCE")
                continue
            if kind == "HANDOFF":
                f.require(action == "TRANSIT", "OPENING_COMPANY_PHYSICAL_EVIDENCE")
                line = (outcome["transfer"], outcome["line"])
                f.require(line not in handoffs, "OPENING_COMPANY_DUPLICATE_HANDOFF")
                handoffs[line] = outcome
            elif kind == "COVERED":
                covered = (task["task"], outcome["row"])
                bucket = outcome["bucket"]
                f.require(counted.get(outcome["row"]) == (bucket, outcome["actual"])
                          and bucket in buckets and buckets[bucket]["task"] == task["task"],
                          "OPENING_COMPANY_PHYSICAL_EVIDENCE")
                f.require(covered not in claimed_rows, "OPENING_COMPANY_DUPLICATE_PHYSICAL_CLAIM")
                claimed_rows.add(covered)
            elif kind == "ABSENT":
                f.require(outcome["location"] in task["locations"] and outcome["observed_quantity"] == "0",
                          "OPENING_COMPANY_PHYSICAL_EVIDENCE")
            else:
                f.require(not outcome and action == "INCLUDE" and old_id and bucket in buckets,
                          "OPENING_COMPANY_PHYSICAL_EVIDENCE")
            f.require(identity not in references, "OPENING_COMPANY_DUPLICATE_SOURCE")
            references[identity] = (task["task"], candidate, outcome, bucket)

    for identity, task_id, candidate, outcome in outside:
        location = outcome["location"]
        other = references.get(identity)
        f.require(location in locations and other and other[0] != task_id and other[1]["location"] == location
                  and all(candidate[field] == other[1][field] for field in ("sku", "batch", "old", "old_unit"))
                  and other[2].get("outcome") in (None, "ABSENT", "COVERED"),
                  "OPENING_COMPANY_OUTSIDE_UNVERIFIED")
        if other[2].get("outcome") == "ABSENT":
            f.require(other[2]["location"] == location, "OPENING_COMPANY_OUTSIDE_UNVERIFIED")
        else:
            row = buckets.get(other[3])
            f.require(row and row["task"] == other[0] and row["location"] == location
                      and row["sku"] == candidate["sku"]
                      and (candidate["batch"] is None or row["batch"] == candidate["batch"]),
                      "OPENING_COMPANY_OUTSIDE_UNVERIFIED")
    return handoffs


def stock_baseline(company, locations, handoffs, *, execution=None, facts=None, compare_physical=True):
    """Allow clean history or fully reconciled stock funding an identified transit handoff."""
    try:
        facts = facts if facts is not None else Facts(company)
        transfers = facts.transfers
        movements = facts.movements
    except StockError:
        raise f.Error("OPENING_COMPANY_NATIVE_FACTS") from None
    live = {(row["document_id"], row["line_id"]): row for row in transfers if Decimal(row["remaining"]) > 0}
    f.require(live.keys() == handoffs.keys(), "OPENING_COMPANY_TRANSIT_UNACCOUNTED")
    evidence = {}
    operations, transfer_documents, funding = set(), set(), defaultdict(Decimal)
    for identity, outcome in sorted(handoffs.items()):
        line = live[identity]
        original = outcome["evidence_line"]
        f.require(all(line[key] == value for key, value in original.items())
                  and line["source_location_id"] in locations and line["target_location_id"] in locations
                  and line["batch"] == outcome["batch_no"] and Decimal(line["remaining"]) == Decimal(outcome["quantity"]),
                  "OPENING_COMPANY_TRANSIT_DRIFT")
        operations.add(line["operation_id"])
        transfer_documents.add(line["document_id"])
        funding[(line["source_location_id"], line["sku_id"], line["batch_id"])] += Decimal(line["dispatched"])
        evidence["/".join(identity)] = {
            "handoff": outcome,
            "line": {key: str(value) if isinstance(value, datetime) else value for key, value in line.items()},
        }
    if compare_physical:
        expected_physical = execution.physical if execution else {}
        f.require({bucket: quantity for bucket, quantity in facts.balances.items()
                   if quantity and bucket.location_id != facts.transit_location} == expected_physical,
                  "OPENING_COMPANY_EXISTING_PHYSICAL_STOCK")
    expected_funding = defaultdict(Decimal)
    effective, receipt_operations = set(), set()
    for movement in movements:
        effective.add(movement.operation)
        if execution and movement.operation in execution.operations:
            continue
        bucket = movement.bucket
        if movement.action == approval.RECEIPT and movement.quantity > 0:
            receipt_operations.add(movement.operation)
            expected_funding[bucket.location_id, bucket.sku_id, bucket.batch_id] += movement.quantity
        elif movement.action == stock_entry.TRANSFER and movement.operation in operations:
            f.require(movement.document in transfer_documents, "OPENING_COMPANY_NATIVE_HISTORY")
        else:
            raise f.Error("OPENING_COMPANY_NATIVE_HISTORY")
    f.require(funding == expected_funding, "OPENING_COMPANY_NATIVE_HISTORY")
    logged = frappe.db.sql(
        f"""SELECT o.name FROM `tab{stock.LOG}` o JOIN `tab{stock.DOCUMENT}` d ON o.document_id=d.name
            WHERE d.company=%s AND o.status='Effective' FOR UPDATE""", (company,), pluck=True,
    )
    f.require(set(logged) == effective and (not execution or execution.operations <= effective),
              "OPENING_COMPANY_NATIVE_HISTORY")
    other = (
        ("Purchase Receipt", {}), ("Delivery Note", {}),
        ("Purchase Invoice", {"update_stock": 1}), ("Sales Invoice", {"update_stock": 1}),
        ("Stock Reservation Entry", {}), ("Repost Item Valuation", {}),
    )
    for table, filters in other:
        if frappe.get_meta(table).has_field("company"):
            f.require(not frappe.db.exists(table, dict(filters, company=company)), "OPENING_COMPANY_NATIVE_HISTORY")
    # This compares the entire company history, including unmanaged native documents,
    # canceled rows, unlinked bundles, orphan Bins and valuation/financial side effects.
    entries = {tuple(row) for rows in facts.entries.values() for row in rows}
    native_sles = frappe.db.get_values(
        "Stock Ledger Entry", {"company": company}, ("name", "valuation_rate", "stock_value", "posting_datetime"),
        order_by="name", for_update=True,
    )
    f.require({row[0] for row in native_sles} == {row[0] for row in entries}
              and not any(row[1] or row[2] or row[3] is None for row in native_sles), "OPENING_COMPANY_NATIVE_HISTORY")
    parents = {row[4] for row in entries}
    original_entries = {row for row in entries if not execution or row[4] not in execution.parents}
    original_parents = {row[4] for row in original_entries}
    bundles = {row[2] for row in entries}
    for doctype, expected in (("Stock Entry", parents), ("Stock Reconciliation", set())):
        rows = frappe.db.get_values(doctype, {"company": company}, "name", pluck=True, for_update=True)
        f.require(set(rows) == expected, "OPENING_COMPANY_NATIVE_HISTORY")
    # Also find unreferenced bundles whose Company and warehouse indexes were damaged.
    company_bundles = frappe.db.sql(
        """SELECT b.name FROM `tabSerial and Batch Bundle` b LEFT JOIN tabWarehouse w ON w.name=b.warehouse
           WHERE b.company=%s OR w.company=%s
              OR (b.voucher_type=%s AND b.voucher_no IN %s) OR b.voucher_detail_no IN %s
           FOR UPDATE""", (company, company, stock_entry.ENTRY,
                           tuple(sorted(original_parents)) or (None,),
                           tuple(sorted({row[5] for row in original_entries})) or (None,)), pluck=True,
    )
    f.require(set(company_bundles) == bundles, "OPENING_COMPANY_NATIVE_HISTORY")
    if receipt_operations:
        receipt_vouchers = set(frappe.db.get_values(
            stock.LINK, {"operation_id": ("in", sorted(receipt_operations)), "parent_type": stock_entry.ENTRY},
            "parent_id", pluck=True, for_update=True,
        ))
        f.require(receipt_vouchers and receipt_vouchers <= original_parents,
                  "OPENING_BASELINE_RECEIPT_NATIVE_LINK")
        try:
            stock_entry.verify_receipt_history(company, receipt_vouchers)
        except StockError as error:
            raise f.Error(error.code) from None
    financial = ("GL Entry", "Payment Ledger Entry")
    f.require(not any(frappe.db.exists(
        table, {"company": company, "voucher_type": ("in", ["Stock Entry", "Stock Reconciliation"])},
    ) for table in financial), "OPENING_COMPANY_NATIVE_HISTORY")
    if parents:
        native_details = frappe.db.get_values(
            stock_entry.DETAIL, {"parent": ("in", sorted(parents))},
            ("parent", "name", "parenttype", "parentfield", "docstatus"), for_update=True,
        )
        f.require(set(native_details) == {
            (row[4], row[5], stock_entry.ENTRY, "items", 1) for row in entries
        }, "OPENING_COMPANY_NATIVE_DETAILS")
        marked_opening = set(frappe.db.get_values(
            "Stock Entry", {"name": ("in", sorted(parents)), "is_opening": "Yes"},
            "name", pluck=True, for_update=True,
        ))
        f.require(marked_opening == (execution.parents if execution else set())
                  and not any(frappe.db.exists(table, {
                      "voucher_type": "Stock Entry", "voucher_no": ("in", sorted(parents)),
                  })
                              for table in financial), "OPENING_COMPANY_NATIVE_HISTORY")
    bins = frappe.db.sql(
        """SELECT b.name,b.actual_qty,b.valuation_rate,b.stock_value,b.item_code,b.warehouse FROM tabBin b
           LEFT JOIN tabWarehouse w ON w.name=b.warehouse
           WHERE b.company=%s OR w.company=%s ORDER BY b.name FOR UPDATE""", (company, company),
    )
    relevant = {tuple(row) for row in frappe.db.get_values(
        "Stock Ledger Entry", {"company": company}, ("item_code", "warehouse")
    )}
    f.require(all(not rate and not value and (item, warehouse) in relevant
                  for _, qty, rate, value, item, warehouse in bins), "OPENING_COMPANY_NATIVE_FACTS")
    dispatched = frappe.db.get_values(stock.DOCUMENT, {
        "company": company, "document_type": approval.TRANSFER,
        "status": ("in", [approval.PENDING, approval.READY, "Draft"]),
    }, "name", pluck=True, for_update=True)
    f.require(not dispatched, "OPENING_COMPANY_TRANSIT_UNACCOUNTED")
    if execution:
        entries = original_entries
        bins = execution.original_bins(bins)
    history_names = {row[0] for row in entries}
    timing = [(row[0], row[3]) for row in native_sles if row[0] in history_names]
    latest = max((date for _, date in timing), default=None)
    return dict(handoffs=evidence, native_history=master.digest(sorted(entries)),
                bins=master.digest([[str(value) for value in row] for row in bins]),
                native_timing=master.digest([[name, date.isoformat()] for name, date in timing]),
                native_latest=latest.replace(tzinfo=BUSINESS_TZ).isoformat(timespec="microseconds") if latest else None)
