"""Source dispositions and reconciled physical count manifests."""

from collections import Counter, defaultdict
from datetime import datetime
from unicodedata import normalize

from ..catalog.initial_configuration import FORMAL_UNIT_LIMITS
from ..inventory.batch.dto import BatchError, NormalizationStatus
from ..inventory.batch.normalization import FORMAL_VERSION, normalize_selection, selection_key
from ..inventory.operations.dto import QuantitySign
from ..inventory.operations.quantity import quantity_text
from ..migration.formats import digest
from . import formats as f

PLACEHOLDERS = {"0", "-", "n/a", "unknown", "未知"}
REASONS = {"DUPLICATE", "OUT_OF_SCOPE", "MISSING_MASTER", "TRANSIT", "INVALID_SOURCE"}


def reason(value):
    f.require(isinstance(value, str) and 0 < len(value.strip()) <= 1000 and len(value) <= 1000,
              "OPENING_REASON_REQUIRED")
    return value.strip()


def index(data, kind):
    rows = data["sources"].get(kind, {})
    keys = [(f.source_id(row, "company_id"), f.source_id(row, "id")) for row in rows.values()]
    counts = Counter(keys)
    return {key: row for key, row in zip(keys, rows.values()) if all(key) and counts[key] == 1}


def parse_batch(mode, number):
    selection = {"mode": mode}
    if mode != "NO_BATCH" or number is not None:
        selection["batchNo"] = number
    parsed = normalize_selection(selection)
    f.require(not parsed.normalization or parsed.normalization.status == NormalizationStatus.EXACT,
              "OPENING_BATCH_EXACT_REQUIRED")
    return selection, parsed, selection_key(parsed)


def suggest_batch(row):
    raw = row["cells"]["product_no"]
    if raw["kind"] == "blank":
        return None, "BATCH_EXCEL_BLANK"
    if raw["kind"] == "text" and raw["value"] == "":
        return {"mode": "NO_BATCH"}, "BATCH_EMPTY_TEXT_UNPROVEN"
    if raw["kind"] not in {"text", "number"}:
        return None, "BATCH_SOURCE_TYPE"
    value = raw["value"]
    try:
        parsed = normalize_selection({"mode": "BATCH", "batchNo": value})
    except BatchError as exc:
        return None, str(exc)
    candidate = parsed.normalization.candidate
    if candidate.casefold() in PLACEHOLDERS:
        issue = "BATCH_PLACEHOLDER"
    elif raw["kind"] == "number":
        issue = "BATCH_NUMERIC_TYPE"
    elif candidate != value:
        issue = "BATCH_TRIM_REVIEW"
    else:
        issue = None
    return {"mode": "BATCH", "batchNo": candidate}, issue


def bucket(targets, sku_id, location, mode, number):
    loc, parent = targets.location(location)
    sku, brand = targets.sku(sku_id)
    selection, parsed, key = parse_batch(mode, number)
    targets.batch(sku, parsed, key)
    identity = digest([targets.company, sku.name, loc.name, key])
    return dict(key=identity, sku=sku.name, sku_code=sku.code, product=sku.display_name, brand=brand,
                warehouse=parent.name, warehouse_name=parent.display_name, location=loc.name,
                location_name=loc.display_name, batch=selection, batch_key=key, policy=FORMAL_VERSION,
                unit=sku.stock_uom)


def _try(callback, issues):
    try:
        return callback()
    except (f.Error, BatchError) as exc:
        issues.add(str(exc))
        return None


