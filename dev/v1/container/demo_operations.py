"""Explicit backend operations for synthetic DEMO users."""

from dataclasses import asdict, replace
import json

from demo_initialize import COMPANY, as_account
from identity import require
from haxpower_v1.access import demo
from haxpower_v1.approval import service as approvals
from haxpower_v1.inventory.corrections import service as corrections
from haxpower_v1.inventory.issue import service as issues
from haxpower_v1.inventory.issue.dto import IssueDraftInput, IssueLineInput, SubmitIssue
from haxpower_v1.inventory.receipt import service as receipts
from haxpower_v1.inventory.receipt.dto import ReceiptDraftInput, ReceiptLineInput, SubmitReceipt
from haxpower_v1.inventory.stock_count import service as counts
from haxpower_v1.inventory.stock_count.dto import Actual, CompleteCount, CreateCount, Scope
from haxpower_v1.inventory.transfer import service as transfers
from haxpower_v1.inventory.transfer.dto import (
    DispatchTransfer, ReceiveTransfer, TransferDraftInput, TransferLineInput, TransferQuantity,
)


C = demo.Capability
CAPABILITIES = {
    "receipt": C.RECEIVE, "issue": C.ISSUE, "transfer": C.TRANSFER, "receive-transfer": C.TRANSFER,
    "count": C.COUNT, "approve": C.APPROVE, "approve-correction": C.CORRECTION,
}


def receipt(key, lines, reason):
    draft = receipts.create_draft(ReceiptDraftInput(COMPANY, tuple(ReceiptLineInput(**row) for row in lines), reason))
    return receipts.submit(SubmitReceipt(draft, key))


def issue(key, lines, reason):
    draft = issues.create_draft(IssueDraftInput(COMPANY, tuple(IssueLineInput(**row) for row in lines), reason))
    return issues.submit(SubmitIssue(draft, key))


def transfer(key, lines, reason):
    draft = transfers.create_draft(TransferDraftInput(COMPANY, tuple(TransferLineInput(**row) for row in lines), reason))
    command = DispatchTransfer(draft, key)
    submitted = transfers.submit(command)
    if submitted.status == "Ready to Dispatch":
        return transfers.dispatch(DispatchTransfer(
            replace(draft, revision=submitted.revision),
            key,
        ))
    return submitted


def receive_transfer(key, transfer_id, revision, lines, reason=""):
    return transfers.receive(ReceiveTransfer(COMPANY, transfer_id, revision, key,
                            tuple(TransferQuantity(**row) for row in lines), reason))


def count(key, location_id, sku_id, batch, actual, reason):
    task = counts.create(CreateCount(COMPANY, location_id, Scope.BUCKET, sku_id, batch))
    line, = task.lines
    task = counts.record(COMPANY, task.task_id, task.revision, (Actual(line.line_id, actual),))
    return counts.complete(CompleteCount(task, key, reason))


def approve(key, document_id, submission_id, revision, reason=""):
    return approvals.approve(approvals.Decision(COMPANY, document_id, submission_id, revision, key, reason))


def approve_correction(key, document_id, submission_id, revision, reason=""):
    return corrections.approve(approvals.Decision(COMPANY, document_id, submission_id, revision, key, reason))


def request_correction(key, original_operation, adjustments, reason):
    draft = corrections.save_draft(COMPANY, original_operation, tuple(corrections.Adjustment(**r) for r in adjustments),
                                   reason)
    return corrections.submit(corrections.Submission(COMPANY, draft.document_id, draft.revision, key))


def approval_setting(key, enabled, reason):
    current = approvals.get_settings()
    return approvals.configure(enabled, current.revision, reason)


FUNCTIONS = {
    "receipt": receipt, "issue": issue, "transfer": transfer, "receive-transfer": receive_transfer, "count": count,
    "approve": approve, "request-correction": request_correction, "approve-correction": approve_correction,
    "approval-setting": approval_setting,
}


def perform(action, label, payload):
    require(label in demo.ACCOUNTS and action in FUNCTIONS, "unknown DEMO operation or account")
    require(label == "maintainer" if action == "approval-setting" else
            label in {"operator", "selected-operator"} if action == "request-correction" else True,
            "unknown DEMO operation for account")
    with as_account(label):
        if action in CAPABILITIES:
            with demo.scope(CAPABILITIES[action]):
                return FUNCTIONS[action](**payload)
        return FUNCTIONS[action](**payload)


def dispatch(payload):
    require(set(payload) == {"operation", "account", "data"} and isinstance(payload["data"], dict),
            "invalid DEMO command")
    result = perform(payload["operation"], payload["account"], payload["data"])
    print(json.dumps(asdict(result), default=str, sort_keys=True), flush=True)
