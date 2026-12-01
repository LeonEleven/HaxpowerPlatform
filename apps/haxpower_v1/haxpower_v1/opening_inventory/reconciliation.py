"""Independent company opening reconciliation on a guarded stock transaction."""

from collections import Counter, defaultdict
from decimal import Decimal, DecimalException
from time import monotonic

import frappe

from ..access import policy
from ..catalog.dto import ACTIVE
from ..catalog.sku_persistence import SKU
from ..adapters.erpnext import stock_entry as native, warehouse as native_warehouse
from ..inventory import versions
from ..inventory.batch import persistence as batches
from ..inventory.batch.dto import BatchKind
from ..inventory.guard import lock_stock_writes
from ..inventory.operations import persistence as stock
from ..inventory.operations.dto import StockError
from ..inventory.operations.service import _commit
from ..inventory.operations.transaction import connection
from ..inventory.read.facts import Facts
from ..migration.formats import digest
from ..warehouse.persistence import PHYSICAL, WAREHOUSE
from . import company_evidence, configuration, execution, formats as f, grouping, review, signoff, store
from . import reconciliation_attempts

RULE = "company-frozen-buckets-v1"
REPORT = "OPENING_RECONCILIATION"
BLOCKED = "RECONCILIATION_BLOCKED"
COMPLETE = "RECONCILED"
DAMAGE = "OPENING_RECONCILIATION_EVIDENCE_DAMAGED"
OPERATION = policy.Operation.OPENING_RECONCILE
MAX_PAGE = 100
CATEGORIES = {
    "BUCKETS": "buckets", "GROUPS": "group_rows", "ATTEMPTS": "attempt_rows", "RECOVERIES": "recovery_rows",
    "COVERAGE": "coverage", "HANDOFFS": "handoffs", "DISPOSITIONS": "dispositions",
}


def _subject(company):
    lock_stock_writes()
    locked_at = monotonic()
    if not native_warehouse._company(company, locked=True):
        policy.deny()
    signoff._authorize(OPERATION, company)
    execution._isolate(company, allow_restore=True)
    return signoff._control(company), locked_at


def _attempt(checks, label, work):
    try:
        result = work()
    except (StockError, f.Error) as error:
        checks[label] = dict(status="BLOCKED", code=error.code if isinstance(error, StockError) else str(error))
    except (frappe.PermissionError, frappe.DoesNotExistError, KeyError, TypeError, IndexError, ValueError, DecimalException):
        # At this point authorization has already succeeded. A denied private
        # evidence lookup means a missing or wrongly linked record.
        checks[label] = dict(status="BLOCKED", code=DAMAGE)
    else:
        checks[label] = dict(status="VERIFIED")
        return result
    return None


def _bucket_key(bucket):
    return bucket.sku_id, bucket.location_id, str(bucket.batch_kind), bucket.batch_id or ""


def _expected_buckets(plan):
    data = plan["evidence"]
    sku_ids = sorted({row["sku"] for row in data["buckets"].values()})
    mappings = batches.mappings({"sku": ("in", sku_ids)}, locked=True) if sku_ids else []
    index = {(row.sku, row.normalized_key): row for row in mappings}
    expected = {}
    for reference, row in sorted(data["buckets"].items()):
        mode = row["batch"]["mode"]
        mapping = index.get((row["sku"], row["batch_key"]))
        if mapping:
            chosen = batches.validated_identity(mapping)
            f.require(chosen is not None and mapping.kind == mode, "OPENING_RECONCILIATION_BATCH_MAPPING")
        # A missing mapping for a positive real-batch bucket keeps a distinct
        # identity. A zero bucket does not need a native Batch or Bin.
        batch_id = (mapping.name if mapping else "unmapped/" + row["batch_key"]) if mode == BatchKind.BATCH else ""
        key = (row["sku"], row["location"], mode, batch_id)
        lines = [line["actual"] for line in row["lines"]]
        total = Decimal(f.total(lines))
        f.require(lines and key not in expected and total == Decimal(row["total"])
                  and row["unit"] in {"PC", "SET"}
                  and all(Decimal(value) >= 0 and Decimal(value) == Decimal(value).to_integral_value()
                          for value in lines), "OPENING_RECONCILIATION_FROZEN_BUCKET")
        expected[key] = dict(bucket=reference, task=row["task"], unit=row["unit"], expected=f.quantity(total),
                             count_rows=[line["row_key"] for line in row["lines"]], native_batch=mapping.native_batch if mapping else None,
                             mapping=mapping.name if mapping else None)
    return expected


