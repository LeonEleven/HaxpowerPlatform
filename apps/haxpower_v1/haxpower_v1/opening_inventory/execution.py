"""Backend-only execution of immutable, independently signed opening groups."""

from collections import defaultdict
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from decimal import Decimal
import os
from uuid import uuid4

import frappe

from ..access import demo, policy
from ..adapters.erpnext import receipt, stock_entry as native
from ..catalog.validation import KEY
from ..inventory import versions
from ..inventory.batch import service as batches
from ..inventory.batch.authorization import SYNTHETIC_SITE
from ..inventory.batch.dto import BatchError, BatchKind
from ..inventory.guard import lock_stock_writes
from ..inventory.operations import persistence as stock, service as kernel
from ..inventory.operations.dto import Bucket, Command, Line, QuantitySign, StockError, sum_demands
from ..inventory.operations.transaction import adapter_transaction, connection
from ..inventory.posting import batch_input, selection
from ..inventory.read.facts import Facts
from ..migration.formats import digest
from ..warehouse.persistence import LOCATION
from . import ACTION, company_evidence, formats as f, review, signoff, store
from .targets import FORMAL_UNIT_LIMITS

GROUP = "OPENING_GROUP"
REQUEST = "OPENING_EXECUTION_REQUEST"
UNCERTAIN = "OPENING_COMMIT_UNCERTAIN"
RESOLVED = "OPENING_COMMIT_RESOLVED"
BINDING = "OPENING_ATTEMPT_REQUEST"
ATTEMPT = "OPENING_EXECUTION_ATTEMPT"
OUTCOME = "OPENING_ATTEMPT_OUTCOME"
CONFIRMATION = "OPENING_RECOVERY_CONFIRMATION"
COMPLETE = "AWAITING_RECONCILIATION"
EXECUTING = "EXECUTING"
PAUSED = "PAUSED"
ZERO = "ZERO"
DAMAGE = "OPENING_EXECUTION_EVIDENCE_DAMAGED"
_permit = ContextVar("hp_v1_opening_voucher", default=None)


@dataclass
class Permit:
    database: object
    actor: str
    company: str
    plan: str
    checksum: str
    group: str
    voucher: str
    posting_at: object
    command: Command
    posting: object = None
    entry: object = None


def _isolate(company, *, allow_restore=False, recovering=False):
    if demo.active():
        capability = (demo.Capability.RECONCILE if allow_restore else
                      demo.Capability.RECOVER if recovering else demo.Capability.OPENING)
        demo.authorize(company, capability, locked=True)
        return
    actor = frappe.session.user
    project = os.getenv("HP_V1_PROJECT", "")
    site = frappe.local.site or ""
    restore = allow_restore and site == f"{project}-restore.localhost"
    namespace = site.replace("-restore.localhost", ".localhost") if restore else site
    if (
        getattr(frappe.local, "request", None) is not None
        or not project.startswith("haxpower-v1-ci-") or not SYNTHETIC_SITE.fullmatch(namespace)
        or namespace not in (f"{project}.localhost", f"{project}-upgrade.localhost")
        or frappe.conf.get("db_host") != "mariadb" or not actor.endswith("@example.invalid")
        or not company.startswith("Synthetic V1 Warehouse ")
    ):
        policy.deny()
    database = "hpv1_ci_" + project.removeprefix("haxpower-v1-ci-").replace("-", "_")
    if site.endswith("-upgrade.localhost"):
        database += "_upgrade"
    elif restore:
        database += "_restore"
    if frappe.db.sql("SELECT DATABASE()")[0][0] != database:
        policy.deny()


def require_permit(permit, plan):
    if not (
        _permit.get() is permit and permit.database is frappe.local.db and permit.actor == frappe.session.user
        and permit.company == plan.command.company and permit.command is plan.command
        and permit.posting is plan and permit.entry is None
    ):
        policy.deny()


def allows_voucher(scope, entry):
    permit = scope.opening
    return (
        _permit.get() is permit and permit.database is frappe.local.db and permit.actor == frappe.session.user
        and permit.company == scope.company == entry.company and permit.command.document_id == scope.document_id
        and scope.entry is permit.entry and len(scope.legs) == len(permit.command.lines)
    )


def _group_id(plan, group):
    return digest([GROUP, plan, group])


def _document_id(plan, group):
    return digest([ACTION, plan, group])[:32]


