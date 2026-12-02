"""Container-side probes used only by the disposable acceptance driver."""

import json
import os
import sys
from unittest.mock import patch

sys.path.insert(0, "/opt/hp-v1")

import bench
from demo_initialize import COMPANY, EVIDENCE
from demo_site import JOURNAL, guard, read, rebuild, session
from haxpower_v1.access import demo
from haxpower_v1.access.demo_requests import TABLE
from haxpower_v1.approval.policy import ISSUE
from haxpower_v1.inventory.operations.persistence import DOCUMENT
from haxpower_v1.inventory.operations.transaction import connection
from haxpower_v1.inventory.read.facts import Facts


def sample(_frappe):
    evidence = read(EVIDENCE)
    with connection(snapshot=True):
        owned = next(row for row in Facts(COMPANY).transfers if row["batch"] == "Demo in transit")
    return dict(sku=owned["sku_id"], unit=owned["uom"], first=evidence["locations"]["L2"],
                second=evidence["locations"]["L4"])


def counts(frappe):
    return {table: frappe.db.count(table) for table in (
        DOCUMENT, TABLE, "HP V1 Stock Count", "HP V1 Stock Request", "HP V1 Approval Submission",
        "Stock Ledger Entry", "Stock Entry", "Stock Reconciliation",
    )}


def issue_drafts(frappe):
    return frappe.get_all(DOCUMENT, filters={"company": COMPANY, "document_type": ISSUE, "status": "Draft"},
                          pluck="name", order_by="name")


def role(frappe, operation, disabled):
    require_operation = {"receipt": demo.OP.RECEIVE, "issue": demo.OP.ISSUE,
                         "transfer": demo.OP.TRANSFER, "count": demo.OP.COUNT}
    frappe.db.set_value("Role", require_operation[operation].role, "disabled", int(disabled))
    frappe.db.commit()
    return {"disabled": disabled}


def interrupted_drop(payload):
    """Stop after the native drop; the checked-in DEMO CLI has no fault switch."""
    original = bench.site_command

    def after_drop(*args, **kwargs):
        result = original(*args, **kwargs)
        if args[0] == "drop-site":
            if bench.check_targets():
                raise ValueError("native drop did not remove the site")
            os._exit(78)
        return result

    with patch.object(bench, "site_command", after_drop):
        rebuild(payload)


with guard():
    action = sys.argv[1]
    if action == "interrupt-drop":
        interrupted_drop(json.loads(sys.argv[2]))
    elif action == "transition":
        state = read(JOURNAL)
        print(json.dumps({key: state[key] for key in ("generation", "transition", "rebuild_step")}, sort_keys=True))
    else:
        with session() as frappe:
            if action in {"revoke", "reinstate"}:
                result = role(frappe, json.loads(sys.argv[2]), action == "revoke")
            else:
                result = {"sample": sample, "counts": counts, "issue-drafts": issue_drafts}[action](frappe)
        print(json.dumps(result, sort_keys=True))
