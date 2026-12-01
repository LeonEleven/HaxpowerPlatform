"""Audit the company-wide set of opening execution and recovery records."""

from collections import defaultdict

import frappe

from ..migration.formats import digest
from . import execution as ex, review, signoff
from .formats import require

KINDS = (ex.GROUP, ex.REQUEST, ex.BINDING, ex.ATTEMPT, ex.OUTCOME, ex.CONFIRMATION, ex.UNCERTAIN, ex.RESOLVED)
DAMAGE = "OPENING_RECONCILIATION_EXECUTION_EVIDENCE"


def _plans(plan):
    company = plan["company"]
    plans = {}
    for identity in frappe.db.get_values(
        signoff.PLAN, {"subject": signoff._subject(company)}, "name", pluck=True, for_update=True,
    ):
        sealed, checksum = signoff._sealed(signoff.PLAN, identity, company)
        groups = {ex._group_id(identity, group): group for group in sealed["evidence"]["groups"] or (ex.ZERO,)}
        plans[identity] = (sealed, checksum, groups)
    return plans


def _events(company, references):
    # Include rows with known references but a damaged Company index.
    rows = frappe.db.sql(
        f"""SELECT name,kind,reference FROM `tab{signoff.DECISION}`
            WHERE kind IN %s AND (subject=%s OR reference IN %s)
            ORDER BY name FOR UPDATE""",
        (KINDS, signoff._subject(company), tuple(sorted(references))),
    )
    events = {kind: {} for kind in KINDS}
    for name, kind, reference in rows:
        event, checksum = signoff._sealed(signoff.DECISION, name, company, kind)
        events[kind][name] = (event, checksum, reference)
    return events


