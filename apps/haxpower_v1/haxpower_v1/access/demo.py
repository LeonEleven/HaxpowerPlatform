"""Process-local authority for the fixed synthetic DEMO site."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from enum import StrEnum
import json
import os
from pathlib import Path
import re
from threading import get_ident

import frappe

from . import policy


PROJECT = "haxpower-v1-demo"
SITE = "haxpower-v1-demo.localhost"
DATABASE = "hpv1_demo"
COMPANY = "Haxpower Synthetic DEMO"
DATASET = "v1-17d"
ROOT = Path("/bench/work/frappe-bench/sites") / SITE
LIFECYCLE = ROOT.parents[2] / ".haxpower-demo.json"
REGISTRY = ROOT / "private/haxpower_v1/demo.json"
BACKEND_MOUNT = Path("/run/secrets/site-admin")
DOMAIN = "@example.invalid"
OP = policy.Operation


class Capability(StrEnum):
    OPENING = "opening"
    RECOVER = "recover"
    RECONCILE = "reconcile"
    HISTORY_RECEIVE = "history-receive"
    HISTORY_TRANSFER = "history-transfer"
    RECEIVE = "receive"
    ISSUE = "issue"
    TRANSFER = "transfer"
    COUNT = "count"
    APPROVE = "approve"
    CORRECTION = "correction"


ACCOUNTS = {
    "maintainer": (OP.SYSTEM_MAINTAIN, OP.OPENING_T0_APPROVE),
    "all": (OP.PRODUCT_READ, OP.INVENTORY_READ, OP.WAREHOUSE_READ, OP.EXPORT),
    "selected": (OP.PRODUCT_READ, OP.INVENTORY_READ, OP.WAREHOUSE_READ),
    "none": (OP.PRODUCT_READ, OP.INVENTORY_READ, OP.WAREHOUSE_READ),
    "catalog": (OP.PRODUCT_READ, OP.PRODUCT_MAINTAIN, OP.PARAMETER_MAINTAIN),
    "operator": (OP.INVENTORY_READ, OP.RECEIVE, OP.ISSUE, OP.TRANSFER, OP.COUNT),
    "selected-operator": (OP.INVENTORY_READ, OP.RECEIVE, OP.ISSUE, OP.TRANSFER, OP.COUNT),
    "approver": (OP.APPROVE,),
    "corrector": (OP.CORRECTION_APPROVE,),
    "migration-operator": (OP.MIGRATION_OPERATE, OP.MIGRATION_EXECUTE, OP.PRODUCT_READ,
                           OP.PRODUCT_MAINTAIN, OP.PARAMETER_MAINTAIN),
    "migration-reviewer": (OP.MIGRATION_REVIEW, OP.PRODUCT_READ),
    "preparer": (OP.OPENING_PREPARE,),
    "counter": (OP.OPENING_COUNT, OP.EXPORT),
    "reviewer": (OP.OPENING_REVIEW, OP.OPENING_FREEZE),
    "signer": (OP.OPENING_SIGNOFF,),
    "executor": (OP.OPENING_EXECUTE,),
    "reconciler": (OP.OPENING_RECONCILE,),
}
OPERATIONS = {
    Capability.OPENING: OP.OPENING_EXECUTE,
    Capability.RECOVER: OP.OPENING_EXECUTE,
    Capability.RECONCILE: OP.OPENING_RECONCILE,
    Capability.HISTORY_RECEIVE: OP.RECEIVE,
    Capability.HISTORY_TRANSFER: OP.TRANSFER,
    Capability.RECEIVE: OP.RECEIVE,
    Capability.ISSUE: OP.ISSUE,
    Capability.TRANSFER: OP.TRANSFER,
    Capability.COUNT: OP.COUNT,
    Capability.APPROVE: OP.APPROVE,
    Capability.CORRECTION: OP.CORRECTION_APPROVE,
}
PHASES = {
    Capability.OPENING: {"INITIALIZING"},
    Capability.RECOVER: {"INITIALIZING", "RESTORING", "BLOCKED"},
    Capability.RECONCILE: {"INITIALIZING", "RESTORING"},
    Capability.HISTORY_RECEIVE: {"INITIALIZING"},
    Capability.HISTORY_TRANSFER: {"INITIALIZING"},
}
STOCK = {Capability.RECEIVE, Capability.ISSUE, Capability.TRANSFER, Capability.COUNT}
HISTORY = {Capability.RECEIVE: Capability.HISTORY_RECEIVE, Capability.TRANSFER: Capability.HISTORY_TRANSFER}


@dataclass(frozen=True)
class Context:
    actor: str
    capability: Capability
    database: object
    thread: int
    generation: str
    lease: "Lease"
    delegated: bool = False
    transactional: bool = False


@dataclass
class Lease:
    active: bool = True


_active = ContextVar("hp_v1_demo_execution", default=None)


def address(label):
    return "demo-" + label + DOMAIN


def _private_json(path):
    try:
        info = path.stat()
        if path.resolve() == path and path.is_file() and info.st_uid == os.getuid() and info.st_mode & 0o077 == 0:
            value = json.loads(path.read_text())
            if isinstance(value, dict):
                return value
    except (OSError, ValueError):
        pass
    policy.deny()


def _environment():
    if (
        os.getenv("HP_V1_PROJECT") != PROJECT or os.getenv("HP_V1_SITE") != SITE
        or os.getenv("HP_V1_DB") != DATABASE or frappe.local.site != SITE
        or getattr(frappe.local, "request", None) is not None or not BACKEND_MOUNT.is_file()
        or Path(frappe.get_site_path()).resolve() != ROOT
        or frappe.conf.get("db_name") != DATABASE or frappe.conf.get("db_user", DATABASE) != DATABASE
        or frappe.conf.get("db_host") != "mariadb" or frappe.conf.get("db_port", 3306) != 3306
        or frappe.conf.get("db_socket") or frappe.db.db_type != "mariadb"
    ):
        policy.deny()
    schema, user = frappe.db.sql("SELECT DATABASE(), CURRENT_USER()")[0]
    if schema != DATABASE or user.split("@", 1)[0] != DATABASE:
        policy.deny()


def ready_generation():
    """Verify the fixed backend identity for DEMO request coordination."""
    _environment()
    state = _private_json(LIFECYCLE)
    registry = _private_json(REGISTRY)
    generation = state.get("generation")
    actor = policy.active_actor()
    users = registry.get("users")
    if (state.get("phase") != "READY" or not isinstance(generation, str)
            or not re.fullmatch(r"[a-f0-9]{32}", generation)
            or registry.get("generation") != generation or registry.get("company") != COMPANY
            or not isinstance(users, dict) or users.get(actor) not in ACCOUNTS
            or actor != address(users[actor]) or not policy._scope(company=COMPANY)):
        policy.deny()
    return generation


def _verify(context, *, locked=False, operation=True):
    if (not context.lease.active or context.thread != get_ident() or context.database is not frappe.local.db
            or context.actor != frappe.session.user):
        policy.deny()
    _environment()
    state = _private_json(LIFECYCLE)
    registry = _private_json(REGISTRY)
    if (
        not isinstance(context.generation, str) or not re.fullmatch(r"[a-f0-9]{32}", context.generation)
        or state.get("generation") != context.generation or registry.get("generation") != context.generation
        or state.get("phase") not in PHASES.get(context.capability, {"READY"})
        or registry.get("company") != COMPANY
    ):
        policy.deny()
    actor = policy.active_actor(locked=locked)
    users = registry.get("users")
    if not isinstance(users, dict):
        policy.deny()
    label = users.get(actor, "")
    expected = OPERATIONS[context.capability]
    if actor != address(label) or label not in ACCOUNTS:
        policy.deny()
    if (operation and expected not in ACCOUNTS[label]) or (
        context.delegated and not set(ACCOUNTS[label]).intersection(OPERATIONS[cap] for cap in STOCK)
    ):
        policy.deny()
    if operation:
        policy.require_operation(expected, locked=locked)
    if not policy._scope(company=COMPANY, locked=locked):
        policy.deny()


def active():
    return _active.get() is not None


def authorize(company, capability, *, locked=False):
    context = _active.get()
    if company != COMPANY or context is None or context.capability != capability:
        policy.deny()
    _verify(context, locked=locked and context.transactional,
            operation=not (context.delegated and capability == Capability.CORRECTION))
    return context.actor


def authorize_stock(company, capability):
    context = _active.get()
    if context is not None and HISTORY.get(capability) == context.capability:
        capability = context.capability
    return authorize(company, capability, locked=True)


@contextmanager
def scope(capability):
    if active() or not isinstance(capability, Capability):
        policy.deny()
    _environment()
    lease = Lease()
    context = Context(frappe.session.user, capability, frappe.local.db, get_ident(),
                      _private_json(LIFECYCLE).get("generation"), lease)
    _verify(context)
    token = _active.set(context)
    try:
        yield
    finally:
        lease.active = False
        _active.reset(token)


@contextmanager
def transaction(previous, database):
    """Bind only the fresh connection created by the formal transaction helper."""
    context = _active.get()
    if context is None:
        yield
        return
    if context.database is not previous or context.thread != get_ident() or context.delegated:
        policy.deny()
    token = _active.set(replace(context, database=database, transactional=True))
    try:
        yield
    finally:
        _active.reset(token)


@contextmanager
def posting_principal(company, actor, capability):
    """Bind the current decision to its locked submission's existing operator."""
    parent = _active.get()
    if (parent is None or parent.capability not in {Capability.APPROVE, Capability.CORRECTION}
            or company != COMPANY or parent.database is not frappe.local.db or parent.delegated
            or parent.thread != get_ident() or actor != frappe.session.user
            or capability not in STOCK | {Capability.CORRECTION}):
        policy.deny()
    context = replace(parent, actor=actor, capability=capability, delegated=True)
    _verify(context, locked=True, operation=capability != Capability.CORRECTION)
    token = _active.set(context)
    try:
        yield
    finally:
        _active.reset(token)


