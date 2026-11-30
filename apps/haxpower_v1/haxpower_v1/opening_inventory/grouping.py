"""Sealed allocation of positive count lines to native opening vouchers."""

from collections import defaultdict
from decimal import Decimal

from ..migration.formats import digest
from .formats import require

LEGACY = "warehouse-by-bucket-v1"
RULE = "native-item-warehouse-bounded-v2"
MAX_LINES = 100
CAPACITY = "OPENING_EXECUTION_DOCUMENT_CAPACITY"


def _pair(bucket, positions, items):
    return items[bucket["sku"]]["item"], positions[bucket["location"]][2]


def native_groups(buckets, positions, items):
    by_warehouse = defaultdict(lambda: defaultdict(list))
    for key, bucket in sorted(buckets.items()):
        if Decimal(bucket["total"]) > 0:
            pair = _pair(bucket, positions, items)
            by_warehouse[bucket["warehouse"]][pair].append(key)

    result = {}
    for warehouse, units in sorted(by_warehouse.items()):
        document = []
        size = 0
        for pair, keys in sorted(units.items()):
            lines = [[key, row["row_key"]] for key in keys for row in buckets[key]["lines"]
                     if Decimal(row["actual"]) > 0]
            require(0 < len(lines) <= MAX_LINES, CAPACITY)
            if size + len(lines) > MAX_LINES:
                _seal(result, warehouse, document, buckets)
                document, size = [], 0
            document.append(dict(item=pair[0], leaf=pair[1], buckets=keys, lines=lines))
            size += len(lines)
        if document:
            _seal(result, warehouse, document, buckets)
    return result


def _seal(result, warehouse, units, buckets):
    keys = [key for unit in units for key in unit["buckets"]]
    lines = [line for unit in units for line in unit["lines"]]
    voucher = digest([RULE, units, [(key, buckets[key]) for key in keys]])[:32]
    group = digest([RULE, warehouse, voucher])[:32]
    result[group] = dict(warehouse=warehouse, buckets=keys, lines=lines, voucher=voucher, units=units)


def check_legacy(data):
    """Use each original signed group as one voucher and refuse a split pair."""
    owner = {}
    for identity, group in data["groups"].items():
        require(0 < len(group["lines"]) <= MAX_LINES, CAPACITY)
        for key in group["buckets"]:
            pair = _pair(data["buckets"][key], data["positions"], data["configuration"]["items"])
            require(owner.setdefault(pair, identity) == identity, "OPENING_EXECUTION_NATIVE_PAIR_SPLIT")
