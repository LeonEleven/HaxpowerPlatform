"""B12 policy and current database evidence for the locked ERPNext version."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import frappe

from ..adapters.erpnext import item
from ..catalog.dto import ACTIVE
from ..catalog.initial_configuration import FORMAL_UNIT_LIMITS
from ..catalog.sku_persistence import SKU
from ..inventory.batch import persistence as batch_store, service as batch
from ..inventory.batch.authorization import SYNTHETIC_SITE
from ..inventory.batch.dto import BatchError
from . import formats as f
from .targets import Targets

BUSINESS_TZ = timezone(timedelta(hours=8))
POLICY = {
    "version": "B12-1",
    "opening_valuation": "0",
    "valuation_method": "FIFO",
    "negative_stock": False,
    "ordinary_backdating": False,
    "automatic_business_batch": False,
    "serial_tracking": False,
    "units": {unit: {"precision": 0, "line_limit": str(limit)} for unit, limit in FORMAL_UNIT_LIMITS.items()},
}
STOCK_FIELDS = (
    "valuation_method", "allow_negative_stock", "allow_negative_stock_for_batch",
    "enable_serial_and_batch_no_for_item", "auto_create_serial_and_batch_bundle_for_outward",
    "auto_reserve_serial_and_batch", "stock_frozen_upto", "stock_frozen_upto_days",
    "stock_auth_role", "role_allowed_to_create_edit_back_dated_transactions",
)
COMPANY_FIELDS = (
    "name", "abbr", "company_name", "is_group", "docstatus", "default_currency",
    "enable_perpetual_inventory", "enable_provisional_accounting_for_non_stock_items",
    "valuation_method", "accounts_frozen_till_date", "role_allowed_for_frozen_entries",
)


def _single(doctype, fields):
    found = dict(frappe.db.sql(
        "SELECT field,value FROM tabSingles WHERE doctype=%s AND field IN %s ORDER BY field FOR UPDATE",
        (doctype, fields),
    ))
    return {field: found.get(field) or None for field in fields}


def _strings(row):
    return {key: str(value) if isinstance(value, (date, Decimal)) else value for key, value in row.items()}


def _off(value):
    return value in (None, "", 0, "0")


def _valid_zone(value):
    try:
        zone = ZoneInfo(value)
        year = datetime.now(BUSINESS_TZ).year
        return all(
            datetime(y, month, 1, tzinfo=zone).utcoffset() == BUSINESS_TZ.utcoffset(None)
            for y in range(year - 1, year + 3) for month in range(1, 13)
        )
    except (ZoneInfoNotFoundError, TypeError, ValueError):
        return False


def site_snapshot():
    settings = _single("System Settings", ("float_precision", "time_zone"))
    stock = _single("Stock Settings", STOCK_FIELDS)
    defaults = frappe.db.sql(
        """SELECT defvalue FROM tabDefaultValue WHERE parent='__default' AND defkey='float_precision'
           ORDER BY name FOR UPDATE"""
    )
    units = {unit: frappe.db.get_value("UOM", unit, ("name", "enabled", "must_be_whole_number"),
                                      as_dict=True, for_update=True) for unit in sorted(FORMAL_UNIT_LIMITS)}
    configured = frappe.conf.get(item.SETTINGS)
    precision = configured.get("uom_precision") if isinstance(configured, dict) else None
    precision = {unit: precision.get(unit) if isinstance(precision, dict) else None for unit in units}
    errors = []
    if settings["float_precision"] != "3" or [row[0] for row in defaults] != ["3"]:
        errors.append("OPENING_CONFIG_FLOAT_PRECISION")
    if not _valid_zone(settings["time_zone"]):
        errors.append("OPENING_CONFIG_TIME_ZONE")
    if (stock["valuation_method"] or "FIFO") != "FIFO":
        errors.append("OPENING_CONFIG_FIFO")
    if any(not _off(stock[field]) for field in ("allow_negative_stock", "allow_negative_stock_for_batch")):
        errors.append("OPENING_CONFIG_NEGATIVE_STOCK")
    if stock["enable_serial_and_batch_no_for_item"] != "1" or any(
        stock[field] != "0" for field in ("auto_create_serial_and_batch_bundle_for_outward", "auto_reserve_serial_and_batch")
    ):
        errors.append("OPENING_CONFIG_BATCH")
    if not _off(stock["stock_frozen_upto_days"]):
        errors.append("OPENING_CONFIG_ROLLING_FREEZE")
    if any(row is None or row.name != unit or row.enabled != 1 or row.must_be_whole_number != 1
           or type(precision[unit]) is not int or precision[unit] != 0 for unit, row in units.items()):
        errors.append("OPENING_CONFIG_UOM")
    return dict(settings=settings, stock=stock, units=units, precision=precision,
                effective_float_precision=[row[0] for row in defaults]), errors


def company_snapshot(company):
    row = frappe.db.get_value("Company", company, COMPANY_FIELDS, for_update=True, as_dict=True)
    errors = []
    if not row or row.name != company or row.is_group or row.docstatus or not row.abbr or not row.company_name:
        return {}, ["OPENING_CONFIG_COMPANY"]
    if not _off(row.enable_perpetual_inventory):
        errors.append("OPENING_CONFIG_PERPETUAL")
    if not _off(row.enable_provisional_accounting_for_non_stock_items):
        errors.append("OPENING_CONFIG_PROVISIONAL")
    if row.valuation_method != "FIFO":
        errors.append("OPENING_CONFIG_FIFO")
    currency = frappe.db.get_value("Currency", row.default_currency, ("name", "enabled"),
                                   as_dict=True, for_update=True) if row.default_currency else None
    if not currency or currency.name != row.default_currency or not currency.enabled:
        errors.append("OPENING_CONFIG_CURRENCY")
    accounts = frappe.db.get_values("Account", {"company": company, "is_group": 0, "disabled": 0},
                                    ("name", "root_type", "account_currency"), for_update=True, order_by="name")
    if not accounts or not {row[1] for row in accounts} >= {"Asset", "Liability", "Income", "Expense", "Equity"}:
        errors.append("OPENING_CONFIG_ACCOUNTS")
    periods = frappe.db.sql(
        """SELECT p.name,p.start_date,p.end_date,p.exempted_role,c.document_type,c.closed
           FROM `tabAccounting Period` p JOIN `tabClosed Document` c ON c.parent=p.name
           WHERE p.company=%s AND p.disabled=0 AND c.document_type IN ('Stock Entry','Stock Reconciliation')
           ORDER BY p.name,c.document_type,c.name FOR UPDATE""", (company,),
    )
    years = frappe.db.sql(
        """SELECT f.name,f.year_start_date,f.year_end_date,
                  CASE WHEN c.company=%s THEN 1 ELSE 0 END
           FROM `tabFiscal Year` f LEFT JOIN `tabFiscal Year Company` c ON c.parent=f.name
           WHERE f.disabled=0 AND (c.company=%s OR c.name IS NULL)
           ORDER BY 4 DESC, f.year_start_date DESC, f.name FOR UPDATE""", (company, company),
    )
    if not years:
        errors.append("OPENING_CONFIG_FISCAL_YEAR")
    return dict(company=_strings(row), currency=currency, accounts=[list(row) for row in accounts],
                periods=[[str(value) if isinstance(value, date) else value for value in row] for row in periods],
                fiscal_years=[[name, str(start), str(end), scoped] for name, start, end, scoped in years]), errors


def posting_conditions(site, company, t0):
    errors = []
    date_key = t0.date().isoformat()
    fiscal = [row for row in company.get("fiscal_years", ()) if row[1] <= date_key <= row[2]]
    if not fiscal or sum(row[3] == fiscal[0][3] for row in fiscal) != 1:
        errors.append("OPENING_CONFIG_FISCAL_YEAR")
    zone = site["settings"]["time_zone"]
    if _valid_zone(zone) and t0.astimezone(ZoneInfo(zone)).utcoffset() != t0.utcoffset():
        errors.append("OPENING_CONFIG_TIME_ZONE")
    stock = site["stock"]
    freeze_dates = (stock["stock_frozen_upto"], company.get("company", {}).get("accounts_frozen_till_date"))
    if any(day and date_key <= day for day in freeze_dates) or any(
        closed and start <= date_key <= end for _, start, end, _, _, closed in company.get("periods", ())
    ):
        errors.append("OPENING_CONFIG_PERIOD_CLOSED")
    return errors


def managed_items(company, required_skus, *, isolated_restore=False):
    """Check active formal Items (site-wide catalog) and every Item used by the plan."""
    targets = Targets(company, {}, locked=True)
    result = {}
    errors = set()
    candidates = frappe.db.get_values(SKU, {"status": ACTIVE}, ("name", "stock_uom"),
                                      as_dict=True, order_by="name")
    isolated = isolated_restore or (
        SYNTHETIC_SITE.fullmatch(frappe.local.site or "") and frappe.conf.get("db_host") == "mariadb"
    )
    # Older quantity regression fixtures deliberately use reserved non-business units.
    scope = {row.name for row in candidates if not (
        isolated and row.stock_uom.startswith("SYNTHETIC-")
    )}
    for name in sorted(scope | required_skus):
        try:
            sku, _ = targets.sku(name)
            native = item._item_doc(sku.native_item, locked=True)
            if not native or native.allow_negative_stock or native.has_serial_no or native.create_new_batch or any(
                native.get(field) for field in item.BATCH_SETTINGS
            ):
                errors.add("OPENING_CONFIG_ITEM_BATCH_OR_NEGATIVE")
                continue
            if (native.valuation_method or "FIFO") != "FIFO":
                errors.add("OPENING_CONFIG_ITEM_FIFO")
            if Decimal(str(native.valuation_rate or 0)) != 0:
                errors.add("OPENING_CONFIG_ITEM_VALUATION")
            mappings = sorted(batch_store.mappings({"sku": name}, locked=True), key=lambda row: row.name)
            for mapping in mappings:
                batch._verified_batch(mapping, sku, locked=True)
            native_batches = frappe.db.get_values("Batch", {"item": native.name}, "name", pluck=True, for_update=True)
            if set(native_batches) != {mapping.native_batch for mapping in mappings}:
                errors.add("OPENING_CONFIG_ITEM_BATCH_ORPHAN")
            if frappe.db.exists("Serial No", {"item_code": native.name}):
                errors.add("OPENING_CONFIG_ITEM_SERIAL")
            if not mappings and name in required_skus:
                try:
                    item._check_references(native.name)
                except frappe.ValidationError:
                    errors.add("OPENING_CONFIG_ITEM_BATCH_ENABLEMENT")
            result[name] = dict(item=native.name, specification=sku.specification, uom=sku.stock_uom,
                                precision=sku.quantity_precision, valuation=native.valuation_method or None,
                                batch_enabled=native.has_batch_no,
                                batches=[[row.name, row.native_batch, row.policy_version, row.normalized_key]
                                         for row in mappings])
        except (BatchError, f.Error, frappe.ValidationError):
            result[name] = {"error": "OPENING_CONFIG_ITEM_MAPPING"}
            errors.add("OPENING_CONFIG_ITEM_MAPPING")
    return result, sorted(errors)


def opening_voucher_errors():
    from ..adapters.erpnext.stock_entry import RECEIPT

    entry = frappe.db.get_value("Stock Entry Type", RECEIPT, ("purpose", "add_to_transit"), for_update=True)
    return [] if entry == (RECEIPT, 0) else ["OPENING_CONFIG_MATERIAL_RECEIPT_TYPE"]