def _buckets(company, expected, facts, transit_location):
    actual = None if facts is None else {
        _bucket_key(bucket): sorted(rows) for bucket, rows in facts.entries.items()
        if bucket.location_id != transit_location
    }
    sku_ids = sorted({key[0] for key in actual or {}})
    units = dict(frappe.db.get_values(SKU, {"name": ("in", sku_ids)}, ("name", "stock_uom"))) if sku_ids else {}
    links = {}
    if actual:
        links = {(row[0], row[1], row[2]): row[3:] for row in frappe.db.sql(
            f"""SELECT l.parent_type,l.parent_id,l.detail_id,l.operation_id,l.line_id
                FROM `tab{stock.LINK}` l JOIN `tab{stock.LOG}` o ON o.name=l.operation_id
                JOIN `tab{stock.DOCUMENT}` d ON d.name=o.document_id
                WHERE d.company=%s AND o.status='Effective'""", (company,),
        )}
    keys = (expected or {}).keys() | (actual or {}).keys()
    result = []
    for sku, location, mode, batch_id in sorted(keys):
        key = sku, location, mode, batch_id
        origin = (expected or {}).get(key)
        rows = (actual or {}).get(key, [])
        amount = f.total(row[-1] for row in rows) if actual is not None else None
        wanted = origin["expected"] if origin else None
        difference = f.difference(amount, wanted or "0") if amount is not None and expected is not None else None
        unit = origin["unit"] if origin else units.get(sku)
        if difference is None:
            status = "UNVERIFIED"
        elif rows and (unit != units.get(sku) or unit not in {"PC", "SET"} or
                       Decimal(amount) != Decimal(amount).to_integral_value()):
            status = "UNIT_OR_PRECISION"
        elif origin is None:
            status = "OUTSIDE" if Decimal(amount) else "OUTSIDE_ZERO_HISTORY"
        elif not rows and Decimal(wanted):
            status = "MISSING"
        elif Decimal(difference):
            status = "SHORT" if Decimal(difference) < 0 else "EXCESS"
        else:
            status = "MATCHED" if Decimal(wanted) else "EXPLICIT_ZERO"
        result.append(dict(
            sku=sku, location=location, batch_kind=mode, batch_id=batch_id if batch_id and not batch_id.startswith("unmapped/") else None,
            bucket=origin["bucket"] if origin else None, task=origin["task"] if origin else None, unit=unit,
            count_rows=origin["count_rows"] if origin else [], expected=wanted, actual=amount, difference=difference,
            status=status, native=[dict(sle=row[0], bundle=row[2], voucher=row[4], detail=row[5], entry=row[6],
                                        quantity=f.quantity(Decimal(row[8])), domain=links.get(tuple(row[3:6])))
                                   for row in rows],
        ))
    return result


def _handoffs(plan, facts):
    expected = plan["evidence"]["baseline"]["handoffs"]
    actual = {"/".join((row["document_id"], row["line_id"])): {
        key: value if key != "dispatched_at" else str(value) for key, value in row.items()
    } for row in facts.transfers if Decimal(row["remaining"]) > 0} if facts is not None else None
    keys = expected.keys() | (actual or {}).keys()
    return [
        dict(id=key, expected=expected[key]["line"] if key in expected else None,
             actual=(actual or {}).get(key), status="UNVERIFIED" if actual is None else
             "MATCHED" if key in expected and expected[key]["line"] == actual.get(key) else "DIFFERENT")
        for key in sorted(keys)
    ]


def _coverage(plan, actual):
    original = plan["evidence"]["positions"]
    return [
        dict(location=key, warehouse=(original.get(key) or (actual or {})[key])[0],
             status="UNVERIFIED" if actual is None else "UNCOVERED" if key not in original else
             "MISSING" if key not in actual else "MAPPED" if original[key] == actual[key] else "MAPPING_CHANGED")
        for key in sorted(original.keys() | (actual or {}).keys())
    ]


def _covered_warehouses(company, positions, original):
    active = set(frappe.db.get_values(WAREHOUSE, {"company": company, "status": ACTIVE, "kind": PHYSICAL},
                                     "name", pluck=True, for_update=True))
    sealed = {row[0] for row in original.values()}
    occupied = {row[0] for row in positions.values()}
    return sorted((active | sealed) - (active & sealed & occupied))


