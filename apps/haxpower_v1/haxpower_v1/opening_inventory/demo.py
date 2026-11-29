"""Deterministic synthetic opening files linked to the V1-16B catalog generator."""

import argparse
from copy import deepcopy
from pathlib import Path

from ..migration import demo as master_demo, formats as master
from . import formats as f

LOCATIONS = (("W1", "L1"), ("W1", "L2"), ("W1", "L3"), ("W2", "L4"), ("W2", "L5"),
             ("W3", "L6"), ("W3", "L7"))
BATCHES = ("001", "001a", "001A", "００１", "A 1", "B-2", None, "0")
UNBOUND_TASK = "0" * 32


def sources(*, size=1000, anomalies=False):
    legacy, _ = master_demo._synthetic(second=True)
    units = {row["id"]: row["material_spec_unit"] for row in legacy[master.LEGACY_SPEC]}
    products = legacy[master.LEGACY_SKU]
    result = {
        f.WAREHOUSE: [dict(company_id="DEMO", id=key, warehouse_code=key, status="ACTIVE",
                           warehouse_name=f"合成仓 {key}") for key in ("W1", "W2", "W3")],
        f.AREA_TYPE: [dict(company_id="DEMO", id="LOGICAL", area_type_name="合成逻辑库位", status="ACTIVE")],
        f.AREA: [dict(company_id="DEMO", id=key, warehouse_id=warehouse, area_code=key,
                      area_name=f"合成库位 {key}", area_type_id="LOGICAL", enable_flag="1")
                 for warehouse, key in LOCATIONS],
        f.STOCK: [],
    }
    for i in range(size):
        product = products[i % len(products)]
        warehouse, location = LOCATIONS[(i + i // len(products)) % len(LOCATIONS)]
        result[f.STOCK].append(dict(
            company_id="DEMO", id=f"ST{i + 1:04d}", warehouse_id=warehouse, wh_area_id=location,
            material_id=product["id"], product_no=BATCHES[(i + i // len(products)) % len(BATCHES)],
            quantity=str(0 if i % 23 == 0 else (i * 3) % 380 + 1),
            unit=units[product["material_spec_id"]], comments="合成库存参考",
        ))
    if anomalies:
        sample = result[f.STOCK][0]
        examples = (
            {"product_no": " 001 "}, {"product_no": "' \""}, {"product_no": "N/A"}, {"product_no": "x" * 300},
            {"product_no": "<invalid>"}, {"product_no": "\tABC"}, {"quantity": "-5"},
            {"wh_area_id": ""}, {"wh_area_id": "L7"}, {"unit": sample["unit"] + "\u2028"},
            {"material_id": "MISSING"}, {"company_id": "OTHER"}, {"quantity": "1.2"},
            {"product_no": sample["product_no"], "quantity": "5"},
        )
        result[f.STOCK].extend([dict(sample, id=f"AN{i:03d}") | fields
                                for i, fields in enumerate(examples)])
        result[f.STOCK].append(deepcopy(sample))
        result[f.AREA][0].pop("enable_flag")
    return result


def generate(directory, *, anomalies=False):

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    tables = sources(size=24 if anomalies else 1000, anomalies=anomalies)
    for sheet, entries in tables.items():
        master_demo._write(directory / f"{sheet}.xlsx", {sheet: master_demo._table(f.LEGACY_HEADERS[sheet], entries)})
    for mode in ("OPEN", "BLIND"):
        with (directory / f"count-{mode.lower()}-template.xlsx").open("xb") as stream:
            f.write_count(stream, UNBOUND_TASK, mode, [], revision=UNBOUND_TASK)
        rows = [
            dict(sku_code="P000001-001", location_id="SYNTHETIC", batch_type="NO_BATCH", unit="PC",
                 discovery_key=f"{index:032x}", actual=value, old_reference="9", counter="合成盘点员", counted_at="2026-01-02T03:04:05+08:00")
            for index, value in enumerate(
                (None, "0", "1.1", "100001", "-1", "100000") if anomalies else ("0", "12"), 1
            )
        ]
        with (directory / f"count-{mode.lower()}-example.xlsx").open("xb") as stream:
            f.write_count(stream, UNBOUND_TASK, mode, rows, revision=UNBOUND_TASK)
    return tables


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory")
    parser.add_argument("--anomalies", action="store_true")
    args = parser.parse_args()
    generate(args.directory, anomalies=args.anomalies)
