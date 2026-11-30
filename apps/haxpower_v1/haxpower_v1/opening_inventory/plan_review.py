"""Allowlisted evidence from the sealed plan and its exact frozen revisions."""

from decimal import Decimal

from ..migration.formats import digest
from . import formats as f, service

MAX_OFFSET = 2**31 - 1


def _frozen(plan):
    tasks = {}
    for ref in plan["evidence"]["references"]:
        task = service._version(ref["task"], ref["version"])
        f.require(task["company"] == plan["company"] and task["state"] == "FROZEN"
                  and digest(task) == ref["digest"], "OPENING_PLAN_REVIEW_EVIDENCE")
        tasks[ref["task"]] = task
    return tasks


def _bucket_rows(data, tasks, product_read):
    for key, bucket in sorted(data["buckets"].items()):
        frozen = tasks[bucket["task"]]["review"]
        group = frozen["groups"][key]
        stored = group["bucket"]
        row = dict(bucket=key, task=bucket["task"], sku=bucket["sku"], sku_code=stored["sku_code"],
                   warehouse=bucket["warehouse"], location=bucket["location"], batch=bucket["batch"],
                   unit=bucket["unit"], quantity=bucket["total"], explicit_zero=Decimal(bucket["total"]) == 0,
                   count_line_count=len(bucket["lines"]), reference=group["result"]["reference"],
                   comparison=group["result"]["comparison"], difference=group["result"]["difference"],
                   trusted_subtotal=group["result"].get("trusted_subtotal"),
                   review_flags=sorted(field for field, value in group["decision"].items() if value))
        if product_read:
            fields = frozen.get("template_product", {}).get(bucket["sku"], {})
            row["product"] = {field: fields.get(field) for field in f.PRODUCT_FIELDS}
            row["product"].update(name=stored["product"], brand=stored["brand"])
        yield row


def _count_lines(data):
    for key, bucket in sorted(data["buckets"].items()):
        for line in bucket["lines"]:
            yield dict(bucket=key, task=bucket["task"], count_row=line["row_key"],
                       quantity=line["actual"], counted_at=line["counted_at"],
                       explicit_zero=Decimal(line["actual"]) == 0)


def _source_reference(task_id, key):
    return digest(["opening-plan-review-source", task_id, key])


def _dispositions(tasks):
    for task_id, task in sorted(tasks.items()):
        reviewed = task["review"]
        credited = {entry["row"]: bucket for bucket, group in reviewed["groups"].items()
                    for entry in group["sources"]}
        for key, decision in sorted(task["dispositions"].items()):
            outcome = reviewed["source_coverage"].get(key, {})
            row = dict(task=task_id, source=_source_reference(task_id, key), action=decision["action"],
                       outcome=outcome.get("outcome"), bucket=outcome.get("bucket") or credited.get(key))
            for field in ("location", "transfer", "line", "observed_quantity", "actual"):
                if field in outcome:
                    row[field] = outcome[field]
            if "row" in outcome:
                row["count_row"] = outcome["row"]
            if "retained" in outcome:
                row["retained_source"] = _source_reference(task_id, outcome["retained"])
            if "reference" in decision:
                row["reference_comparable"] = decision["reference"]
            yield row
        for count_row, decision in sorted(reviewed["rows"].items()):
            yield dict(task=task_id, count_row=count_row, action=decision["action"],
                       retained_count_row=decision.get("covered_by"))


def _coverage(data):
    for ref in data["references"]:
        for location in sorted(data["coverage"][ref["task"]]):
            yield dict(location=location, warehouse=data["positions"][location][0],
                       task=ref["task"], frozen_version=ref["version"], frozen_digest=ref["digest"])


def _handoffs(data):
    fields = ("document_id", "line_id", "sku_id", "source_location_id", "target_location_id",
              "batch", "batch_id", "uom", "dispatched", "received", "returned", "remaining", "status")
    for entry in sorted(data["baseline"]["handoffs"].values(),
                        key=lambda row: (row["line"]["document_id"], row["line"]["line_id"])):
        line = entry["line"]
        yield {field: line[field] for field in fields}


def _groups(data):
    for identity, group in sorted(data["groups"].items()):
        for key in group["buckets"]:
            yield dict(group=identity, warehouse=group["warehouse"], bucket=key,
                       quantity=data["buckets"][key]["total"])


CATEGORIES = ("BUCKETS", "COUNT_LINES", "DISPOSITIONS", "COVERAGE", "HANDOFFS", "GROUPS")


def validate_page(category, offset, limit):
    f.require(isinstance(category, str) and category in CATEGORIES, "OPENING_PLAN_REVIEW_CATEGORY")
    f.require(type(offset) is int and 0 <= offset <= MAX_OFFSET and type(limit) is int and 1 <= limit <= 100,
              "OPENING_PAGE")


def page(plan, category, offset, limit, *, product_read):
    data = plan["evidence"]
    if category == "BUCKETS":
        rows = _bucket_rows(data, _frozen(plan), product_read)
    elif category == "DISPOSITIONS":
        rows = _dispositions(_frozen(plan))
    else:
        reader = {"COUNT_LINES": _count_lines, "COVERAGE": _coverage, "HANDOFFS": _handoffs, "GROUPS": _groups}
        rows = reader[category](data)
    entries = []
    total = 0
    for index, row in enumerate(rows):
        total = index + 1
        if offset <= index < offset + limit:
            entries.append(row)
    return dict(entries=entries, total=total, offset=offset, limit=limit)