def _group(data, group):
    f.require(isinstance(group, str), "OPENING_EXECUTION_GROUP_UNKNOWN")
    if group == ZERO:
        f.require(not data["groups"], "OPENING_EXECUTION_GROUP_UNKNOWN")
        return {"lines": [], "buckets": []}
    f.require(group in data["groups"], "OPENING_EXECUTION_GROUP_UNKNOWN")
    return data["groups"][group]


def _lines(plan, group):
    data = plan["evidence"]
    assigned = _group(data, group)
    counts = {key: {row["row_key"]: row for row in data["buckets"][key]["lines"]}
              for key in assigned["buckets"]}
    for index, (key, source) in enumerate(assigned["lines"], 1):
        bucket = data["buckets"][key]
        chosen = bucket["batch"]
        row = counts[key][source]
        yield Line(
            digest([plan["id"], group, key, source])[:32], index, bucket["sku"], row["actual"], bucket["unit"],
            BatchKind(chosen["mode"]), target=bucket["location"], batch_no=chosen.get("batchNo"),
        ), key, source


def _bins(company):
    rows = frappe.db.sql(
        """SELECT b.name,b.actual_qty,b.valuation_rate,b.stock_value,b.item_code,b.warehouse
           FROM tabBin b JOIN tabWarehouse w ON w.name=b.warehouse
           WHERE w.company=%s ORDER BY b.name FOR UPDATE""", (company,),
    )
    return {tuple(row[-2:]): [str(value) for value in row] for row in rows}


def _financial():
    return tuple(tuple(frappe.db.get_values(table, {}, "name", pluck=True, order_by="name", for_update=True))
                 for table in ("GL Entry", "Payment Ledger Entry", "Repost Item Valuation"))


def _facts_digest(parent, operation, document, request):
    """Bind persisted native and domain rows, including posting time and versioned quantities."""
    filters = (
        (native.ENTRY, {"name": parent}), (native.DETAIL, {"parent": parent}),
        (native.SLE, {"voucher_type": native.ENTRY, "voucher_no": parent}),
        (native.BUNDLE, {"voucher_type": native.ENTRY, "voucher_no": parent}),
        (native.BUNDLE_ROW, {"parent": ("in", frappe.db.get_values(
            native.BUNDLE, {"voucher_type": native.ENTRY, "voucher_no": parent}, "name", pluck=True,
        ) or [""])}),
        (stock.DOCUMENT, {"name": document}), (stock.LINE, {"document_id": document}),
        (stock.LOG, {"name": operation}), (stock.LINK, {"operation_id": operation}),
        (stock.REQUEST, {"name": request}),
    )
    return digest([
        [table, [sorted((key, str(value)) for key, value in row.items()) for row in frappe.get_all(
            table, filters=where, fields=["*"], order_by="name",
        )]] for table, where in filters
    ])


class Progress:
    def __init__(self, receipts):
        self.receipts = receipts
        self.parents = set()
        self.operations = set()
        self.physical = defaultdict(Decimal)
        self.created = {}
        self.bin_changes = {}
        self.baseline_timing = None
        for entry in receipts.values():
            self.created.update({(row["sku"], row["key"]): row for row in entry["created"]})
            for pair, before, after in entry["bins"]:
                pair = tuple(pair)
                f.require(pair not in self.bin_changes, DAMAGE)
                self.bin_changes[pair] = before, after
            if entry["parent"]:
                f.require(entry["parent"] not in self.parents and entry["operation"] not in self.operations, DAMAGE)
                self.parents.add(entry["parent"])
                self.operations.add(entry["operation"])
            for row in entry["lines"]:
                bucket = Bucket(entry["company"], row["sku_id"], row["target"], row["batch_kind"],
                                row["batch_id"] if row["batch_kind"] == BatchKind.BATCH else None)
                self.physical[bucket] += Decimal(row["quantity"])

    def verify_baseline_timing(self, baseline):
        timing = {field: baseline[field] for field in ("native_latest", "native_timing")}
        for entry in self.receipts.values():
            # Early receipts did not store the duplicate timing projection.
            # Their original plan and live baseline are independently checked.
            if "baseline_timing" not in entry and not entry.get("attempt"):
                continue
            f.require(entry.get("baseline_timing") == timing, DAMAGE)
        self.baseline_timing = timing

    def original_bins(self, rows):
        current = {tuple(row[-2:]): [str(value) for value in row] for row in rows}
        for pair, (before, after) in self.bin_changes.items():
            f.require(current.get(pair) == after, DAMAGE)
            if before is None:
                current.pop(pair)
            else:
                current[pair] = before
        return sorted(current.values(), key=lambda row: row[0])

    def original_dependencies(self, current, original):
        for (sku, key), row in self.created.items():
            identity = sku + "/" + key
            if identity in current["batches"]:
                f.require(original["batches"].get(identity) is None
                          and current["batches"][identity] == row["mapping"][:3], DAMAGE)
                current["batches"][identity] = None
        return current

    def original_configuration(self, current, original):
        for (sku, _), row in self.created.items():
            item = current["items"][sku]
            f.require(item["item"] == row["item"] and item["batch_enabled"] == 1
                      and row["mapping"] in item["batches"], DAMAGE)
            item["batches"].remove(row["mapping"])
            if row["enabled_item"]:
                f.require(original["items"][sku]["batch_enabled"] == 0, DAMAGE)
        for row in self.created.values():
            if row["enabled_item"]:
                current["items"][row["sku"]]["batch_enabled"] = 0
        return current


