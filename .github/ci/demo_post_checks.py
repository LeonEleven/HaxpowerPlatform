"""Stock workflow assertions injected only by the ephemeral DEMO acceptance job."""

import json
from contextvars import copy_context
import os
import sys
import time
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, "/opt/hp-v1")

from demo_initialize import COMPANY, EVIDENCE, as_account
from demo_operations import perform
from demo_site import facts, guard, phase, read, session
from identity import require
from haxpower_v1.access import demo
from haxpower_v1.inventory.operations.transaction import connection
from haxpower_v1.inventory.operations.dto import StockError
from haxpower_v1.inventory.read.facts import Facts
from haxpower_v1.inventory.receipt import service as receipts
from haxpower_v1.inventory.transfer import service as transfers


def run(frappe, generation):
    evidence = read(EVIDENCE)
    first, second = (evidence["locations"][key] for key in ("L2", "L4"))
    with connection(snapshot=True):
        owned, = Facts(COMPANY).transfers
    sku, unit = owned["sku_id"], owned["uom"]
    batch = {"mode": "BATCH", "batchNo": "Demo ordinary movement"}
    reason = "Ephemeral V1-17D acceptance"

    def command(action, account="operator", **kwargs):
        return perform(action, account, dict(key=uuid4().hex, reason=reason, **kwargs))

    def denied(action):
        try:
            action()
        except frappe.PermissionError:
            return
        raise ValueError("DEMO operation unexpectedly authorized")

    def receive_scope():
        with demo.scope(demo.Capability.RECEIVE):
            pass

    before = facts(frappe, generation)
    with as_account("operator"):
        for key, value in (("HP_V1_PROJECT", "haxpower-v1-dev"), ("HP_V1_PROJECT", "haxpower-v1-ci-1-1"),
                           ("HP_V1_PROJECT", "unknown"), ("HP_V1_SITE", "other.localhost"), ("HP_V1_DB", "other")):
            with patch.dict(os.environ, {key: value}):
                denied(receive_scope)
        with patch.object(frappe.local, "site", "different.localhost"):
            denied(receive_scope)
        with patch.dict(frappe.conf, {"demo_mode": True}):
            try:
                receipts._authorize(COMPANY)
            except StockError as error:
                require(error.code == "RECEIPT_NOT_ENABLED", "wrong backend rejection")
            else:
                raise ValueError("a boolean setting enabled backend stock")
        with demo.scope(demo.Capability.RECEIVE):
            copied = copy_context()
            with patch.dict(frappe.conf, {"db_host": "other"}):
                denied(lambda: demo.authorize(COMPANY, demo.Capability.RECEIVE))
            with patch.object(frappe.local, "db", object()):
                denied(lambda: demo.authorize(COMPANY, demo.Capability.RECEIVE))
        denied(lambda: copied.run(demo.authorize, COMPANY, demo.Capability.RECEIVE))
        frappe.db.set_value("Role", demo.OP.RECEIVE.role, "disabled", 1)
        denied(receive_scope)
        frappe.db.rollback()
        frappe.db.set_value("User", frappe.session.user, "enabled", 0)
        denied(receive_scope)
    denied(receive_scope)  # Administrator was not registered as a demonstration stock actor.
    denied(lambda: command("receipt", "all", lines=[dict(
        sku_id=sku, location_id=first, batch=batch, quantity="8", uom=unit)]))
    denied(lambda: command("transfer", "selected-operator", lines=[dict(
        sku_id=sku, source_location_id=first, target_location_id=second, batch=batch, quantity="1", uom=unit)]))
    denied(lambda: command("receive-transfer", "selected-operator", transfer_id=owned["document_id"], revision=3,
                           lines=[dict(transfer_line_id=owned["line_id"], quantity="1")]))
    with as_account("operator"), demo.scope(demo.Capability.RECEIVE):
        denied(lambda: demo.authorize(COMPANY, demo.Capability.TRANSFER))
        denied(lambda: demo.authorize("Wrong company", demo.Capability.RECEIVE))
        with as_account("selected-operator"):
            denied(lambda: demo.authorize(COMPANY, demo.Capability.RECEIVE))
    require(facts(frappe, generation) == before, "a denied action changed DEMO facts")

    command("approval-setting", "maintainer", enabled=True)
    submitted = command("receipt", lines=[dict(sku_id=sku, location_id=first, batch=batch, quantity="8", uom=unit)])
    require(submitted.status == "Pending Approval" and not submitted.operation_id, "receipt skipped approval")
    approved = command("approve", "approver", document_id=submitted.document_id,
                       submission_id=submitted.submission_id, revision=submitted.revision)
    require(approved.operation_id, "warehouse approval did not post via ERPNext")
    command("approval-setting", "maintainer", enabled=False)
    time.sleep(1.05)
    issued = command("issue", lines=[dict(sku_id=sku, source_location_id=first, batch=batch, quantity="3", uom=unit)])
    require(issued.operation_id, "DEMO issue not effective")
    correction = command("request-correction", original_operation=issued.operation_id,
                         adjustments=[dict(original_line_id=issued.lines[0].line_id, quantity="1")])
    time.sleep(1.05)
    corrected = command("approve-correction", "corrector", document_id=correction.document_id,
                        submission_id=correction.submission_id, revision=correction.revision)
    require(corrected.operation_id, "DEMO correction not effective")
    with as_account("operator"), demo.scope(demo.Capability.TRANSFER):
        original = transfers.get_dispatch(COMPANY, owned["document_id"])
    received = command("receive-transfer", transfer_id=owned["document_id"], revision=original.revision,
                       lines=[dict(transfer_line_id=owned["line_id"], quantity="2")])
    require(received.operation_id and received.status == "Partially Received", "partial receipt not effective")
    moved = command("transfer", lines=[dict(sku_id=sku, source_location_id=first, target_location_id=second,
                                           batch=batch, quantity="1", uom=unit)])
    require(moved.operation_id, "DEMO move not dispatched")
    time.sleep(1.05)
    counted = command("count", location_id=first, sku_id=sku, batch=batch, actual="6")
    require(counted.operation_id, "DEMO count did not create a native quantity adjustment")
    after = facts(frappe, generation)
    require(after["native_movements"] > before["native_movements"] and after["balances"] != before["balances"]
            and after["ledger"] != before["ledger"] and after["documents"] != before["documents"]
            and after["transfers"] != before["transfers"] and after["permissions"] == before["permissions"],
            "DEMO changes lacked expected native, domain or transit facts")
    return after


with guard(), session() as frappe:
    print(json.dumps(run(frappe, phase({"READY"})["generation"]), sort_keys=True), flush=True)
