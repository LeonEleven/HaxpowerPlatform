"""Read-only checks against the catalog, location and batch services."""

import frappe

from ..access import policy
from ..adapters.erpnext import item, warehouse as native
from ..catalog import validation
from ..catalog.dto import ACTIVE
from ..catalog.initial_configuration import FORMAL_UNIT_LIMITS
from ..catalog.persistence import SPECIFICATION
from ..catalog.sku_persistence import BRAND, SKU
from ..inventory.batch import service as batch
from ..migration import formats as master, plan
from ..warehouse.persistence import LOCATION, PHYSICAL, WAREHOUSE
from . import formats, store

OP = policy.Operation
PREPARE = OP.OPENING_PREPARE
COUNT = OP.OPENING_COUNT
REVIEW = OP.OPENING_REVIEW
FREEZE = OP.OPENING_FREEZE
OPENING_OPERATIONS = {PREPARE, COUNT, REVIEW, FREEZE}


def authorize(operation, *, locked=False):
    grants = policy.granted_operations(locked=locked)
    if not grants.intersection(OPENING_OPERATIONS) or (operation and operation not in grants):
        policy.deny()
    return grants


def authorize_all(data, *, locked=False):
    scope = policy._scope(company=data["company"], locked=locked)
    if not scope or scope.mode != policy.Mode.ALL:
        policy.deny()


def authorize_scope(data, *, locked=False):
    scope = policy._scope(company=data["company"], locked=locked)
    if not scope:
        policy.deny()
    if scope.mode == policy.Mode.SELECTED:
        selected = set(policy._selected_warehouses(scope.name, locked=locked))
        if not set(data["locations"].values()) <= selected:
            policy.deny()
    # Check current ownership as well as the originally approved warehouse.
    for location, original in data["locations"].items():
        warehouse = frappe.db.get_value(LOCATION, location, "warehouse")
        if warehouse and frappe.db.get_value(WAREHOUSE, warehouse, "company") != data["company"]:
            policy.deny()
        if warehouse and warehouse != original and scope.mode == policy.Mode.SELECTED and warehouse not in selected:
            policy.deny()


def warehouse(identity, company, *, locked=False):
    row = frappe.db.get_value(WAREHOUSE, policy._record_id(identity),
                              ("name", "company", "kind", "native_parent", "status", "code", "display_name"),
                              as_dict=True, for_update=locked)
    formats.require(row and row.name == identity and row.company == company and row.kind == PHYSICAL
                    and row.status == ACTIVE and native.operational_parent(row, locked=locked),
                    "OPENING_WAREHOUSE_UNAVAILABLE")
    return row


class Targets:
    def __init__(self, company, locations, *, locked=False):
        self.company = company
        self.locations = locations
        self.locked = locked
        self._locations = {}
        self._warehouses = {}
        self._skus = {}
        self._codes = {}
        self._batches = {}
        self._source = {}

    def location(self, identity):
        formats.require(identity in self.locations, "OPENING_LOCATION_OUTSIDE_SCOPE")
        row, parent = self.physical_location(identity)
        formats.require(row.warehouse == self.locations[identity], "OPENING_LOCATION_UNAVAILABLE")
        return row, parent

    def physical_location(self, identity):
        if identity not in self._locations:
            row = frappe.db.get_value(LOCATION, policy._record_id(identity),
                                      ("name", "warehouse", "native_warehouse", "status", "code", "display_name"),
                                      as_dict=True, for_update=self.locked)
            formats.require(row and row.name == identity and row.status == ACTIVE,
                            "OPENING_LOCATION_UNAVAILABLE")
            parent = self.warehouse(row.warehouse)
            formats.require(native.mapping_status(row, parent, locked=self.locked) == "Verified",
                            "OPENING_LOCATION_UNAVAILABLE")
            self._locations[identity] = (row, parent)
        return self._locations[identity]

    def warehouse(self, identity):
        if identity not in self._warehouses:
            self._warehouses[identity] = warehouse(identity, self.company, locked=self.locked)
        return self._warehouses[identity]

    def sku(self, identity):
        if identity not in self._skus:
            formats.require(isinstance(identity, str) and validation.IDENTIFIER.fullmatch(identity)
                            and frappe.db.get_value(SKU, identity, for_update=self.locked) == identity,
                            "OPENING_SKU_UNAVAILABLE")
            row = frappe.get_doc(SKU, identity, for_update=self.locked)
            spec = frappe.db.get_value(SPECIFICATION, row.specification,
                                      ("name", "stock_uom", "status"), as_dict=True, for_update=self.locked)
            brand = frappe.db.get_value(BRAND, row.brand, ("status", "display_name"),
                                        as_dict=True, for_update=self.locked)
            formats.require(row.status == ACTIVE and spec and spec.status == ACTIVE and brand
                            and brand.status == ACTIVE and row.stock_uom == spec.stock_uom
                            and item.mapping_status(row, locked=self.locked) == "Verified",
                            "OPENING_SKU_UNAVAILABLE")
            try:
                precision = item.configured_precision(row.stock_uom, locked=self.locked)
            except frappe.ValidationError:
                raise formats.Error("OPENING_UNIT_UNAVAILABLE") from None
            formats.require(row.quantity_precision == precision and row.stock_uom in FORMAL_UNIT_LIMITS,
                            "OPENING_UNIT_UNAVAILABLE")
            self._skus[identity] = (row, brand.display_name)
        return self._skus[identity]

    def source_sku(self, namespace, identity):
        key = (namespace, identity)
        if key not in self._source:
            entry = dict(namespace=namespace, kind="SKUs", source_id=identity)
            try:
                target, evidence = plan._map(master.LEGACY, entry)
            except (plan.Blocked, ValueError, KeyError, TypeError, store.DecodeError):
                raise formats.Error("OPENING_SKU_SOURCE_INTEGRITY") from None
            formats.require(target, "OPENING_SKU_SOURCE_MISSING")
            self._source[key] = (target, evidence["source"].get("legacy_code"))
        return self._source[key]

    def sku_code(self, code):
        formats.require(isinstance(code, str) and validation.KEY.fullmatch(code), "OPENING_SKU_CODE")
        if code not in self._codes:
            match = frappe.db.get_value(SKU, {"code": code}, ("name", "code"), as_dict=True, for_update=self.locked)
            formats.require(match and match.code == code, "OPENING_SKU_UNAVAILABLE")
            self._codes[code] = match.name
        return self._codes[code]

    def batch(self, sku, selection, key):
        code = (sku.name, key)
        if code not in self._batches:
            matches = batch._matching_rows(sku, selection, locked=self.locked)
            formats.require(len(matches) <= 1, "OPENING_BATCH_MAPPING_UNAVAILABLE")
            if matches:
                current = batch._verified_batch(matches[0], sku, locked=self.locked)
                self._batches[code] = [current.id, matches[0].native_batch, matches[0].policy_version]
            else:
                self._batches[code] = None
        return self._batches[code]

    def dependencies(self):
        return {
            "locations": {key: [loc.warehouse, loc.native_warehouse, parent.native_parent]
                          for key, (loc, parent) in self._locations.items()},
            "skus": {key: [row.code, row.specification, row.brand, row.native_item, row.stock_uom,
                           row.quantity_precision, str(FORMAL_UNIT_LIMITS[row.stock_uom])]
                     for key, (row, _) in self._skus.items()},
            "batches": {sku + "/" + key: mapping for (sku, key), mapping in self._batches.items()},
        }