def _approved(plan, control):
    data = plan["evidence"]
    approved, checksum = signoff._sealed(signoff.DECISION, data["t0_approval"], plan["company"], "T0_APPROVAL")
    f.require(data["company"] == plan["company"] and control.t0_approval == approved["id"]
              and checksum == data["t0_approval_digest"] and approved["references"] == data["references"]
              and approved["t0"] == data["t0"] and signoff._stamp(signoff._time(data["t0"])) == data["t0"],
              "OPENING_RECONCILIATION_T0_APPROVAL")
    return True


def _revalidate(company, plan, progress, facts, checks):
    data = plan["evidence"]
    dimensions, observed = signoff._assess(
        company, data["t0_approval"], now=signoff._now(), plan=plan, execution=progress,
        dimensions=checks, facts=facts, compare_physical=False,
        isolated_restore=frappe.local.site.endswith("-restore.localhost"),
    )
    dimensions.pop("signoff", None)
    if observed is not None:
        changed = sorted(field for field in data.keys() | observed.keys() if data.get(field) != observed.get(field))
        if changed:
            checks["plan_dependencies"] = dict(status="BLOCKED", code="OPENING_PLAN_EVIDENCE_DRIFT", fields=changed)
            return None
    return observed


def _native_opening(plan, progress, facts, expected):
    """Verify native receipt semantics independently of the stored fact hashes."""
    from erpnext.stock.utils import get_combine_datetime

    data = plan["evidence"]
    t0 = review.count_time(data["t0"]).replace(tzinfo=None)
    movements = defaultdict(dict)
    for movement in facts.movements:
        if movement.operation in progress.operations:
            movements[movement.operation][movement.line] = movement
    if data["group_rule"] == grouping.LEGACY:
        grouping.check_legacy(data)
    else:
        f.require(data["group_rule"] == grouping.RULE, "OPENING_RECONCILIATION_GROUP_RULE")
    company = plan["company"]
    opening_documents = frappe.db.get_values(stock.DOCUMENT, {"company": company, "document_type": execution.ACTION},
                                            ("name", "status", "effective_operation"), for_update=True)
    opening_requests = frappe.db.get_values(stock.REQUEST, {"company": company, "command": execution.ACTION},
                                           ("name", "actor", "document_id", "result_operation"), for_update=True)
    receipts = [entry for entry in progress.receipts.values() if entry["parent"]]
    f.require({(entry["document"], "Effective", entry["operation"]) for entry in receipts} == set(opening_documents)
              and {(entry["stock_request"], entry["actor"], entry["document"], entry["operation"])
                   for entry in receipts} == set(opening_requests),
              "OPENING_RECONCILIATION_DOMAIN_REQUEST")
    if not receipts:
        return True
    errors = configuration.opening_voucher_errors()
    f.require(not errors, errors[0] if errors else DAMAGE)
    parent_ids = sorted(progress.parents)
    headers = {row.name: row for row in frappe.db.get_values(
        native.ENTRY, {"name": ("in", parent_ids)}, ("name", "company", "purpose", "stock_entry_type", "docstatus", "is_opening",
                            "owner", "add_to_transit", "set_posting_time", "posting_date", "posting_time"),
        as_dict=True, for_update=True,
    )}
    details = defaultdict(dict)
    for row in frappe.db.get_values(native.DETAIL, {"parent": ("in", parent_ids)}, (
        "name", "parent", "idx", "item_code", "s_warehouse", "t_warehouse", "uom", "stock_uom", "qty",
        "transfer_qty", "conversion_factor", "basic_rate", "valuation_rate", "basic_amount", "amount",
        "allow_zero_valuation_rate", "set_basic_rate_manually", "serial_and_batch_bundle",
    ), as_dict=True, order_by="parent,idx", for_update=True):
        details[row.parent][row.name] = row
    sles = defaultdict(list)
    for row in frappe.db.get_values(native.SLE, {"voucher_type": native.ENTRY, "voucher_no": ("in", parent_ids)}, (
        "name", "voucher_no", "voucher_detail_no", "posting_datetime", "valuation_rate", "stock_value",
        "incoming_rate", "stock_value_difference", "actual_qty", "serial_and_batch_bundle",
    ), as_dict=True, for_update=True):
        sles[row.voucher_detail_no].append(row)
    bundles = {row.name: row for row in frappe.db.get_values(native.BUNDLE, {
        "voucher_type": native.ENTRY, "voucher_no": ("in", parent_ids),
    }, ("name", "posting_datetime", "voucher_detail_no", "voucher_no"), as_dict=True, for_update=True)}
    parts = defaultdict(list)
    for row in frappe.db.get_values(native.BUNDLE_ROW, {"parent": ("in", sorted(bundles) or [""])}, (
        "name", "parent", "incoming_rate", "outgoing_rate", "stock_value_difference",
    ), as_dict=True, for_update=True):
        parts[row.parent].append(row)
    expected_by_ref = {row["bucket"]: (key, row) for key, row in expected.items()}
    for entry in receipts:
        parent = entry["parent"]
        header = headers[parent]
        f.require(header.company == plan["company"] and header.docstatus == 1 and header.is_opening == "Yes"
                  and header.purpose == header.stock_entry_type == native.RECEIPT and not header.add_to_transit
                  and header.set_posting_time and header.owner == entry["actor"]
                  and get_combine_datetime(header.posting_date, header.posting_time) == t0,
                  "OPENING_RECONCILIATION_NATIVE_HEADER")
        lines = entry["lines"]
        f.require(len(lines) == len(details[parent]) == len(movements[entry["operation"]]),
                  "OPENING_RECONCILIATION_NATIVE_LINES")
        links = dict(frappe.db.get_values(stock.LINK, {"operation_id": entry["operation"]}, ("line_id", "detail_id")))
        f.require(len(links) == len(lines) and set(links.values()) == details[parent].keys(),
                  "OPENING_RECONCILIATION_NATIVE_LINES")
        log = frappe.db.get_value(stock.LOG, entry["operation"], ("actor", "document_id"), for_update=True)
        f.require(log == (entry["actor"], entry["document"]), "OPENING_RECONCILIATION_EXECUTOR")
        for line in lines:
            detail = details[parent][links[line["line_id"]]]
            key, origin = expected_by_ref[line["bucket"]]
            bucket = data["buckets"][line["bucket"]]
            movement = movements[entry["operation"]][line["line_id"]]
            quantity = Decimal(line["quantity"])
            ledger, = sles[detail.name]
            allocations = [row for row in facts.entries[movement.bucket] if row[0] == ledger.name]
            bundle = bundles[ledger.serial_and_batch_bundle]
            part, = parts[bundle.name]
            f.require(line["batch_id"] == origin["mapping"] and _bucket_key(movement.bucket) == key
                      and quantity > 0 and movement.quantity == quantity
                      and detail.item_code == data["configuration"]["items"][bucket["sku"]]["item"]
                      and not detail.s_warehouse and detail.t_warehouse == data["positions"][bucket["location"]][2]
                      and detail.uom == detail.stock_uom == bucket["unit"] == line["uom"]
                      and Decimal(str(detail.qty)) == Decimal(str(detail.transfer_qty)) == quantity
                      and Decimal(str(detail.conversion_factor)) == 1
                      and detail.allow_zero_valuation_rate and detail.set_basic_rate_manually
                      and ledger.voucher_no == parent and movement.date == ledger.posting_datetime == t0
                      and Decimal(str(ledger.actual_qty)) == quantity
                      and detail.serial_and_batch_bundle == bundle.name and bundle.posting_datetime == t0
                      and bundle.voucher_no == parent and bundle.voucher_detail_no == detail.name
                      and len(allocations) == 1 and allocations[0][-2] == origin["native_batch"]
                      and allocations[0][2] == bundle.name and allocations[0][6] == part.name,
                      "OPENING_RECONCILIATION_NATIVE_LINES")
            f.require(not any(Decimal(str(value or 0)) for value in (
                detail.basic_rate, detail.valuation_rate, detail.basic_amount, detail.amount,
                ledger.valuation_rate, ledger.stock_value, ledger.incoming_rate, ledger.stock_value_difference,
                part.incoming_rate, part.outgoing_rate, part.stock_value_difference,
            )), "OPENING_RECONCILIATION_NATIVE_VALUATION")
    return True