def audit(plan, progress, diagnostics):
    company, identity = plan["company"], plan["id"]
    plans = _plans(plan)
    require(identity in plans, DAMAGE)
    events = _events(company, set(plans) | {group for _, _, groups in plans.values() for group in groups})
    authorized_groups = plans[identity][2]
    receipts = {entry["id"]: entry for entry in progress.receipts.values()} if progress is not None else {}
    diagnostics["planned_groups"] = len(authorized_groups)
    diagnostics["success_records"] = len(events[ex.GROUP])
    diagnostics["group_rows"] = [
        dict(group=group, status="VERIFIED" if receipt in receipts else "UNVERIFIED", receipt=receipt,
             evidence_digest=events[ex.GROUP][receipt][1] if receipt in events[ex.GROUP] else None)
        for receipt, group in sorted(authorized_groups.items())
    ]
    diagnostics["attempt_rows"] = []
    diagnostics["recovery_rows"] = recovery_rows = []
    diagnostics["unresolved"] = 0
    diagnostics["evidence_counts"] = {kind: len(rows) for kind, rows in events.items()}
    terminal_checked = set()
    for kind, records in events.items():
        for event, _, reference in records.values():
            owner = event["plan"]
            require(owner in plans, DAMAGE)
            sealed, checksum, groups = plans[owner]
            group_id = ex._group_id(owner, event["group"])
            require(group_id in groups and event["digest"] == checksum, DAMAGE)
            if "t0" in event:
                require(event["t0"] == sealed["evidence"]["t0"], DAMAGE)
            if owner != identity and owner not in terminal_checked:
                terminal = frappe.db.get_values(
                    signoff.DECISION, {"subject": signoff._subject(company), "reference": owner,
                                       "kind": ("in", sorted(signoff.TERMINAL))},
                    ("name", "kind"), for_update=True,
                )
                require(len(terminal) == 1, DAMAGE)
                retired, _ = signoff._sealed(signoff.DECISION, terminal[0][0], company, terminal[0][1])
                require(retired["plan"] == owner and retired["digest"] == checksum, DAMAGE)
                terminal_checked.add(owner)
            expected_reference = {
                ex.ATTEMPT: group_id, ex.OUTCOME: event.get("attempt"),
                ex.CONFIRMATION: group_id, ex.RESOLVED: event.get("event"),
            }.get(kind, owner)
            require(reference == expected_reference, DAMAGE)

    if progress is not None:
        require(events[ex.GROUP].keys() == receipts.keys(), DAMAGE)
    committed = defaultdict(list)
    attempts = defaultdict(list)
    pending = 0
    for name, (attempt, _, _) in events[ex.ATTEMPT].items():
        request = attempt["request"]
        binding, _, _ = events[ex.BINDING].get(ex._binding_id(request), ({}, None, None))
        fields = ("company", "plan", "digest", "group", "actor", "t0")
        require(binding.get("request") == request and all(binding.get(field) == attempt[field] for field in fields)
                and attempt["payload"] == binding["payload"] == digest({field: attempt[field] for field in fields})
                and attempt["status"] == "PENDING" and review.count_time(binding["at"]) <= review.count_time(attempt["at"]),
                DAMAGE)
        outcome = ex._outcome(company, attempt)
        if outcome:
            require(outcome["id"] in events[ex.OUTCOME]
                    and review.count_time(outcome["at"]) >= review.count_time(attempt["at"]), DAMAGE)
            if outcome["status"] == "COMMITTED":
                group_id = ex._group_id(attempt["plan"], attempt["group"])
                committed[group_id].append(name)
                require(outcome["confirmed_by"] == attempt["actor"], DAMAGE)
        else:
            pending += 1
        diagnostics["attempt_rows"].append(dict(
            id=name, plan=attempt["plan"], request=request, actor=attempt["actor"], group=attempt["group"],
            at=attempt["at"], status=outcome["status"] if outcome else "PENDING",
            outcome=outcome["id"] if outcome else None, confirmed_by=outcome["confirmed_by"] if outcome else None,
        ))
        attempts[attempt["plan"], attempt["group"]].append((attempt, outcome))

    for name, (outcome, _, _) in events[ex.OUTCOME].items():
        require(outcome["attempt"] in events[ex.ATTEMPT] and name == digest([ex.OUTCOME, outcome["attempt"]]), DAMAGE)

    bound_requests = {attempt["request"] for attempt, _, _ in events[ex.ATTEMPT].values()}
    for name, (binding, _, _) in events[ex.BINDING].items():
        require(name == ex._binding_id(binding["request"]) and binding["request"] in bound_requests, DAMAGE)

    for name, (alias, _, _) in events[ex.REQUEST].items():
        group_id = ex._group_id(alias["plan"], alias["group"])
        require(group_id in events[ex.GROUP] and alias["receipt"] == group_id, DAMAGE)
        if alias.get("attempt"):
            require(committed[group_id] == [alias["attempt"]]
                    and events[ex.ATTEMPT][alias["attempt"]][0]["request"] == name, DAMAGE)
        elif name in bound_requests:
            binding = events[ex.BINDING][ex._binding_id(name)][0]
            require(all(alias[field] == binding[field] for field in ("company", "plan", "digest", "group", "actor")),
                    DAMAGE)

    for name, (entry, _, _) in events[ex.GROUP].items():
        require(entry["plan"] == identity and name == ex._group_id(identity, entry["group"]), DAMAGE)
        status = ex.COMPLETE if entry["sequence"] == len(authorized_groups) else ex.EXECUTING
        require(entry["status"] == status, DAMAGE)
        if entry.get("attempt"):
            require(committed[name] == [entry["attempt"]], DAMAGE)
            attempt = events[ex.ATTEMPT][entry["attempt"]][0]
            require(review.count_time(attempt["at"]) <= review.count_time(entry["at"]), DAMAGE)
        else:
            require(any(alias["receipt"] == name and alias["actor"] == entry["actor"]
                        for alias, _, _ in events[ex.REQUEST].values()), DAMAGE)
        # A pending attempt is reported separately so it can be resolved through recovery.
        settled = [(attempt, result) for attempt, result in attempts[identity, entry["group"]] if result]
        ex._check_group_evidence(plan, entry["group"], entry, settled, None)
    require(committed.keys() <= events[ex.GROUP].keys(), DAMAGE)
    for (owner, group), pairs in attempts.items():
        if ex._group_id(owner, group) not in events[ex.GROUP]:
            ex._check_group_evidence(plans[owner][0], group, None, pairs, None)

    for name, (resolution, _, _) in events[ex.RESOLVED].items():
        original, _, _ = events[ex.UNCERTAIN].get(resolution["event"], ({}, None, None))
        status = resolution.get("group_status", resolution.get("status"))
        require(name == digest([ex.RESOLVED, resolution["event"]])
                and all(original.get(field) == resolution[field] for field in ("plan", "group", "digest"))
                and review.count_time(original["at"]) <= review.count_time(resolution["at"])
                and status in {"COMMITTED", "NOT_COMMITTED"}
                and (status != "COMMITTED" or ex._group_id(resolution["plan"], resolution["group"]) in events[ex.GROUP]),
                DAMAGE)

    for name, (event, checksum, _) in events[ex.UNCERTAIN].items():
        require(event["status"] == "UNKNOWN", DAMAGE)
        resolution_id = digest([ex.RESOLVED, name])
        resolution, resolution_digest, _ = events[ex.RESOLVED].get(resolution_id, (None, None, None))
        if resolution is None:
            pending += 1
        recovery_rows.append(dict(
            id=name, kind=ex.UNCERTAIN, evidence_digest=checksum, plan=event["plan"], group=event["group"],
            actor=event["actor"], at=event["at"], status=event["status"], code=event.get("code"),
            resolution=dict(id=resolution_id, evidence_digest=resolution_digest, at=resolution["at"],
                            actor=resolution.get("confirmed_by", resolution["actor"]),
                            status=resolution.get("group_status", resolution.get("status"))) if resolution else None,
        ))

    for name, (confirmation, checksum, _) in events[ex.CONFIRMATION].items():
        projection = {key: value for key, value in confirmation.items() if key not in {"id", "kind", "at"}}
        require(name == digest([ex.CONFIRMATION, projection]), DAMAGE)
        group_id = ex._group_id(confirmation["plan"], confirmation["group"])
        group, _, _ = events[ex.GROUP].get(group_id, ({}, None, None))
        require(confirmation["group_status"] in {"COMMITTED", "NOT_COMMITTED"}
                and (confirmation["group_status"] != "COMMITTED" or (
                    confirmation["receipt"] == group_id and confirmation["original_actor"] == group.get("actor")
                )) and (confirmation["group_status"] != "NOT_COMMITTED" or confirmation["receipt"] is None), DAMAGE)
        seen = set()
        for item in confirmation["attempts"]:
            attempt, _, _ = events[ex.ATTEMPT].get(item["id"], ({}, None, None))
            require(item["id"] not in seen and attempt.get("plan") == confirmation["plan"]
                    and attempt.get("group") == confirmation["group"]
                    and all(item[field] == attempt.get(field) for field in ("request", "actor", "at")), DAMAGE)
            seen.add(item["id"])
            outcome = ex._outcome(company, attempt)
            if item["status"] != "PENDING":
                require(outcome and all(item[field] == outcome[field] for field in ("status", "confirmed_by")), DAMAGE)
            else:
                require(item["confirmed_by"] is None, DAMAGE)
        recovery_rows.append(dict(
            id=name, kind=ex.CONFIRMATION, evidence_digest=checksum, plan=confirmation["plan"],
            group=confirmation["group"], actor=confirmation["actor"], at=confirmation["at"],
            status=confirmation["group_status"], request=confirmation["request"],
            request_status=confirmation["request_status"], receipt=confirmation["receipt"],
            original_actor=confirmation["original_actor"], execution_block=confirmation["execution_block"],
        ))
    recovery_rows.sort(key=lambda row: (row["at"], row["id"]))
    diagnostics["unresolved"] = pending
    for row in diagnostics["group_rows"]:
        entry = receipts.get(row["receipt"])
        if entry is None:
            continue
        signature, _ = signoff._sealed(signoff.DECISION, entry["signature"], company, "SIGN")
        row.update(actor=entry["actor"], signer=signature["actor"], signature=entry["signature"],
                   executed_at=entry["at"], signed_at=signature["at"],
                   sequence=entry["sequence"], document=entry["document"], native=entry["parent"],
                   line_count=len(entry["lines"]), mapping_count=len(entry["created"]))
    require(not pending, "OPENING_COMMIT_RECOVERY_REQUIRED")
    require(progress is not None and receipts.keys() == authorized_groups.keys(), "OPENING_RECONCILIATION_GROUPS_INCOMPLETE")
    return True