def candidates(data, targets, bindings):
    company = data["source_company"]
    warehouses = index(data, f.WAREHOUSE)
    areas = index(data, f.AREA)
    area_types = index(data, f.AREA_TYPE)
    stocks = data["sources"].get(f.STOCK, {})
    counts = Counter((f.source_id(row, "company_id"), f.source_id(row, "id")) for row in stocks.values())
    output = {}
    for key, row in stocks.items():
        issues = set()
        origin = f.source_id(row, "company_id")
        identity = f.source_id(row, "id")
        wh_id = f.source_id(row, "warehouse_id")
        area_id = f.source_id(row, "wh_area_id")
        material = f.source_id(row, "material_id")
        if origin != company or not identity:
            issues.add("SOURCE_ID_INVALID")
        if counts[origin, identity] > 1:
            issues.add("DUPLICATE_SOURCE")
        wh = warehouses.get((origin, wh_id))
        area = areas.get((origin, area_id))
        if not wh:
            issues.add("SOURCE_WAREHOUSE_MISSING")
        if not area:
            issues.add("SOURCE_LOCATION_MISSING")
        elif f.source_id(area, "warehouse_id") != wh_id:
            issues.add("SOURCE_LOCATION_CONFLICT")
        if wh and (f.value(wh, "status") or "").upper() not in {"ACTIVE", "1", "ENABLED"}:
            issues.add("SOURCE_WAREHOUSE_STATUS")
        if area:
            if (f.value(area, "enable_flag") or "").upper() not in {"ACTIVE", "1", "TRUE", "ENABLED"}:
                issues.add("SOURCE_LOCATION_STATUS")
            type_id = f.source_id(area, "area_type_id")
            area_type = area_types.get((origin, type_id))
            if not area_type or (f.value(area_type, "status") or "").upper() not in {"ACTIVE", "1", "ENABLED"}:
                issues.add("SOURCE_AREA_TYPE_REVIEW")
        target_wh = bindings.get((f.WAREHOUSE, wh_id)) if wh else None
        location = bindings.get((f.AREA, area_id)) if area else None
        target_loc = location["target"] if location else None
        if target_wh:
            _try(lambda: targets.warehouse(target_wh["target"]), issues)
        if target_loc in data["locations"]:
            _try(lambda: targets.location(target_loc), issues)
        if not target_wh or not location:
            issues.add("SOURCE_POSITION_MAPPING_MISSING")
        elif (target_wh["target"] != location["warehouse"]
              or (target_loc in data["locations"] and data["locations"][target_loc] != target_wh["target"])):
            issues.add("SOURCE_TARGET_POSITION_CONFLICT")
        if target_loc and target_loc not in data["locations"]:
            issues.add("SOURCE_POSITION_OUTSIDE_SCOPE")
        sku = legacy_code = None
        if material and origin == company:
            resolved = _try(lambda: targets.source_sku(data["dataset"] + "/" + company, material), issues)
            if resolved:
                sku, legacy_code = resolved
        else:
            issues.add("OPENING_SKU_SOURCE_MISSING")
        target = _try(lambda: targets.sku(sku), issues) if sku else None
        unit = f.text(row, "unit")
        if target and target[0].stock_uom != unit:
            issues.add("SOURCE_UNIT_CLEANUP" if unit and unit.strip() == target[0].stock_uom
                       else "SOURCE_UNIT_UNCOMPARABLE")
        old = f.decimal(row["cells"]["quantity"])
        if old is None:
            issues.add("SOURCE_QUANTITY_INVALID")
        elif old < 0:
            issues.add("SOURCE_QUANTITY_NEGATIVE")
        if old is not None and target and old != old.to_integral_value():
            issues.add("SOURCE_QUANTITY_PRECISION")
        batch, batch_issue = suggest_batch(row)
        if batch_issue:
            issues.add(batch_issue)
        output[key] = dict(source_id=identity, source_company=origin, material=material,
                           warehouse_id=wh_id, location_id=area_id, sku=sku, legacy_sku_code=legacy_code,
                           location=target_loc, old=old is not None and f.quantity(old) or None,
                           old_unit=unit, batch=batch, issues=sorted(issues))
    similar = defaultdict(set)
    for entry in output.values():
        candidate = (entry["batch"] or {}).get("batchNo")
        if entry["sku"] and candidate:
            similar[(entry["sku"], normalize("NFKC", candidate).casefold())].add(candidate)
    for entry in output.values():
        candidate = (entry["batch"] or {}).get("batchNo")
        if entry["sku"] and candidate:
            others = similar[entry["sku"], normalize("NFKC", candidate).casefold()] - {candidate}
            if others:
                entry["similar"] = sorted(others)[:20]
    return output


def normalize_dispositions(choices, preview, actor):
    output = {}
    f.require(isinstance(choices, dict) and choices.keys() <= preview.keys(), "OPENING_SOURCE_DISPOSITION")
    for key, decision in choices.items():
        f.require(isinstance(decision, dict) and set(decision) <= {
            "action", "reason", "acknowledge", "batch", "location", "reference", "duplicate_of",
        }, "OPENING_SOURCE_DISPOSITION")
        f.require(isinstance(decision.get("action"), str) and decision["action"] in REASONS | {"INCLUDE"},
                  "OPENING_SOURCE_DISPOSITION")
        acknowledged = decision.get("acknowledge", [])
        f.require(isinstance(acknowledged, list) and all(isinstance(issue, str) for issue in acknowledged)
                  and len(acknowledged) <= 24, "OPENING_SOURCE_DISPOSITION")
        for field in ("location", "duplicate_of"):
            f.require(field not in decision or isinstance(decision[field], str), "OPENING_SOURCE_DISPOSITION")
        output[key] = dict(decision, reason=reason(decision.get("reason")), **actor)
    return output