def verified_progress(control, plan):
    company = plan["company"]
    data = plan["evidence"]
    plan_digest = digest(plan)
    receipts = {}
    for identity in frappe.db.get_values(
        signoff.DECISION, {"subject": signoff._subject(company), "kind": GROUP, "reference": plan["id"]},
        "name", pluck=True, order_by="name", for_update=True,
    ):
        entry, _ = signoff._sealed(signoff.DECISION, identity, company, GROUP)
        group = entry["group"]
        expected = list(_lines(plan, group))
        f.require(identity == _group_id(plan["id"], group) and group not in receipts
                  and (entry["plan"], entry["digest"], entry["t0"]) == (plan["id"], plan_digest, data["t0"]), DAMAGE)
        f.require(len(expected) == len(entry["lines"]), DAMAGE)
        for (line, key, source), actual in zip(expected, entry["lines"], strict=True):
            f.require(actual == dict(asdict(line), batch_id=actual["batch_id"], bucket=key, count_row=source), DAMAGE)
        if expected:
            f.require(entry["parent"] and entry["operation"] and entry["stock_request"]
                      and entry["document"] == _document_id(plan["id"], group), DAMAGE)
            f.require(entry["facts"] == _facts_digest(
                entry["parent"], entry["operation"], entry["document"], entry["stock_request"],
            ), DAMAGE)
        else:
            f.require(group == ZERO and not any(entry[key] for key in (
                "parent", "operation", "document", "stock_request", "facts", "created", "bins",
            )), DAMAGE)
        receipts[group] = entry
    ordered = sorted(receipts.values(), key=lambda entry: entry["sequence"])
    f.require(
        bool(ordered) == bool(control.first_group)
        and (not ordered or ordered[0]["id"] == control.first_group)
        and [entry["sequence"] for entry in ordered] == list(range(1, len(ordered) + 1)),
        DAMAGE,
    )
    signature_windows = defaultdict(list)
    for entry in ordered:
        signature_windows[entry["signature"]].append(review.count_time(entry["at"]))
    for signature, times in signature_windows.items():
        signoff.verify_historical_signature(company, plan, plan_digest, signature, min(times), max(times))
    keys = set()
    for entry in ordered:
        for row in entry["created"]:
            key = row["sku"], row["key"]
            f.require(key not in keys and row["before"] is None and any(
                line["sku_id"] == row["sku"] and line["batch_id"] == row["mapping"][0]
                and data["buckets"][line["bucket"]]["batch_key"] == row["key"]
                for line in entry["lines"]
            ), DAMAGE)
            keys.add(key)
    return Progress(receipts)