def _financial(company, facts):
    parents = sorted({row[4] for rows in facts.entries.values() for row in rows})
    for table in ("GL Entry", "Payment Ledger Entry"):
        f.require(not frappe.db.exists(table, {
            "company": company, "voucher_type": ("in", [native.ENTRY, "Stock Reconciliation"]),
        }) and (not parents or not frappe.db.exists(table, {
            "voucher_type": native.ENTRY, "voucher_no": ("in", parents),
        })),
            "OPENING_RECONCILIATION_FINANCIAL")
    repost = "Repost Item Valuation"
    f.require(not frappe.db.exists(repost, {"company": company}) and (
        not parents or not frappe.db.exists(repost, {"voucher_type": native.ENTRY, "voucher_no": ("in", parents)})
    ), "OPENING_RECONCILIATION_REPOST")
    return True


def _version_evidence(company, entries):
    versions.verify(company=company, entries=entries)
    return dict(
        generation=versions.epoch(locked=True),
        digest=digest(frappe.db.get_values(
            versions.VERSION, {"company": company}, ("name", "generation", "counter", "fact_digest"),
            order_by="name", for_update=True,
        )),
    )


def _collect(plan, control):
    company, data = plan["company"], plan["evidence"]
    checks, audit, timings = {}, {}, {}
    details = {"buckets": [], "coverage": [], "handoffs": [], "dispositions": []}
    _attempt(checks, "t0_approval", lambda: _approved(plan, control))

    started = monotonic()
    progress = _attempt(checks, "group_receipts", lambda: execution.verified_progress(control, plan))
    _attempt(checks, "execution_attempts", lambda: reconciliation_attempts.audit(plan, progress, audit))
    timings["execution_evidence_seconds"] = monotonic() - started

    started = monotonic()
    entries = _attempt(checks, "native_quantities", lambda: versions._entries(company=company))
    facts = Facts(company, entries=entries) if entries is not None else None
    version_evidence = _attempt(checks, "inventory_versions", lambda: _version_evidence(company, entries)) if (
        entries is not None
    ) else None
    if facts is not None:
        _attempt(checks, "financial_and_repost", lambda: _financial(company, facts))
    transfers = _attempt(checks, "transit_ownership", lambda: facts.transfers) if facts is not None else None
    if transfers is not None:
        _attempt(checks, "domain_movements", lambda: facts.movements)
    timings["native_facts_seconds"] = monotonic() - started

    started = monotonic()
    positions = _attempt(checks, "current_locations", lambda: company_evidence.physical_locations(company))
    details["coverage"] = _coverage(plan, positions)
    uncovered_warehouses = _covered_warehouses(company, positions, data["positions"]) if positions is not None else None
    details["handoffs"] = _handoffs(plan, facts if transfers is not None else None)
    details["dispositions"] = [
        dict(task=task, row=row, outcome=disposition["outcome"],
             **{key: disposition[key] for key in ("location", "bucket", "retained", "transfer", "line")
                if key in disposition})
        for task, rows in sorted(data["exclusions"].items())
        for row, disposition in sorted(rows.items())
    ]
    if uncovered_warehouses or any(row["status"] != "MAPPED" for row in details["coverage"]):
        checks["physical_coverage"] = dict(status="BLOCKED", code="OPENING_COMPANY_LOCATION_COVERAGE")
    if any(row["status"] != "MATCHED" for row in details["handoffs"]):
        checks["transit_lines"] = dict(status="BLOCKED", code="OPENING_COMPANY_TRANSIT_DRIFT")
    if progress is not None:
        # This reconstructs the signed preparation, frozen evidence, configuration
        # and legal original history. Physical quantities are compared below.
        observed = _attempt(checks, "sealed_evidence", lambda: _revalidate(company, plan, progress, facts, checks))
        if observed is None and checks["sealed_evidence"]["status"] == "VERIFIED":
            checks["sealed_evidence"] = dict(status="BLOCKED", code=signoff._block_reason(checks))
    else:
        checks["sealed_evidence"] = dict(status="NOT_EVALUATED")
    timings["sealed_evidence_seconds"] = monotonic() - started

    started = monotonic()
    expected = _attempt(checks, "signed_buckets", lambda: _expected_buckets(plan))
    # Without verified transit ownership, avoid classifying an uncertain
    # transit leaf as physical inventory.
    actual = facts if transfers is not None else None
    details["buckets"] = _buckets(company, expected, actual, facts.transit_location if actual is not None else None)
    unverified = expected is None or actual is None
    counts = Counter(row["status"] for row in details["buckets"])
    differences = sum(counts[status] for status in ("MISSING", "SHORT", "EXCESS", "OUTSIDE", "UNIT_OR_PRECISION"))
    checks["physical_buckets"] = dict(status="BLOCKED", code="OPENING_RECONCILIATION_BUCKET_DIFFERENCE") if (
        differences or unverified
    ) else dict(status="VERIFIED")
    timings["bucket_comparison_seconds"] = monotonic() - started

    started = monotonic()
    if progress is not None and actual is not None and expected is not None:
        _attempt(checks, "native_opening", lambda: _native_opening(plan, progress, facts, expected))
    else:
        checks["native_opening"] = dict(status="NOT_EVALUATED")
    timings["native_opening_seconds"] = monotonic() - started
    signature, code = signoff._current_signature(company, control, plan, digest(plan), signoff._now())
    eligibility = dict(state=control.state, signature_current=signature, signature_code=code,
                       initialization_complete=control.state in signoff.EXECUTION_COMPLETE)
    return dict(
        checks=checks, details=details | {
            key: audit.get(key, []) for key in ("group_rows", "attempt_rows", "recovery_rows")
        },
        summary=dict(
            expected_buckets=len(expected) if expected is not None else None,
            positive_buckets=sum(Decimal(row["expected"]) > 0 for row in expected.values()) if expected is not None else None,
            explicit_zero_buckets=sum(Decimal(row["expected"]) == 0 for row in expected.values()) if expected is not None else None,
            matched_buckets=counts["MATCHED"] + counts["EXPLICIT_ZERO"], differences=differences if not unverified else None,
            outside_buckets=counts["OUTSIDE"], outside_zero_history=counts["OUTSIDE_ZERO_HISTORY"],
            missing_locations=sum(row["status"] in {"MISSING", "UNCOVERED"} for row in details["coverage"]),
            uncovered_warehouses=uncovered_warehouses,
            planned_groups=audit.get("planned_groups"), success_records=audit.get("success_records"),
            unresolved_attempts=audit.get("unresolved"), evidence_counts=audit.get("evidence_counts", {}),
        ),
        facts=dict(signed=digest([data["buckets"], data["baseline"]]),
                   actual=digest(sorted((_bucket_key(bucket), sorted(rows)) for bucket, rows in facts.entries.items()))
                   if facts is not None else None, versions=version_evidence),
        metadata=dict(plan_version=plan["version"], references=data["references"], t0=data["t0"],
                      t0_approval=data["t0_approval"], t0_approval_digest=data["t0_approval_digest"],
                      group_rule=data["group_rule"], configuration_digest=digest(data["configuration"])),
        execution_eligibility=eligibility, timing=timings,
    )


