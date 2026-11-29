"""Review physical outcomes independently of legacy reference dispositions."""

from decimal import Decimal

from ..inventory.operations.dto import StockError
from ..inventory.read.facts import Facts
from . import formats as f, review

FIELDS = {
    "ABSENT": {"location", "observer", "observed_at", "evidence"},
    "COVERED": {"row", "evidence"},
    "UNRESOLVED": {"location", "evidence"},
    "OUTSIDE": {"location", "observer", "observed_at", "evidence"},
    "HANDOFF": {"transfer", "line", "batch_type", "batch_no", "quantity", "custodian", "reference", "evidence"},
}
REVIEW_REQUIRED = "OPENING_PHYSICAL_DISPOSITION_REQUIRED"


def record(data, choices, actor):
    excluded = {key for key, row in data["dispositions"].items()
                if row["action"] not in {"INCLUDE", "DUPLICATE"}}
    f.require(isinstance(choices, dict) and choices.keys() <= excluded, REVIEW_REQUIRED)
    output = {}
    for key, choice in choices.items():
        f.require(isinstance(choice, dict) and isinstance(choice.get("outcome"), str)
                  and choice["outcome"] in FIELDS
                  and set(choice) == FIELDS[choice["outcome"]] | {"outcome"}, REVIEW_REQUIRED)
        output[key] = {**{name: review.reason(value) for name, value in choice.items() if name != "batch_no"}, **actor}
        if choice["outcome"] == "HANDOFF":
            selected, _, _ = review.parse_batch(choice["batch_type"], choice["batch_no"])
            output[key]["batch_no"] = selected.get("batchNo")
        if "observed_at" in choice:
            review.count_time(choice["observed_at"])
    return output


def reconcile(data, targets, bindings, candidates, groups):
    choices = data.get("source_coverage", {})
    stock = data["sources"].get(f.STOCK, {})
    dispositions = data["dispositions"]
    included = {entry["row"]: (key, entry["comparable"])
                for key, group in groups.items() for entry in group["sources"]}
    counted = {row["row_key"]: row for group in groups.values() for row in group["physical"]}
    result = {}
    transfer_lines = None
    handoffs = set()
    f.require(data["coverage"].keys() == data["locations"].keys(), "OPENING_COVERAGE_REQUIRED")
    for key, decision in dispositions.items():
        action = decision["action"]
        if action == "INCLUDE":
            continue
        candidate = candidates[key]
        if action == "DUPLICATE":
            retained = decision["duplicate_of"]
            same_stock = all(stock[key]["cells"][field] == stock[retained]["cells"][field]
                             for field in ("material_id", "warehouse_id", "wh_area_id", "product_no", "unit"))
            f.require(same_stock and candidate["old"] is not None and candidates[retained]["old"] is not None
                      and Decimal(candidate["old"]) == Decimal(candidates[retained]["old"])
                      and retained in included, "OPENING_DUPLICATE_TARGET")
            bucket, comparable = included[retained]
            result[key] = dict(outcome="DUPLICATE_COVERED", retained=retained, bucket=bucket,
                               original_quantity=candidate["old"], retained_old_quantity=candidates[retained]["old"],
                               retained_in_reference=comparable,
                               **{field: decision[field] for field in ("actor", "at", "reason")})
            continue
        choice = choices.get(key)
        f.require(choice and choice["outcome"] != "UNRESOLVED", REVIEW_REQUIRED)
        outcome = choice["outcome"]
        if action == "OUT_OF_SCOPE":
            f.require(outcome == "OUTSIDE" and candidate["location"] == choice["location"]
                      and choice["location"] not in data["locations"], "OPENING_OUTSIDE_UNVERIFIED")
            parent = bindings.get((f.WAREHOUSE, candidate["warehouse_id"]))
            f.require(parent and "SOURCE_LOCATION_CONFLICT" not in candidate["issues"],
                      "OPENING_OUTSIDE_UNVERIFIED")
            location, warehouse = targets.physical_location(choice["location"])
            f.require(warehouse.name == parent["target"], "OPENING_OUTSIDE_UNVERIFIED")
            result[key] = dict(choice, bound_warehouse=warehouse.name, native_location=location.native_warehouse)
        elif action == "TRANSIT":
            f.require(outcome == "HANDOFF" and candidate["location"] in data["locations"]
                      and candidate["sku"] and spot_matches_source(candidate), "OPENING_TRANSIT_UNVERIFIED")
            if transfer_lines is None:
                try:
                    transfer_lines = {(row["document_id"], row["line_id"]): row
                                      for row in Facts(data["company"]).transfers}
                except StockError:
                    raise f.Error("OPENING_TRANSIT_UNVERIFIED") from None
            identity = (choice["transfer"], choice["line"])
            line = transfer_lines.get(identity)
            batch = choice["batch_no"]
            actual_batch = candidate["batch"]
            quantity = f.decimal({"kind": "text", "value": choice["quantity"]})
            source_empty = stock[key]["cells"]["product_no"] in (
                {"kind": "blank", "value": None}, {"kind": "text", "value": ""},
            )
            same_batch = (source_empty if choice["batch_type"] == "NO_BATCH"
                          else actual_batch and actual_batch.get("batchNo") == batch)
            f.require(identity not in handoffs and line and line["source_location_id"] == candidate["location"]
                      and line["sku_id"] == candidate["sku"] and same_batch
                      and line["batch"] == batch and candidate["old_unit"] == line["uom"]
                      and quantity is not None and quantity == Decimal(line["remaining"]) and quantity > 0,
                      "OPENING_TRANSIT_UNVERIFIED")
            handoffs.add(identity)
            result[key] = dict(choice, evidence_line={field: line[field] for field in (
                "operation_id", "sku_id", "source_location_id", "target_location_id", "uom", "remaining", "status",
            )})
        elif outcome == "ABSENT":
            location = choice["location"]
            f.require(location in data["locations"] and
                      (not spot_matches_source(candidate) or candidate["location"] == location),
                      "OPENING_ABSENCE_UNVERIFIED")
            # A known, identical counted bucket with positive stock contradicts absence.
            batch = candidate["batch"]
            for group in groups.values():
                bucket = group["bucket"]
                f.require((bucket["sku"], bucket["location"], bucket["batch"]) !=
                          (candidate["sku"], location, batch) or Decimal(group["result"]["actual"]) == 0,
                          "OPENING_ABSENCE_UNVERIFIED")
            result[key] = dict(choice, observed_quantity="0")
        else:
            match = counted.get(choice.get("row"))
            f.require(outcome == "COVERED" and match and action != "MISSING_MASTER", REVIEW_REQUIRED)
            bucket = match["bucket"]
            f.require(candidate["sku"] and candidate["sku"] == bucket["sku"]
                      and (not spot_matches_source(candidate) or candidate["location"] == bucket["location"])
                      and (not candidate["batch"] or candidate["batch"] == bucket["batch"]),
                      "OPENING_PHYSICAL_COVERAGE_CONFLICT")
            result[key] = dict(choice, bucket=bucket["key"], actual=match["actual"])
    return result


def spot_matches_source(candidate):
    return bool(candidate["location"] and not {
        "SOURCE_LOCATION_CONFLICT", "SOURCE_TARGET_POSITION_CONFLICT", "SOURCE_WAREHOUSE_MISSING",
    }.intersection(candidate["issues"]))