def _stage_quantity(db, plan, group, request_id, actor):
    company, data = plan["company"], plan["evidence"]
    document = _document_id(plan["id"], group)
    lines = list(_lines(plan, group))
    command = Command(company, document, 1, request_id, tuple(line for line, _, _ in lines),
                      "Specially signed opening inventory", snapshot_id=plan["id"])
    action = kernel.Action(
        ACTION, policy.Operation.OPENING_EXECUTE, QuantitySign.POSITIVE, FORMAL_UNIT_LIMITS,
        {(native.ENTRY, native.DETAIL): "items"}, _isolate,
        lambda posting: receipt.post_opening(posting, posting.context),
        lambda posting, link: link.role == ACTION and link.parent_id == posting.context.entry.name,
        resolve_batches=batches._resolve_locked, native_orm=True,
    )
    kernel._shape(command, action)
    skus = kernel._resources(command, action)
    locations = {
        key: frappe.db.get_value(LOCATION, key, "native_warehouse", as_dict=True, for_update=True)
        for key in sorted({line.target for line in command.lines})
    }
    before_versions = versions.verify()
    stock.insert(stock.DOCUMENT, name=document, company=company, document_type=ACTION,
                 document_number=f"Opening-{document}", status="Draft", revision=1, reason=command.reason)
    request, key_digest = kernel._request_identity(command, actor, action)
    kernel._reserve_request(command, action, actor, request, key_digest, kernel.payload_digest(command, actor, ACTION))
    before_bins = _bins(company)
    financial = _financial()
    scoped = {(line.sku_id, line.batch_kind, line.batch_no) for line in command.lines}
    resolved, created = {}, []

    def _resolve(line, key):
        selection_key = data["buckets"][key]["batch_key"]
        sku = skus[line.sku_id]

        def authorize(candidate):
            if (frappe.local.db is not db or candidate is not sku
                    or (line.sku_id, line.batch_kind, line.batch_no) not in scoped):
                policy.deny()

        had_batches = frappe.db.get_value("Item", sku.native_item, "has_batch_no", for_update=True)
        try:
            result = batches._resolve_locked(sku, selection(batch_input(line)), authorize)
        except BatchError as error:
            raise StockError(error.code) from None
        if result.created:
            mapping = batches._load_batch(sku, result.batch.id, locked=True)
            f.require(mapping.normalized_key == selection_key, DAMAGE)
            created.append(dict(
                sku=sku.name, item=sku.native_item, key=selection_key, before=None,
                kind=line.batch_kind, enabled_item=not had_batches,
                mapping=[mapping.name, mapping.native_batch, mapping.policy_version, mapping.normalized_key],
            ))
        return result.batch.id

    with adapter_transaction(db, native_orm=True):
        bound = []
        for line, key, _ in lines:
            identity = (line.sku_id, line.batch_kind, line.batch_no)
            if identity not in resolved:
                resolved[identity] = _resolve(line, key)
            bound.append(replace(line, batch_id=resolved[identity]))
        bound_command = replace(command, lines=tuple(bound))
        permit = Permit(db, actor, company, plan["id"], digest(plan), group, _group(data, group).get("voucher", group),
                        review.count_time(data["t0"]).replace(tzinfo=None), bound_command)
        posting = kernel.Plan(bound_command, {}, sum_demands(company, bound, location_field="target"),
                              locations, skus, permit)
        permit.posting = posting
        token = _permit.set(permit)
        try:
            links = action.apply(posting)
            kernel._check_links(posting, action, links)
        finally:
            _permit.reset(token)
        f.require(_financial() == financial, "OPENING_NATIVE_FINANCIAL_NOT_ALLOWED")
    for line in bound:
        persisted = replace(line, batch_id=None) if line.batch_kind == BatchKind.NO_BATCH else line
        kernel._insert_line(document, persisted, action)
    header, _ = kernel._lock_document(company, document, ACTION)
    result = kernel._record(header, action, (posting, links, before_versions, None), request, actor, actor)
    movements = {(row.line, row.bucket): row for row in Facts(company).movements if row.operation == result.operation_id}
    f.require(len(movements) == len(bound), DAMAGE)
    for line in bound:
        key = Bucket(company, line.sku_id, line.target, line.batch_kind,
                     line.batch_id if line.batch_kind == BatchKind.BATCH else None)
        recorded = movements.get((line.line_id, key))
        f.require(recorded and recorded.date == permit.posting_at and recorded.quantity == Decimal(line.quantity), DAMAGE)
    after_bins = _bins(company)
    pairs = sorted({(skus[line.sku_id].native_item, locations[line.target].native_warehouse) for line in bound})
    f.require(all(Decimal(after_bins[pair][2]) == Decimal(after_bins[pair][3]) == 0 for pair in pairs),
              "OPENING_NATIVE_VALUATION_OR_TIME")
    parent, = {link.parent_id for link in links}
    return dict(
        parent=parent, document=document, operation=result.operation_id, stock_request=request, created=created,
        facts=_facts_digest(parent, result.operation_id, document, request),
        bins=[[list(pair), before_bins.get(pair), after_bins[pair]] for pair in pairs],
        lines=[dict(asdict(line), bucket=key, count_row=source)
               for line, (_, key, source) in zip(bound, lines, strict=True)],
    )


def _request_id(company, actor, request):
    return digest([REQUEST, company, actor, request])


def _receipt(entry):
    return {key: entry[key] for key in ("id", "plan", "group", "digest", "t0", "at", "status", "sequence", "document")}