def references(data, targets, bindings, *, preview=None):
    if preview is None:
        preview = candidates(data, targets, bindings)
    decisions = data["dispositions"]
    f.require(preview.keys() == decisions.keys(), "OPENING_SOURCE_UNRESOLVED")
    groups = {}
    included = set()
    for key, entry in preview.items():
        decision = decisions[key]
        action = decision["action"]
        if action in REASONS:
            if action == "MISSING_MASTER":
                f.require(any(issue.startswith(("OPENING_SKU_", "OPENING_UNIT_")) for issue in entry["issues"]),
                          "OPENING_SOURCE_DISPOSITION")
            if action == "INVALID_SOURCE":
                f.require(bool(entry["issues"]), "OPENING_SOURCE_DISPOSITION")
            if action == "OUT_OF_SCOPE":
                f.require(entry["location"] and entry["location"] not in data["locations"], "OPENING_SOURCE_DISPOSITION")
            original = decision.get("duplicate_of")
            if action == "DUPLICATE":
                f.require(isinstance(original, str) and original in preview and original != key and entry["source_id"]
                          and (entry["source_company"], entry["source_id"])
                          == (preview[original]["source_company"], preview[original]["source_id"])
                          and decisions[original]["action"] == "INCLUDE", "OPENING_DUPLICATE_TARGET")
            continue
        f.require(action == "INCLUDE" and entry["source_company"] == data["source_company"]
                  and entry["source_id"] and entry["sku"], "OPENING_SOURCE_UNRESOLVED")
        f.require(sorted(set(decision.get("acknowledge", ()))) == entry["issues"],
                  "OPENING_SOURCE_ISSUES_UNRESOLVED")
        target_identity = (entry["source_company"], entry["source_id"])
        f.require(target_identity not in included, "OPENING_DUPLICATE_SOURCE")
        included.add(target_identity)
        selected = decision.get("batch")
        f.require(isinstance(selected, dict) and set(selected) <= {"mode", "batchNo"},
                  "OPENING_BATCH_REVIEW_REQUIRED")
        target = bucket(targets, entry["sku"], decision.get("location") or entry["location"],
                        selected.get("mode"), selected.get("batchNo"))
        reference = decision.get("reference")
        f.require(type(reference) is bool, "OPENING_REFERENCE_DISPOSITION")
        if reference:
            f.require(entry["old"] is not None and entry["old_unit"] is not None
                      and entry["old_unit"].strip() == target["unit"]
                      and "SOURCE_QUANTITY_PRECISION" not in entry["issues"], "OPENING_REFERENCE_UNCOMPARABLE")
        group = groups.setdefault(target["key"], dict(bucket=target, sources=[], old_reference=None))
        group["sources"].append(dict(row=key, source=entry, comparable=reference))
    for group in groups.values():
        trusted = [entry["source"]["old"] for entry in group["sources"] if entry["comparable"]]
        group["trusted_subtotal"] = f.total(trusted) if trusted else None
        if len(trusted) == len(group["sources"]):
            group["old_reference"] = group["trusted_subtotal"]
    return groups


def count_time(timestamp):
    try:
        parsed = datetime.fromisoformat(timestamp)
        f.require(parsed.utcoffset() is not None and "T" in timestamp, "OPENING_COUNT_TIME")
    except (TypeError, ValueError):
        raise f.Error("OPENING_COUNT_TIME") from None
    return parsed


def count_input(row, targets):
    sku = targets.sku_code(f.text(row, "sku_code"))
    number = f.text(row, "batch_no")
    f.require(number is not None or row["cells"]["batch_no"]["kind"] == "blank", "OPENING_BATCH_EXACT_REQUIRED")
    dest = bucket(targets, sku, f.text(row, "location_id"), f.text(row, "batch_type"), number)
    f.require(f.text(row, "unit") == dest["unit"], "STOCK_UOM_MISMATCH")
    actual = row["cells"]["actual"]
    result = None
    if actual["kind"] != "blank" and not (actual["kind"] == "text" and actual["value"] == ""):
        number = f.decimal(actual)
        f.require(number is not None, "STOCK_QUANTITY_INVALID")
        result = quantity_text(f.quantity(number), dest["unit"], sku=targets.sku(sku)[0],
                               sign=QuantitySign.NONNEGATIVE, limits=FORMAL_UNIT_LIMITS)
    counter, counted_at = (f.text(row, name) for name in ("counter", "counted_at"))
    if result is not None:
        reason(counter)
        count_time(counted_at)
    note = f.text(row, "note")
    if note:
        reason(note)
    return dict(bucket=dest, actual=result, counter=counter, counted_at=counted_at, note=note)


