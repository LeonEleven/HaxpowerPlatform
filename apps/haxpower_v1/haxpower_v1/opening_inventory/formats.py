"""Data-only opening workbooks and exact historical evidence."""

from dataclasses import asdict
from decimal import Decimal, InvalidOperation, localcontext
import re

from ..migration import formats as master, xlsx

Error = xlsx.MigrationError
LEGACY = "legacy-opening-1"
COUNT_V1 = "haxpower-opening-count-1"
COUNT = "haxpower-opening-count-2"
PRODUCT_FIELDS = ("legacy_sku_code", "legacy_spec_code", "attributes")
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


def read_count(file, task, mode, *, archived_v1=False):
    instructions = ("version", "mode", "task") if archived_v1 else ("version", "mode", "task", "revision")
    # Read the instruction schema first so an older input gets a version error
    # instead of being mistaken for a current worksheet with missing columns.
    identity, name, payload = file
    sheets = xlsx.read(name, payload)
    require(set(sheets) == {"Instructions", "Count"}, "OPENING_WORKBOOK_SHEETS")
    try:
        meta, = xlsx.rows(identity, "Instructions", sheets["Instructions"], instructions)
    except (Error, ValueError):
        raise Error("OPENING_TEMPLATE_VERSION") from None
    tag = COUNT_V1 if archived_v1 else COUNT
    require(tuple(meta.cells[key].value if meta.cells[key].kind == "text" else None
                  for key in ("version", "mode", "task")) == (tag, mode, task), "OPENING_TEMPLATE_VERSION")
    revision = None if archived_v1 else meta.cells["revision"].value
    require(archived_v1 or (meta.cells["revision"].kind == "text" and revision
                            and re.fullmatch(r"[0-9a-f]{32}", revision)), "OPENING_TEMPLATE_VERSION")
    rows = {row.key: asdict(row) for row in xlsx.rows(identity, "Count", sheets["Count"],
                                                    count_headers(mode, archived_v1=archived_v1))}
    require(len(rows) <= MAX_ROWS and sum(len(cell["value"] or "") for row in rows.values()
                                        for cell in row["cells"].values()) <= MAX_EVIDENCE_CHARS,
            "OPENING_ROW_LIMIT")
    return revision, rows


def count(file, task, mode):
    return read_count(file, task, mode)[1]


def count_headers(mode, *, archived_v1=False):
    require(mode in MODES, "OPENING_COUNT_MODE")
    extra = () if archived_v1 else ("legacy_spec_code", "discovery_key")
    return COUNT_HEADERS + extra + (("old_reference",) if mode == "OPEN" else ())


def count_product_fields(rows):
    return sorted({field for row in rows.values() for field in PRODUCT_FIELDS
                   if row["cells"].get(field, {}).get("value") not in (None, "")})


def write_count(stream, task, mode, entries, *, revision):
    headers = count_headers(mode)
    xlsx.write(stream, {"Instructions": [("version", "mode", "task", "revision"), (COUNT, mode, task, revision)],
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
