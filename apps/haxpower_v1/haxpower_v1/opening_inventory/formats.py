"""Data-only opening workbooks and exact historical evidence."""

from dataclasses import asdict
from decimal import Decimal, InvalidOperation, localcontext
import re

from ..migration import formats as master, xlsx

Error = xlsx.MigrationError
LEGACY = "legacy-opening-1"
COUNT = "haxpower-opening-count-1"
WAREHOUSE = "t_platform_warehouse"
AREA_TYPE = "t_platform_wh_area_type"
AREA = "t_platform_wh_area"
STOCK = "t_platform_wh_product"
LEGACY_HEADERS = {
    WAREHOUSE: ("id company_id warehouse_name warehouse_code warehouse_en_name company_name "
                "simple_company_name company_en_name contact_name contact_en_name contact_phone contact_en_phone "
                "contact_email country_name country_en_name province province_en city city_en address address_en "
                "postcode status version create_date modify_date").split(),
    AREA_TYPE: "id company_id area_type_name comments version status create_date modify_date".split(),
    AREA: ("id company_id warehouse_name area_name area_code area_type_id enable_flag default_flag "
           "version create_date modify_date warehouse_id").split(),
    STOCK: ("id company_id warehouse_id warehouse_name material_id wh_area_id product_no product_name "
            "factory_brand quantity unit comments version create_date modify_date").split(),
}
COUNT_HEADERS = (
    "row_key", "sku_code", "legacy_sku_code", "product", "brand", "attributes", "warehouse", "location_id",
    "location", "batch_type", "batch_no", "unit", "actual", "counter", "counted_at", "note",
)
MODES = {"BLIND", "OPEN"}
MAX_ROWS = 5000
MAX_EVIDENCE_CHARS = 8_000_000
DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", re.ASCII)


def require(condition, code):
    if not condition:
        raise Error(code)


def value(row, name):
    return row["cells"][name]["value"]


def text(row, name):
    cell = row["cells"][name]
    return cell["value"] if cell["kind"] == "text" else None


def source_id(row, name):
    return master._identity(xlsx.Cell(**row["cells"][name]), legacy=True)


def _sheets(files, headers):
    result = {}
    for identity, name, content in files:
        for sheet, data in xlsx.read(name, content).items():
            require(sheet in headers and sheet not in result, "OPENING_WORKBOOK_SHEETS")
            result[sheet] = {row.key: asdict(row) for row in xlsx.rows(identity, sheet, data, headers[sheet])}
    require(set(headers) == set(result), "OPENING_WORKBOOK_SHEETS")
    entries = [row for rows in result.values() for row in rows.values()]
    require(len(entries) <= MAX_ROWS and sum(
        len(cell["value"] or "") for row in entries for cell in row["cells"].values()
    ) <= MAX_EVIDENCE_CHARS, "OPENING_ROW_LIMIT")
    return result


def legacy(files):
    require(1 <= len(files) <= xlsx.MAX_FILES, "WORKBOOK_COUNT")
    return _sheets(files, LEGACY_HEADERS)


def count(file, task, mode):
    headers = count_headers(mode)
    sheets = _sheets([file], {"Instructions": ("version", "mode", "task"), "Count": headers})
    meta = list(sheets["Instructions"].values())
    require(len(meta) == 1 and tuple(text(meta[0], key) for key in ("version", "mode", "task"))
            == (COUNT, mode, task), "OPENING_TEMPLATE_VERSION")
    return sheets["Count"]


def count_headers(mode):
    require(mode in MODES, "OPENING_COUNT_MODE")
    return COUNT_HEADERS + (("old_reference",) if mode == "OPEN" else ())


def write_count(stream, task, mode, entries):
    headers = count_headers(mode)
    xlsx.write(stream, {"Instructions": [("version", "mode", "task"), (COUNT, mode, task)],
                        "Count": [headers, *(tuple(row.get(field) for field in headers) for row in entries)]})


def decimal(cell):
    value = cell["value"]
    if cell["kind"] not in ("number", "text") or not value or len(value) > 64 or not DECIMAL.fullmatch(value):
        return None
    try:
        number = Decimal(value)
    except InvalidOperation:
        return None
    # Bound both fixed-point expansion and the precision needed by exact sums.
    if abs(number.adjusted()) > 30 or abs(number.as_tuple().exponent) > 30:
        return None
    return number


def quantity(value):
    return format(value, "f")


def total(values):
    with localcontext() as context:
        context.prec = 72
        return quantity(sum((Decimal(value) for value in values), Decimal(0)))


def difference(actual, reference):
    with localcontext() as context:
        context.prec = 72
        return quantity(Decimal(actual) - Decimal(reference))