def _event(company, identity, kind):
    if frappe.db.exists(signoff.DECISION, identity):
        return signoff._sealed(signoff.DECISION, identity, company, kind)[0]
    return None


def _seal(event, reference):
    store.seal(signoff.DECISION, event["id"], event, kind=event["kind"],
               subject=signoff._subject(event["company"]), reference=reference)


def _binding_id(request):
    return digest([BINDING, request])


def _request_state(plan, group, actor, key):
    company = plan["company"]
    request = _request_id(company, actor, key)
    expected = dict(company=company, plan=plan["id"], digest=digest(plan), group=group, actor=actor)
    binding = _event(company, _binding_id(request), BINDING)
    replay = _event(company, request, REQUEST)
    for event in (binding, replay):
        if event:
            f.require(all(event[field] == value for field, value in expected.items()),
                      "OPENING_EXECUTION_REQUEST_CONFLICT")
    if binding:
        f.require(binding["request"] == request and binding["t0"] == plan["evidence"]["t0"]
                  and binding["payload"] == digest(expected | {"t0": binding["t0"]}), DAMAGE)
    return expected, request, binding, replay


def _outcome(company, attempt):
    outcome = _event(company, digest([OUTCOME, attempt["id"]]), OUTCOME)
    if outcome:
        f.require(all(outcome[field] == attempt[field] for field in (
            "company", "plan", "digest", "group", "request", "actor", "t0", "payload",
        )) and outcome["attempt"] == attempt["id"] and outcome["status"] in {"COMMITTED", "ROLLED_BACK"}, DAMAGE)
    return outcome


def _attempts(plan, group):
    company, identity = plan["company"], plan["id"]
    checksum = digest(plan)
    for name in frappe.db.get_values(
        signoff.DECISION, {"subject": signoff._subject(company), "kind": ATTEMPT,
                          "reference": _group_id(identity, group)},
        "name", pluck=True, order_by="creation asc, name asc", for_update=True,
    ):
        attempt, _ = signoff._sealed(signoff.DECISION, name, company, ATTEMPT)
        expected = dict(company=company, plan=identity, digest=checksum, group=group,
                        actor=attempt["actor"], t0=plan["evidence"]["t0"])
        binding = _event(company, _binding_id(attempt["request"]), BINDING)
        f.require(all(attempt[field] == value for field, value in expected.items())
                  and attempt["payload"] == digest(expected) and attempt["status"] == "PENDING"
                  and binding and binding["request"] == attempt["request"]
                  and all(binding[field] == attempt[field] for field in (*expected, "payload")), DAMAGE)
        yield attempt, _outcome(company, attempt)


def _legacy_uncertain(company, identity, group):
    for name in frappe.db.get_values(
        signoff.DECISION, {"subject": signoff._subject(company), "kind": UNCERTAIN, "reference": identity},
        "name", pluck=True, order_by="name", for_update=True,
    ):
        entry, _ = signoff._sealed(signoff.DECISION, name, company, UNCERTAIN)
        if entry["group"] == group and not frappe.db.exists(signoff.DECISION, digest([RESOLVED, name])):
            yield entry


def require_resolved(plan):
    """Keep an active plan reachable for recovery until its attempts are settled."""
    for group in plan["evidence"]["groups"] or (ZERO,):
        f.require(not any(outcome is None for _, outcome in _attempts(plan, group))
                  and not any(_legacy_uncertain(plan["company"], plan["id"], group)),
                  "OPENING_COMMIT_RECOVERY_REQUIRED")


def _resolve(attempt, status, *, receipt=None, code=None):
    event = {field: attempt[field] for field in (
        "company", "plan", "digest", "group", "request", "actor", "t0", "payload",
    )}
    event.update(id=digest([OUTCOME, attempt["id"]]), kind=OUTCOME, attempt=attempt["id"],
                 status=status, receipt=receipt, code=code, confirmed_by=frappe.session.user,
                 at=signoff._stamp(signoff._now()))
    _seal(event, attempt["id"])
    return event