def _event(company, identity):
    if not frappe.db.exists(signoff.DECISION, {"name": identity, "subject": signoff._subject(company), "kind": REPORT}):
        return None
    return signoff._sealed(signoff.DECISION, identity, company, REPORT)


def _latest(company, plan):
    return frappe.db.get_value(
        signoff.DECISION, {"subject": signoff._subject(company), "kind": REPORT, "reference": plan},
        "name", order_by="creation desc, name desc", for_update=True,
    )


def _receipt(report, checksum, *, replay=False):
    return {key: report[key] for key in (
        "company", "id", "version", "plan", "plan_digest", "rule", "actor", "at", "status", "state", "previous",
        "summary", "checks", "timing", "production_acceptance",
    )} | dict(digest=checksum, replay=replay, evidence_scope="OBSERVED_AT_REPORT", packed_bytes=len(store.pack(report)))


def _replay(company, identity, payload):
    saved = _event(company, identity)
    if saved:
        report, checksum = saved
        f.require(report["payload"] == payload and report["actor"] == policy.active_actor(locked=True),
                  "OPENING_RECONCILIATION_REQUEST_CONFLICT")
        return _receipt(report, checksum, replay=True)
    return None


def reconcile(company, identity, checksum, request_id):
    """Append an immutable report and advance opening control in one transaction."""
    company = signoff._company(company)
    request = policy._record_id(request_id)
    identity = policy._record_id(identity)
    f.require(isinstance(checksum, str) and len(checksum) == 64 and all(char in "0123456789abcdef" for char in checksum),
              "OPENING_PLAN_DIGEST_CHANGED")
    attempted_commit = False
    transaction_started = monotonic()
    try:
        with connection(read_committed=True) as db, store.quiet():
            control, locked_at = _subject(company)
            actor = policy.active_actor(locked=True)
            name = digest([REPORT, company, actor, request])
            payload = digest([RULE, company, actor, identity, checksum])
            if prior := _replay(company, name, payload):
                return prior
            f.require(control and control.active_plan == identity, "OPENING_PLAN_INACTIVE")
            plan_checks = {}
            sealed = _attempt(plan_checks, "plan_seal", lambda: signoff._sealed(signoff.PLAN, identity, company))
            if sealed is None:
                evidence = dict(checks=plan_checks, summary={}, details={}, facts={}, metadata={},
                                timing={}, execution_eligibility=dict(status="UNVERIFIED"))
            else:
                plan, actual_digest = sealed
                f.require(actual_digest == checksum, "OPENING_PLAN_DIGEST_CHANGED")
                if str(plan["version"]) != control.plan_version:
                    plan_checks["plan_version"] = dict(status="BLOCKED", code=DAMAGE)
                evidence = _attempt(plan_checks, "evidence", lambda: _collect(plan, control))
                if evidence is None:
                    evidence = dict(checks={}, summary={}, details={}, facts={}, metadata={},
                                    timing={}, execution_eligibility=dict(status="UNVERIFIED"))
                evidence["checks"].update(plan_checks)
            evidence["metadata"].setdefault("plan_version", control.plan_version)
            eligible = control.state in signoff.EXECUTION_COMPLETE
            verified = eligible and all(row["status"] in {"VERIFIED", "REACHED"} for row in evidence["checks"].values())
            if not eligible:
                evidence["checks"]["execution_state"] = dict(status="BLOCKED", code="OPENING_RECONCILIATION_EXECUTION_INCOMPLETE")
            state = (COMPLETE if verified else BLOCKED) if eligible else control.state
            previous = _latest(company, identity)
            version = _event(company, previous)[0]["version"] + 1 if previous else 1
            report = dict(
                id=name, company=company, kind=REPORT, version=version, rule=RULE, actor=actor, plan=identity,
                plan_digest=checksum, payload=payload, previous=previous, at=signoff._stamp(signoff._now()),
                status="VERIFIED" if verified else "BLOCKED", state=state, production_acceptance="PENDING",
                **evidence,
            )
            signoff._authorize(OPERATION, company)
            report["timing"]["guard_before_seal_seconds"] = monotonic() - locked_at
            report["timing"]["transaction_before_seal_seconds"] = monotonic() - transaction_started
            report_started = monotonic()
            execution._seal(report, identity)
            if eligible:
                signoff._update(control, state=state)
            attempted_commit = True
            _commit(db)
            committed_at = monotonic()
            response = _receipt(report, digest(report))
            response["duration"] = dict(transaction_seconds=committed_at - transaction_started,
                                        guard_until_commit_seconds=committed_at - locked_at,
                                        report_and_commit_seconds=committed_at - report_started)
            return response
    except Exception:
        if not attempted_commit:
            raise
        try:
            with connection(read_committed=True), store.quiet():
                _subject(company)
                if prior := _replay(company, name, payload):
                    return prior
        except Exception:
            raise f.Error("OPENING_RECONCILIATION_COMMIT_UNKNOWN") from None
        raise f.Error("OPENING_RECONCILIATION_COMMIT_ROLLED_BACK") from None


def read_report(company, identity, *, category="BUCKETS", offset=0, limit=50):
    """Return a bounded page of historical evidence to a currently authorized actor."""
    company = signoff._company(company)
    f.require(isinstance(identity, str) and len(identity) == 64, DAMAGE)
    f.require(isinstance(category, str) and category in CATEGORIES and
              type(offset) is int and 0 <= offset <= 2**31 - 1 and type(limit) is int and 1 <= limit <= MAX_PAGE,
              "OPENING_RECONCILIATION_PAGE")
    with connection(read_committed=True), store.quiet():
        control, _ = _subject(company)
        saved = _event(company, identity)
        if not saved:
            policy.deny()
        report, checksum = saved
        is_current = bool(control and control.active_plan == report["plan"])
        rows = report["details"].get(CATEGORIES[category], [])
        return _receipt(report, checksum) | dict(
            metadata=report["metadata"], facts=report["facts"], execution_eligibility=report["execution_eligibility"],
            category=category, entries=rows[offset:offset + limit], total=len(rows), offset=offset, limit=limit,
            latest=is_current and _latest(company, report["plan"]) == identity,
            current_control_state=control.state if is_current else None, current_validity="RECHECK_REQUIRED",
        )