def comparable_group(group, physical):
    actual = f.total(line["actual"] for line in physical)
    old = group["old_reference"] if group else None
    return dict(actual=actual, reference=old, difference=f.difference(actual, old) if old is not None else None,
                trusted_subtotal=group["trusted_subtotal"] if group else None, comparison=("COMPARABLE" if old is not None else "INCOMPARABLE" if group else "NO_REFERENCE"))


def suspected_duplicates(lines):
    matches = defaultdict(list)
    for line in lines:
        if line["actual"] is not None:
            matches[(line["counter"], count_time(line["counted_at"]), f.Decimal(line["actual"]))].append(line["row_key"])
    return {key for group in matches.values() if len(group) > 1 for key in group}


def reconciliation(data, targets, reference, row_choices, group_choices):
    accepted = defaultdict(list)
    excluded = {}
    uploads = {source: row for rows in data["uploads"].values() for source, row in rows.items()}
    f.require(isinstance(row_choices, dict) and row_choices.keys() <= data["counts"].keys(),
              "OPENING_COUNT_DISPOSITION")
    for key, line in data["counts"].items():
        decision = row_choices.get(key)
        if decision:
            f.require(isinstance(decision, dict) and (
                decision.get("action") == "IDENTITY_CHANGE" and set(decision) == {"action", "reason"}
                or decision.get("action") == "EXCLUDE" and set(decision) == {"action", "reason", "covered_by"}
                and isinstance(decision["covered_by"], str)
            ), "OPENING_COUNT_DISPOSITION")
            reason(decision["reason"])
            if decision["action"] == "EXCLUDE":
                excluded[key] = decision
                continue
        f.require(line["actual"] is not None, "OPENING_COUNT_INCOMPLETE")
        b = line["bucket"]
        original = uploads.get(line.get("upload"))
        f.require(original, "OPENING_EVIDENCE_DAMAGED")
        entered = count_input(original, targets)
        live = entered["bucket"]
        f.require(live["key"] == b["key"] and live["unit"] == b["unit"], "OPENING_TARGET_CHANGED")
        f.require(all(entered[field] == line[field] for field in ("actual", "counter", "counted_at", "note")),
                  "OPENING_EVIDENCE_DAMAGED")
        if line["expected_bucket"] and line["expected_bucket"] != b["key"]:
            f.require(decision and decision["action"] == "IDENTITY_CHANGE", "OPENING_COUNT_IDENTITY_REVIEW")
        accepted[b["key"]].append(dict(line, row_key=key, bucket=live))
    kept = {line["row_key"]: line for lines in accepted.values() for line in lines}
    for key, decision in excluded.items():
        match = kept.get(decision["covered_by"])
        f.require(data["counts"][key]["actual"] is not None and match
                  and match["bucket"]["key"] == data["counts"][key]["bucket"]["key"],
                  "OPENING_COUNT_EXCLUSION_UNCOVERED")
    f.require(reference.keys() <= accepted.keys(), "OPENING_REFERENCE_NOT_COUNTED")
    f.require(isinstance(group_choices, dict) and group_choices.keys() <= accepted.keys(),
              "OPENING_BUCKET_REVIEW")
    output = {}
    for key, lines in accepted.items():
        old = reference.get(key)
        result = comparable_group(old, lines)
        choice = group_choices.get(key, {})
        f.require(isinstance(choice, dict) and set(choice) <= {"source_merge", "count_merge", "difference", "duplicate_evidence"},
                  "OPENING_BUCKET_REVIEW")
        if old and len(old["sources"]) > 1:
            reason(choice.get("source_merge"))
        if len(lines) > 1:
            reason(choice.get("count_merge"))
        duplicates = suspected_duplicates(lines)
        witness = choice.get("duplicate_evidence", {})
        f.require(isinstance(witness, dict) and witness.keys() == duplicates,
                  "OPENING_COUNT_DUPLICATE_EVIDENCE")
        f.require(len({reason(notes) for notes in witness.values()}) == len(witness),
                  "OPENING_COUNT_DUPLICATE_EVIDENCE")
        if result["comparison"] != "COMPARABLE" or f.Decimal(result["difference"]) != 0:
            reason(choice.get("difference"))
        output[key] = dict(bucket=lines[0]["bucket"], physical=lines, sources=old["sources"] if old else [],
                           result=result, decision=choice)
    return output, excluded