def _check_group_evidence(plan, group, entry, attempts, replay):
    committed = [(attempt, outcome) for attempt, outcome in attempts if outcome and outcome["status"] == "COMMITTED"]
    f.require(all(outcome is None or outcome["status"] == "COMMITTED" or outcome["receipt"] is None
                  for _, outcome in attempts), DAMAGE)
    if entry and entry.get("attempt"):
        f.require(len(committed) == 1, DAMAGE)
        attempt, outcome = committed[0]
        request = _event(plan["company"], attempt["request"], REQUEST)
        f.require((attempt["id"], attempt["actor"], outcome["receipt"]) == (
            entry["attempt"], entry["actor"], entry["id"],
        ) and request and all(request[field] == attempt[field] for field in (
            "company", "plan", "digest", "group", "actor",
        )) and request["receipt"] == entry["id"] and request["attempt"] == attempt["id"], DAMAGE)
        f.require(all(outcome is not None for _, outcome in attempts), DAMAGE)
    else:
        f.require(not committed, DAMAGE)
    if replay:
        f.require(entry and replay["receipt"] == _group_id(plan["id"], group), DAMAGE)


def _check_history(plan, progress):
    data = plan["evidence"]
    original = data["baseline"]
    handoffs = {(row["line"]["document_id"], row["line"]["line_id"]): row["handoff"]
                for row in original["handoffs"].values()}
    try:
        actual = company_evidence.stock_baseline(plan["company"], data["positions"], handoffs, execution=progress)
        progress.verify_baseline_timing(actual)
        f.require(all(actual[key] == value for key, value in original.items()), DAMAGE)
    except (StockError, f.Error) as error:
        raise f.Error("OPENING_RECOVERY_UNVERIFIABLE") from error


def _alias(expected, request, entry, *, attempt=None):
    event = dict(expected, id=request, kind=REQUEST, receipt=entry["id"])
    if attempt:
        event["attempt"] = attempt
    _seal(event, entry["plan"])


def _register(db, company, identity, checksum, group, key, attempt_id):
    _isolate(company)
    plan, control = signoff.execution_subject(db, company, identity, checksum, group)
    expected, request, binding, replay = _request_state(plan, group, frappe.session.user, key)
    attempts = list(_attempts(plan, group))
    f.require(not any(outcome is None for _, outcome in attempts)
              and not any(_legacy_uncertain(company, identity, group)), "OPENING_COMMIT_RECOVERY_REQUIRED")
    if frappe.db.exists(signoff.DECISION, _group_id(identity, group)) or replay:
        if control.state in signoff.EXECUTION_COMPLETE:
            progress = verified_progress(control, plan)
            _check_history(plan, progress)
        else:
            _, _, progress = signoff.validate_execution_in_transaction(
                db, company, identity, checksum, group, include_progress=True,
            )
        entry = progress.receipts.get(group)
        _check_group_evidence(plan, group, entry, attempts, replay)
        f.require(entry, DAMAGE)
        if not replay:
            _alias(expected, request, entry)
        return _receipt(entry), not replay
    _check_group_evidence(plan, group, None, attempts, replay)
    signoff.execution_qualification(company, control, plan, checksum, group)
    expected["t0"] = plan["evidence"]["t0"]
    fields = dict(expected, request=request, payload=digest(expected), at=signoff._stamp(signoff._now()))
    if not binding:
        _seal(dict(fields, id=_binding_id(request), kind=BINDING), identity)
    _seal(dict(fields, id=attempt_id, kind=ATTEMPT, status="PENDING"), _group_id(identity, group))
    return None, True


def _stage(db, company, identity, checksum, group, key, attempt_id):
    _isolate(company)
    plan, control, progress = signoff.validate_execution_in_transaction(
        db, company, identity, checksum, group, include_progress=True,
    )
    actor = frappe.session.user
    expected, request, binding, replay = _request_state(plan, group, actor, key)
    attempts = list(_attempts(plan, group))
    pending = [attempt for attempt, outcome in attempts if outcome is None]
    f.require(len(pending) == 1 and (pending[0]["id"], pending[0]["request"], pending[0]["actor"])
              == (attempt_id, request, actor), "OPENING_ATTEMPT_INACTIVE")
    f.require(binding and not replay and group not in progress.receipts, DAMAGE)
    _check_group_evidence(plan, group, None, attempts, replay)
    fields = dict(parent=None, document=None, operation=None, stock_request=None, facts=None,
                  created=[], bins=[], lines=[])
    if group != ZERO:
        try:
            fields = _stage_quantity(db, plan, group, key, actor)
        except frappe.PermissionError as error:
            raise f.Error("OPENING_NATIVE_PERMISSION_DENIED") from error
    at = signoff._now()
    signoff._authorize(policy.Operation.OPENING_EXECUTE, company)
    valid, code = signoff._current_signature(company, control, plan, checksum, at)
    f.require(valid, code)
    size = len(progress.receipts) + 1
    state = COMPLETE if size == max(1, len(plan["evidence"]["groups"])) else EXECUTING
    entry = dict(
        expected, id=_group_id(identity, group), kind=GROUP, signature=control.signature,
        t0=plan["evidence"]["t0"], attempt=attempt_id, at=signoff._stamp(at),
        status=state, sequence=size, baseline_timing=progress.baseline_timing, **fields,
    )
    _seal(entry, identity)
    _alias(expected, request, entry, attempt=attempt_id)
    _resolve(pending[0], "COMMITTED", receipt=entry["id"])
    signoff._update(control, first_group=control.first_group or entry["id"], state=state)
    return _receipt(entry)


