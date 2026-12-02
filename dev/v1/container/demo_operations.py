"""Explicit backend operations for synthetic DEMO users."""

from dataclasses import asdict, replace
import json

from demo_initialize import COMPANY, as_account
from identity import require
from haxpower_v1.access import demo, demo_requests
from haxpower_v1.approval import service as approvals
from haxpower_v1.inventory.corrections import service as corrections
from haxpower_v1.inventory.issue import service as issues
from haxpower_v1.inventory.issue.dto import IssueDraft, IssueDraftInput, IssueLineInput, SubmitIssue
from haxpower_v1.inventory.operations.dto import Command, Line
from haxpower_v1.inventory.operations.quantity import canonical_quantity
from haxpower_v1.inventory.receipt import service as receipts
from haxpower_v1.inventory.receipt.dto import ReceiptDraft, ReceiptDraftInput, ReceiptLineInput, SubmitReceipt
from haxpower_v1.inventory.stock_count import service as counts
from haxpower_v1.inventory.stock_count.dto import Actual, CompleteCount, CountLine, CountTask, CreateCount, Scope
from haxpower_v1.inventory.transfer import service as transfers
from haxpower_v1.inventory.transfer.dto import (
    DispatchTransfer, ReceiveTransfer, TransferDraftInput, TransferLineInput, TransferQuantity,
)


C = demo.Capability
CAPABILITIES = {
    "receipt": C.RECEIVE, "issue": C.ISSUE, "transfer": C.TRANSFER, "receive-transfer": C.TRANSFER,
    "count": C.COUNT, "approve": C.APPROVE, "approve-correction": C.CORRECTION,
}


def checkpoint(request, field, build, restore):
    identity, saved = request
    if field in saved:
        return restore(saved[field])
    with demo_requests.save_with_operation(identity, field):
        return build()


def stock_draft(action, key, payload, create, restore):
    request = demo_requests.open_request(action, key, asdict(payload))
    return checkpoint(request, "draft", lambda: create(payload), lambda saved: restore(Command(
        **dict(saved, lines=tuple(Line(**line) for line in saved["lines"])),
    )))


def normalized_lines(lines, line_type):
    return tuple(replace(line, quantity=canonical_quantity(line.quantity))
                 for line in (line_type(**row) for row in lines))


def receipt(key, lines, reason):
    payload = ReceiptDraftInput(COMPANY, normalized_lines(lines, ReceiptLineInput), reason)
    draft = stock_draft("receipt", key, payload, receipts.create_draft,
                        lambda row: ReceiptDraft(row.company, row.document_id, row.expected_revision,
                                                 receipts._public_lines(row.lines), row.reason))
    return receipts.submit(SubmitReceipt(draft, key))


def issue(key, lines, reason):
    payload = IssueDraftInput(COMPANY, normalized_lines(lines, IssueLineInput), reason)
    draft = stock_draft("issue", key, payload, issues.create_draft,
                        lambda row: IssueDraft(row.company, row.document_id, row.expected_revision,
                                               issues._public_lines(row.lines), row.reason))
    return issues.submit(SubmitIssue(draft, key))


def transfer(key, lines, reason):
    payload = TransferDraftInput(COMPANY, normalized_lines(lines, TransferLineInput), reason)
    draft = stock_draft("transfer", key, payload, transfers.create_draft,
                        lambda row: transfers._draft_view(row, payload.notes))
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
    payload = CreateCount(COMPANY, location_id, Scope.BUCKET, sku_id, batch)
    actual = canonical_quantity(actual)
    request = demo_requests.open_request("count", key, [asdict(payload), actual, reason])

    def view(value):
        return CountTask(**dict(value, lines=tuple(CountLine(**row) for row in value["lines"])))

    task = checkpoint(request, "draft", lambda: counts.create(payload), view)
    line, = task.lines
    task = checkpoint(request, "recorded",
                      lambda: counts.record(COMPANY, task.task_id, task.revision, (Actual(line.line_id, actual),)), view)
    return counts.complete(CompleteCount(task, key, reason))


def approve(key, document_id, submission_id, revision, reason=""):
    return approvals.approve(approvals.Decision(COMPANY, document_id, submission_id, revision, key, reason))


def approve_correction(key, document_id, submission_id, revision, reason=""):
    return corrections.approve(approvals.Decision(COMPANY, document_id, submission_id, revision, key, reason))


def request_correction(key, original_operation, adjustments, reason):
    adjustments = normalized_lines(adjustments, corrections.Adjustment)
    request = demo_requests.open_request("request-correction", key,
                                         [original_operation, [asdict(row) for row in adjustments], reason])
    draft = checkpoint(request, "draft", lambda: corrections.save_draft(COMPANY, original_operation, adjustments, reason),
                       lambda saved: corrections.Result(**saved))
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