def allows_sku(sku):
    from ..migration import store

    context = _active.get()
    if context is None or context.capability not in STOCK | set(HISTORY.values()) | {
        Capability.OPENING, Capability.CORRECTION,
    }:
        return False
    authorize(COMPANY, context.capability, locked=True)
    return bool(frappe.db.get_value(store.IDENTITY, {
        "source_namespace": store.pack(DATASET + "/DEMO"), "entity_type": "SKUs", "target_id": sku.name,
    }, "name", for_update=True))


def validate_stock_configuration(company):
    """Check current governed configuration within the stock adapter's transaction."""
    from ..inventory.operations.dto import StockError
    from ..opening_inventory import configuration, signoff

    context = _active.get()
    authorize(company, context.capability, locked=True)
    site, site_errors = configuration.site_snapshot()
    local, company_errors = configuration.company_snapshot(company)
    errors = [*site_errors, *company_errors, *configuration.posting_conditions(site, local, signoff._now())]
    if context.capability not in HISTORY.values():
        for subject, observed in ((None, site), (company, local)):
            control = signoff._control(subject)
            if not control or not control.configuration:
                errors.append("DEMO_CONFIG_BASELINE_MISSING")
                continue
            approved, _ = signoff._sealed(signoff.DECISION, control.configuration, subject, "CONFIGURATION")
            if approved["after"] != observed or approved["policy"] != configuration.POLICY:
                errors.append("DEMO_CONFIG_DRIFT")
    if errors:
        raise StockError(errors[0])