def _recover(db, company, identity, checksum, group, key, *, attempt_id=None, failure=None):
    _isolate(company, recovering=attempt_id is None)
    plan, control = signoff.execution_subject(db, company, identity, checksum, group)
    _, request, binding, replay = _request_state(plan, group, frappe.session.user, key)
    try:
        progress = verified_progress(control, plan)
        entry = progress.receipts.get(group)
        attempts = list(_attempts(plan, group))
        _check_group_evidence(plan, group, entry, attempts, replay)
        approved, approved_digest = signoff._sealed(signoff.DECISION, plan["evidence"]["t0_approval"],
                                                    company, "T0_APPROVAL")
        f.require(approved_digest == plan["evidence"]["t0_approval_digest"]
                  and approved["t0"] == plan["evidence"]["t0"], DAMAGE)
        _check_history(plan, progress)
    except (StockError, f.Error, frappe.DoesNotExistError, KeyError, TypeError) as error:
        raise f.Error("OPENING_RECOVERY_UNVERIFIABLE") from error
    pending = [(attempt, outcome) for attempt, outcome in attempts if outcome is None]
    f.require(len(pending) <= 1, "OPENING_RECOVERY_UNVERIFIABLE")
    changed = False
    results = []
    for attempt, outcome in attempts:
        if outcome is None and (attempt_id is None or attempt["id"] == attempt_id):
            f.require(not entry, "OPENING_RECOVERY_UNVERIFIABLE")
            outcome = _resolve(attempt, "ROLLED_BACK", code=failure)
            changed = True
        results.append(dict(
            id=attempt["id"], request=attempt["request"], actor=attempt["actor"], at=attempt["at"],
            status=outcome["status"] if outcome else "PENDING",
            confirmed_by=outcome["confirmed_by"] if outcome else None,
        ))
    if attempt_id is not None:
        f.require(any(result["id"] == attempt_id for result in results), "OPENING_RECOVERY_UNVERIFIABLE")
    else:
        # Older observations carry no attempt/request ID. Record only the group outcome.
        for event in _legacy_uncertain(company, identity, group):
            _seal(dict(id=digest([RESOLVED, event["id"]]), company=company, kind=RESOLVED, plan=identity,
                       digest=checksum, group=group, actor=event["actor"], confirmed_by=frappe.session.user,
                       event=event["id"], group_status="COMMITTED" if entry else "NOT_COMMITTED",
                       at=signoff._stamp(signoff._now())), event["id"])
            changed = True
    if changed and not entry and control.state in {signoff.SIGNED, EXECUTING, PAUSED}:
        signoff._update(control, state=PAUSED)

    blocked = None
    try:
        signoff.execution_qualification(company, control, plan, checksum, group)
        if not entry and attempt_id is None:
            signoff._revalidate(company, control, plan, now=signoff._now())
    except (f.Error, frappe.DoesNotExistError) as error:
        blocked = str(error) if isinstance(error, f.Error) else DAMAGE

    if replay:
        request_status = "COMMITTED" if replay.get("attempt") else "REPLAY_BOUND"
    else:
        request_status = "BOUND" if binding else "NOT_FOUND"
    result = dict(group_status="COMMITTED" if entry else "NOT_COMMITTED", receipt=_receipt(entry) if entry else None,
                  request_status=request_status, request=request, attempts=results, recovery_status="VERIFIED",
                  execution_block=blocked, can_execute=not entry and not blocked and all(
                      result["status"] != "PENDING" for result in results
                  ))
    if attempt_id is None or entry:
        projection = dict(
            company=company, plan=identity, digest=checksum, group=group, t0=plan["evidence"]["t0"],
            actor=frappe.session.user, request=request, request_status=request_status,
            group_status=result["group_status"], receipt=entry["id"] if entry else None,
            original_actor=entry["actor"] if entry else None, attempts=results, execution_block=blocked,
        )
        event_id = digest([CONFIRMATION, projection])
        saved = _event(company, event_id, CONFIRMATION)
        if saved:
            f.require(all(saved[field] == value for field, value in projection.items()), DAMAGE)
        else:
            _seal(dict(projection, id=event_id, kind=CONFIRMATION, at=signoff._stamp(signoff._now())), _group_id(identity, group))
            changed = True
        result["confirmation"] = event_id
    return result, changed


def _record_failure(company, identity, checksum, group, *, code):
    """Supplemental audit. The attempt is already durable before any native work."""
    with connection(read_committed=True) as db, store.quiet():
        _isolate(company)
        _, control = signoff.execution_subject(db, company, identity, checksum, group)
        if control.state in {signoff.SIGNED, EXECUTING, PAUSED} and not frappe.db.exists(
            signoff.DECISION, _group_id(identity, group),
        ):
            signoff._update(control, state=PAUSED)
        failure = dict(id=uuid4().hex, company=company, kind="OPENING_EXECUTION_FAILURE", plan=identity,
                       group=group, digest=checksum, actor=frappe.session.user, code=code,
                       at=signoff._stamp(signoff._now()))
        _seal(failure, identity)
        kernel._commit(db)


def _error_code(error):
    if isinstance(error, (frappe.QueryDeadlockError, frappe.QueryTimeoutError)):
        return "OPENING_RETRY_REQUIRED"
    return str(error) if isinstance(error, (f.Error, StockError)) else "OPENING_EXECUTION_FAILED"


def _audit_failure(company, identity, checksum, group, code):
    if code not in {"OPENING_EXECUTION_REQUEST_CONFLICT", "OPENING_COMMIT_RECOVERY_REQUIRED"}:
        try:
            _record_failure(company, identity, checksum, group, code=code)
        except Exception:
            pass


def execute_group(company, identity, checksum, group, request_id):
    """Register a durable fence, then admit one stock transaction under the same lock."""
    company = signoff._company(company)
    f.require(isinstance(group, str) and isinstance(request_id, str) and KEY.fullmatch(request_id),
              "OPENING_EXECUTION_REQUEST_INVALID")
    attempt = uuid4().hex
    registration_commit = False
    try:
        with connection(read_committed=True) as db, store.quiet():
            replay, changed = _register(db, company, identity, checksum, group, request_id, attempt)
            if changed:
                registration_commit = True
                kernel._commit(db)
            if replay is not None:
                return replay
    except frappe.PermissionError:
        if not registration_commit:
            raise
        raise f.Error("OPENING_ATTEMPT_REGISTRATION_UNKNOWN") from None
    except Exception as error:
        if registration_commit:
            raise f.Error("OPENING_ATTEMPT_REGISTRATION_UNKNOWN") from None
        code = _error_code(error)
        _audit_failure(company, identity, checksum, group, code)
        raise f.Error(code) from None

    commit_attempted = False
    try:
        with connection(read_committed=True) as db, store.quiet():
            result = _stage(db, company, identity, checksum, group, request_id, attempt)
            commit_attempted = True
            kernel._commit(db)
        return result
    except Exception as error:
        code = "OPENING_COMMIT_ROLLED_BACK" if commit_attempted else _error_code(error)
        try:
            with connection(read_committed=True) as db, store.quiet():
                result, changed = _recover(db, company, identity, checksum, group, request_id,
                                           attempt_id=attempt, failure=code)
                if changed:
                    kernel._commit(db)
        except Exception:
            _audit_failure(company, identity, checksum, group, "OPENING_COMMIT_UNKNOWN")
            raise f.Error("OPENING_COMMIT_UNKNOWN") from None
        if any(row["id"] == attempt and row["status"] == "COMMITTED" for row in result["attempts"]):
            return result["receipt"]
        _audit_failure(company, identity, checksum, group, code)
        if isinstance(error, frappe.PermissionError):
            raise
        raise f.Error(code) from None


def recover_group(company, identity, checksum, group, request_id):
    """Verify group truth and request/attempt history without admitting quantity writes."""
    f.require(isinstance(request_id, str) and KEY.fullmatch(request_id), "OPENING_EXECUTION_REQUEST_INVALID")
    with connection(read_committed=True) as db, store.quiet():
        result, changed = _recover(db, signoff._company(company), identity, checksum, group, request_id)
        if changed:
            try:
                kernel._commit(db)
            except Exception:
                raise f.Error("OPENING_RECOVERY_CONFIRMATION_UNKNOWN") from None
        return result
