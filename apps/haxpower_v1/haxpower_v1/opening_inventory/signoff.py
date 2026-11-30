"""Backend-only preparation, immutable company plans and independent signoff."""

from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal

import frappe

from ..access import policy
from ..inventory.guard import lock_stock_writes
from ..inventory.operations.transaction import connection
from ..migration.formats import digest
from . import company_evidence as evidence, configuration, formats as f, grouping, plan_review, review, service, store

CONTROL = "HP V1 Opening Control"
DECISION = "HP V1 Opening Decision"
PLAN = "HP V1 Opening Plan"
OP = policy.Operation
PENDING = "PENDING_SIGNOFF"
SIGNED = "SIGNED"
EXECUTION_COMPLETE = frozenset({"AWAITING_RECONCILIATION", "RECONCILIATION_BLOCKED", "RECONCILED"})
RUN_STATES = {"EXECUTING", "PAUSED", *EXECUTION_COMPLETE}
TERMINAL = {"REJECTED", "REVOKED", "INVALIDATED"}
SITE = "SITE"
DAMAGE = "OPENING_SIGNOFF_EVIDENCE_DAMAGED"
CHECKS = ("frozen", "coverage", "exclusions", "transit", "inventory", "configuration", "preparers", "t0", "signoff")


def _now():
    return datetime.now(configuration.BUSINESS_TZ)


def _stamp(value):
    return value.isoformat(timespec="microseconds")


def _time(value):
    dt = review.count_time(value).astimezone(configuration.BUSINESS_TZ)
    f.require(dt.microsecond == 0, "OPENING_T0_FRACTIONAL_SECONDS")
    return dt


def _company(company):
    f.require(isinstance(company, str) and 0 < len(company) <= 140 and company == company.strip(),
              "OPENING_COMPANY_INVALID")
    return company


def _authorize(operation, company, *, user=None):
    if getattr(frappe.local, "request", None) is not None:
        policy.deny()
    if operation not in policy.granted_operations(locked=True, user=user):
        policy.deny()
    if company is None:
        configured = frappe.conf.get("hp_v1_opening_site_config_approvers")
        if not isinstance(configured, list) or policy.active_actor(locked=True, user=user) not in configured:
            policy.deny()
    else:
        scope = policy._scope(company=company, locked=True, user=user)
        if not scope or scope.mode != policy.Mode.ALL:
            policy.deny()


def _has(operation, company, user):
    try:
        _authorize(operation, company, user=user)
        return True
    except frappe.PermissionError:
        return False


def _subject(company):
    return digest(["opening-control", company])


def _control(company, *, create=False):
    key = _subject(company)
    if not frappe.db.exists(CONTROL, key):
        if not create:
            return None
        store.insert(CONTROL, key, subject=company or SITE, scope_kind="COMPANY" if company else SITE)
    row = store.record(CONTROL, key, lock=True)
    f.require(row.subject == (company or SITE) and row.scope_kind == ("COMPANY" if company else SITE), DAMAGE)
    return row


def _update(control, **fields):
    frappe.db.set_value(CONTROL, control.name, fields)


def _sealed(table, identity, company, kind=None):
    f.require(isinstance(identity, str) and len(identity) in (32, 64), DAMAGE)
    doc = store.record(table, identity, lock=True)
    data = store.open_seal(doc)
    f.require(data["company"] == company and doc.subject == _subject(company)
              and (kind is None or (data["kind"] == doc.kind == kind)), DAMAGE)
    return data, doc.checksum


@contextmanager
def _read(operation, company):
    if company is not None:
        _company(company)
    with connection(read_committed=True), store.quiet():
        lock_stock_writes()
        _authorize(operation, company)
        yield


def _mutate(operation, company, request_id, kind, payload, action):
    if company is not None:
        _company(company)
    request_id = policy._record_id(request_id)
    fingerprint = digest([kind, payload])
    attempted_commit = False

    def replay(identity):
        if frappe.db.exists(DECISION, identity):
            prior, _ = _sealed(DECISION, identity, company)
            f.require(prior["actor"] == policy.active_actor() and prior["request"] == fingerprint
                      and prior["kind"] == kind, "OPENING_SIGNOFF_REQUEST_CONFLICT")
            return prior["receipt"]
        return None

    try:
        with connection(read_committed=True) as db, store.quiet():
            lock_stock_writes(company)
            _authorize(operation, company)
            actor = policy.active_actor()
            identity = digest(["opening-request", company, actor, request_id])
            if (prior := replay(identity)) is not None:
                return prior
            control = _control(company, create=True)
            event = dict(id=identity, company=company, actor=actor, at=_stamp(_now()), kind=kind, request=fingerprint)
            fields, receipt = action(control, event)
            event["receipt"] = receipt
            store.seal(DECISION, identity, event, kind=kind, subject=_subject(company), reference=event.get("plan"))
            if fields:
                _update(control, **fields)
            attempted_commit = True
            db.commit()
            return receipt
    except Exception:
        if attempted_commit:
            # A COMMIT response can be lost after both event and pointer are durable.
            with _read(operation, company):
                if (prior := replay(identity)) is not None:
                    return prior
        raise


def approve_configuration(company, request_id, reason, *, expected_previous=None):
    """Seal actual native settings. company=None uses independent site authority."""
    reason = review.reason(reason)

    def action(control, event):
        f.require((control.configuration or None) == expected_previous, "OPENING_CONFIG_VERSION_CONFLICT")
        snapshot, errors = configuration.company_snapshot(company) if company is not None else configuration.site_snapshot()
        f.require(not errors, errors[0] if errors else DAMAGE)
        prior = _sealed(DECISION, control.configuration, company, "CONFIGURATION")[0] if control.configuration else None
        event.update(before=prior["after"] if prior else None, after=snapshot, previous=control.configuration or None,
                     revision=(prior["revision"] + 1) if prior else 1, policy=configuration.POLICY, reason=reason)
        return {"configuration": event["id"]}, {
            "id": event["id"], "revision": event["revision"], "digest": digest(snapshot),
        }

    return _mutate(OP.SYSTEM_MAINTAIN, company, request_id, "CONFIGURATION", [reason, expected_previous], action)


def _configuration(company, t0=None, skus=None, *, isolated_restore=False):
    site, site_errors = configuration.site_snapshot()
    local, local_errors = configuration.company_snapshot(company)
    errors = [*site_errors, *local_errors]
    governed = {}
    for subject, actual in ((None, site), (company, local)):
        key = "site" if subject is None else "company"
        control = _control(subject)
        if not control or not control.configuration:
            errors.append("OPENING_CONFIG_BASELINE_MISSING")
            continue
        approved, checksum = _sealed(DECISION, control.configuration, subject, "CONFIGURATION")
        if approved["after"] != actual or approved["policy"] != configuration.POLICY:
            errors.append("OPENING_CONFIG_DRIFT")
        governed[key] = dict(id=approved["id"], digest=checksum, revision=approved["revision"])
    if t0:
        errors.extend(configuration.posting_conditions(site, local, t0))
    items, item_errors = configuration.managed_items(company, skus or set(), isolated_restore=isolated_restore)
    errors.extend(item_errors)
    return dict(baselines=governed, site=site, company=local, items=items, policy=configuration.POLICY,
                production_acceptance="PENDING"), sorted(set(errors))


def diagnose_configuration(company, *, t0=None):
    with _read(OP.SYSTEM_MAINTAIN, _company(company)):
        observed, errors = _configuration(company, _time(t0) if t0 else None)
        voucher_errors = configuration.opening_voucher_errors()
        observed["material_receipt_type"] = "BLOCKED" if voucher_errors else "VERIFIED"
        errors.extend(voucher_errors)
        return {"status": "BLOCKED" if errors else "VERIFIED", "codes": errors, "observed": observed}


def _references(references):
    f.require(isinstance(references, (list, tuple)) and references,
              "OPENING_PLAN_FREEZE_REQUIRED")
    result = {}
    for entry in references:
        f.require(isinstance(entry, dict) and set(entry) == {"task", "version", "digest"},
                  "OPENING_PLAN_FREEZE_REQUIRED")
        task = policy._record_id(entry["task"])
        policy._record_id(entry["version"])
        checksum = entry["digest"]
        f.require(task not in result and isinstance(checksum, str) and len(checksum) == 64
                  and all(char in "0123456789abcdef" for char in checksum), "OPENING_PLAN_FREEZE_REQUIRED")
        result[task] = dict(entry)
    return [result[key] for key in sorted(result)]


def _frozen(company, refs, *, execution=None):
    frozen = []
    for reference in refs:
        task, version = (reference[key] for key in ("task", "version"))
        header = store.record(store.TASK, task, lock=True)
        if store.open_seal(header)["company"] != company:
            policy.deny()
        status, data = service._frozen_in_transaction(task, version, header, execution=execution)
        f.require(status == "VALID", "OPENING_FREEZE_" + status)
        f.require(digest(data) == reference["digest"], "OPENING_FREEZE_DIGEST_CHANGED")
        frozen.append(data)
    return frozen


def _participants(frozen, confirmations, t0, held_since, now):
    people = {}
    for task in frozen:
        found, used = evidence.actor_evidence(task, confirmations.get(task["task"], {}), t0, held_since, now)
        f.require(used == confirmations.get(task["task"], {}).keys(), "OPENING_PREPARER_CONFIRMATION_SCOPE")
        people[task["task"]] = found
    return people


def approve_t0(company, request_id, references, t0, *, approval_reference, movement_control, held_since, confirmations):
    """Capture explicitly authorized T0, custody controls and physical identity confirmations."""
    _company(company)
    refs, dt, hold = _references(references), _time(t0), _time(held_since)
    approval_reference, movement_control = review.reason(approval_reference), review.reason(movement_control)
    f.require(isinstance(confirmations, dict) and confirmations.keys() <= {entry["task"] for entry in refs},
              "OPENING_PREPARER_CONFIRMATION_SCOPE")
    identities = {}
    for task, mappings in confirmations.items():
        f.require(isinstance(mappings, dict), "OPENING_PREPARER_CONFIRMATION_SCOPE")
        identities[task] = {}
        for label, entry in mappings.items():
            f.require(isinstance(entry, dict) and set(entry) == {"user", "evidence"},
                      "OPENING_PREPARER_CONFIRMATION_SCOPE")
            review.reason(label)
            identities[task][label] = dict(
                user=review.reason(entry["user"]), evidence=review.reason(entry["evidence"]),
            )
    payload = [refs, _stamp(dt), approval_reference, movement_control, _stamp(hold), identities]

    def action(control, event):
        f.require(not control.first_group, "OPENING_INITIALIZATION_ALREADY_STARTED")
        _require_resolved_attempts(company, control)
        now = _now()
        f.require(hold <= min(dt, now), "OPENING_CUTOVER_HOLD_INVALID")
        frozen = _frozen(company, refs)
        _participants(frozen, identities, dt, hold, now)
        event.update(references=refs, t0=_stamp(dt), held_since=_stamp(hold), approval_reference=approval_reference,
                     movement_control=movement_control, confirmations=identities)
        return {"t0_approval": event["id"]}, {"id": event["id"], "t0": event["t0"]}

    return _mutate(OP.OPENING_T0_APPROVE, company, request_id, "T0_APPROVAL", payload, action)


def _dimension(result, name, check):
    try:
        value = check()
    except f.Error as error:
        result[name] = {"status": "BLOCKED", "code": str(error)}
        return None
    result[name] = {"status": "VERIFIED"}
    return value


def _coverage(company, frozen):
    positions = evidence.physical_locations(company)
    counted = {}
    for task in frozen:
        f.require(not counted.keys() & task["locations"].keys(), "OPENING_COMPANY_DUPLICATE_LOCATION")
        counted.update(task["locations"])
    f.require(positions.keys() == counted.keys(), "OPENING_COMPANY_LOCATION_COVERAGE")
    f.require(all(positions[key][0] == warehouse for key, warehouse in counted.items()),
              "OPENING_COMPANY_LOCATION_MAPPING")
    return positions


def _baseline(company, positions, handoffs, t0, execution=None, *, facts=None, compare_physical=True):
    baseline = evidence.stock_baseline(
        company, positions, handoffs, execution=execution, facts=facts, compare_physical=compare_physical,
    )
    latest = baseline["native_latest"]
    f.require(latest is None or t0 > review.count_time(latest), "OPENING_T0_NOT_AFTER_NATIVE_BASELINE")
    if execution is not None:
        execution.verify_baseline_timing(baseline)
    return baseline


def diagnose_t0(company, references, *, t0=None):
    """Show the latest validated base SLE time to the authorized T0 approver."""
    with _read(OP.OPENING_T0_APPROVE, _company(company)):
        control = _control(company)
        f.require(not control or not control.first_group, "OPENING_INITIALIZATION_ALREADY_STARTED")
        frozen = _frozen(company, _references(references))
        positions = _coverage(company, frozen)
        buckets, _, _ = evidence.tally(frozen)
        handoffs = evidence.exclusions_and_handoffs(frozen, positions, buckets)
        baseline = evidence.stock_baseline(company, positions, handoffs)
        latest = baseline["native_latest"]
        candidate = _time(t0) if t0 is not None else None
        last_time = review.count_time(latest) if latest else None
        earliest = last_time.replace(microsecond=0) + timedelta(seconds=1) if last_time else None
        return dict(
            status="BLOCKED" if candidate and last_time and candidate <= last_time else "VERIFIED",
            native_latest=latest, native_precision=6, approved_precision=0,
            earliest_candidate=_stamp(earliest) if earliest else None, history_digest=baseline["native_history"],
        )


def _assess(company, approval_id, *, now, plan=None, execution=None, dimensions=None,
            facts=None, compare_physical=True, isolated_restore=False):
    result = dimensions if dimensions is not None else {}
    result.update({key: {"status": "NOT_EVALUATED"} for key in CHECKS})
    approved, approval_digest = _sealed(DECISION, approval_id, company, "T0_APPROVAL")
    t0 = review.count_time(approved["t0"])
    result["t0"] = dict(status="FUTURE" if now < t0 else "REACHED", at=approved["t0"])
    frozen = _dimension(result, "frozen", lambda: _frozen(company, approved["references"], execution=execution))
    baseline = preparers = None
    skus = set()
    if frozen is not None:
        preparers = _dimension(result, "preparers", lambda: _participants(
            frozen, approved["confirmations"], t0, review.count_time(approved["held_since"]), now,
        ))
        positions = _dimension(result, "coverage", lambda: _coverage(company, frozen))
        if positions is not None:
            def _combine():
                buckets, groups, rule = evidence.tally(frozen)
                return buckets, groups, rule, evidence.exclusions_and_handoffs(frozen, positions, buckets)

            if combined := _dimension(result, "exclusions", _combine):
                buckets, groups, rule, handoffs = combined
                skus = {row["sku"] for row in buckets.values()}
                try:
                    baseline = _baseline(company, positions, handoffs, t0, execution,
                                         facts=facts, compare_physical=compare_physical)
                except f.Error as error:
                    category = "transit" if "TRANSIT" in str(error) else "inventory"
                    result[category] = {"status": "BLOCKED", "code": str(error)}
                else:
                    result["transit"] = result["inventory"] = {"status": "VERIFIED"}
    cfg, errors = _configuration(company, t0, skus, isolated_restore=isolated_restore)
    result["configuration"] = {"status": "BLOCKED", "codes": errors} if errors else {"status": "VERIFIED"}
    if baseline is not None and preparers is not None and not errors:
        original = plan["evidence"] if plan else None
        if execution:
            cfg = execution.original_configuration(cfg, original["configuration"])
        if original and original["group_rule"] == grouping.LEGACY:
            for field in ("native_latest", "native_timing"):
                if field not in original["baseline"]:
                    baseline.pop(field)
        else:
            groups = _dimension(result, "exclusions", lambda: grouping.native_groups(buckets, positions, cfg["items"]))
            if groups is None:
                return result, None
            rule = grouping.RULE
        if any(approved["confirmations"].values()):
            # The account that resolves physical labels contributes substantive evidence.
            preparers["identity_confirmation"] = [[approved["actor"], approval_id, approved["at"]]]
        return result, dict(
            company=company, t0_approval=approval_id, t0_approval_digest=approval_digest, t0=approved["t0"],
            references=approved["references"], preparers=sorted({row[0] for rows in preparers.values() for row in rows}),
            preparation_evidence=preparers, positions=positions, buckets=buckets, groups=groups, group_rule=rule,
            configuration=cfg, baseline=baseline,
            coverage={data["task"]: data["coverage"] for data in frozen},
            exclusions={data["task"]: data["review"]["source_coverage"] for data in frozen},
        )
    return result, None


def _block_reason(dimensions):
    for dimension in dimensions.values():
        if dimension["status"] == "BLOCKED":
            return dimension.get("code") or dimension["codes"][0]
    return DAMAGE


def readiness(company, approval_id):
    with _read(OP.OPENING_SIGNOFF, _company(company)):
        control = _control(company)
        state = control.state if control and control.active_plan and control.t0_approval == approval_id else "NO_PLAN"
        plan = _sealed(PLAN, control.active_plan, company)[0] if state != "NO_PLAN" else None
        progress = _progress(control, plan) if plan else None
        dimensions, payload = _assess(company, approval_id, now=_now(), plan=plan, execution=progress)
        dimensions["signoff"] = {"status": state}
        if state in {SIGNED, *RUN_STATES}:
            plan, checksum = _sealed(PLAN, control.active_plan, company)
            valid, code = _current_signature(company, control, plan, checksum, _now())
            if valid and (payload is None or plan["evidence"] != payload):
                valid, code = False, _block_reason(dimensions) if payload is None else "OPENING_PLAN_EVIDENCE_DRIFT"
            dimensions["signoff"].update(effective=valid, code=code)
        return {"dimensions": dimensions, "production_acceptance": "PENDING"}


def _require_resolved_attempts(company, control):
    if control.active_plan:
        from .execution import require_resolved

        plan, _ = _sealed(PLAN, control.active_plan, company)
        require_resolved(plan)


def create_plan(company, request_id, approval_id, *, reason="Prepare approved opening inventory"):
    reason = review.reason(reason)

    def action(control, event):
        f.require(control.t0_approval == approval_id, "OPENING_T0_APPROVAL_INACTIVE")
        f.require(not control.first_group and (not control.active_plan or control.state in TERMINAL),
                  "OPENING_COMPANY_PLAN_EXISTS")
        _require_resolved_attempts(company, control)
        dimensions, data = _assess(company, approval_id, now=_now())
        f.require(data is not None, _block_reason(dimensions) if data is None else DAMAGE)
        version = int(control.plan_version or 0) + 1
        identity = digest([company, "opening-plan", version])[:32]
        plan = dict(id=identity, company=company, version=version, actor=event["actor"],
                    at=event["at"], reason=reason, evidence=data)
        checksum = digest(plan)
        store.seal(PLAN, identity, plan, subject=_subject(company))
        event.update(plan=identity, digest=checksum, reason=reason)
        result = dict(id=identity, version=version, digest=checksum, state=PENDING,
                      buckets=len(data["buckets"]), groups=len(data["groups"]),
                      zero_buckets=sum(Decimal(row["total"]) == 0 for row in data["buckets"].values()),
                      t0=dimensions["t0"]["status"])
        return dict(active_plan=identity, state=PENDING, plan_version=str(version), signature=None), result

    return _mutate(OP.OPENING_SIGNOFF, company, request_id, "CREATE_PLAN", [approval_id, reason], action)


def _active(company, control, identity, checksum, *, started=False):
    f.require(control and control.active_plan == identity and (started or not control.first_group),
              "OPENING_PLAN_INACTIVE")
    plan, actual = _sealed(PLAN, identity, company)
    f.require(actual == checksum and str(plan["version"]) == control.plan_version, "OPENING_PLAN_DIGEST_CHANGED")
    return plan


def _progress(control, plan):
    from .execution import verified_progress

    return verified_progress(control, plan)


def _revalidate(company, control, plan, *, now):
    approved = plan["evidence"]["t0_approval"]
    f.require(control.t0_approval == approved, "OPENING_T0_APPROVAL_INACTIVE")
    progress = _progress(control, plan)
    dimensions, current = _assess(company, approved, now=now, plan=plan, execution=progress)
    f.require(current is not None, _block_reason(dimensions) if current is None else DAMAGE)
    f.require(current == plan["evidence"], "OPENING_PLAN_EVIDENCE_DRIFT")
    return progress


def inspect_plan(company, identity, checksum):
    """Minimized projection with no source files, product fields or native configuration."""
    with _read(OP.OPENING_SIGNOFF, _company(company)):
        control = _control(company)
        plan, actual = _sealed(PLAN, identity, company)
        f.require(actual == checksum, "OPENING_PLAN_DIGEST_CHANGED")
        data = plan["evidence"]
        return dict(id=identity, version=plan["version"], digest=actual, references=data["references"],
                    t0=data["t0"], state=control.state if control and control.active_plan == identity else "HISTORICAL",
                    location_count=len(data["positions"]), preparer_count=len(data["preparers"]),
                    actor_is_preparer=policy.active_actor() in data["preparers"],
                    bucket_count=len(data["buckets"]), group_ids=sorted(data["groups"]))



def review_plan(company, identity, checksum, *, category, offset=0, limit=50):
    """Read an exact current or historical plan without preparing or changing it."""
    with _read(OP.OPENING_SIGNOFF, _company(company)):
        plan_review.validate_page(category, offset, limit)
        identity = policy._record_id(identity)
        if not frappe.db.exists(PLAN, {"name": identity, "subject": _subject(company)}):
            policy.deny()
        plan, actual = _sealed(PLAN, identity, company)
        f.require(actual == checksum, "OPENING_PLAN_DIGEST_CHANGED")
        control = _control(company)
        current = bool(control and control.active_plan == identity)
        if current:
            state = control.state
        else:
            terminal = frappe.db.get_values(
                DECISION, {"subject": _subject(company), "reference": identity, "kind": ("in", sorted(TERMINAL))},
                ("name", "kind"), for_update=True,
            )
            f.require(len(terminal) == 1, DAMAGE)
            event, _ = _sealed(DECISION, terminal[0][0], company, terminal[0][1])
            f.require(event["plan"] == identity and event["version"] == plan["version"]
                      and event["digest"] == actual, DAMAGE)
            state = event["kind"]
        product_read = OP.PRODUCT_READ in policy.granted_operations(locked=True)
        data = plan_review.page(plan, category, offset, limit, product_read=product_read)
        return dict(data, company=company, id=identity, version=plan["version"], digest=actual,
                    current=current, state=state, category=category, t0=plan["evidence"]["t0"],
                    group_rule=plan["evidence"]["group_rule"])


def _related(kind, identity):
    return frappe.db.get_value(DECISION, {"kind": kind, "reference": identity}, "name", for_update=True)


def _exception_evidence(company, identity, plan, checksum, user, signature=None):
    grant, _ = _sealed(DECISION, identity, company, "EXCEPTION_GRANT")
    f.require(grant["plan"] == plan["id"] and grant["digest"] == checksum and grant["grantee"] == user
              and grant["actor"] != user, "OPENING_EXCEPTION_MISMATCH")
    consumed_id = digest(["opening-exception-consumption", identity])
    if signature is not None:
        consumed, _ = _sealed(DECISION, consumed_id, company, "EXCEPTION_CONSUMED")
        f.require(consumed["signature"] == signature and consumed["grant"] == identity
                  and consumed["actor"] == user and consumed["plan"] == plan["id"]
                  and consumed["digest"] == checksum, DAMAGE)
    return grant, consumed_id


def _exception(company, identity, plan, checksum, user, now, *, signature=None):
    grant, consumed_id = _exception_evidence(company, identity, plan, checksum, user, signature)
    f.require(not _related("EXCEPTION_REVOKE", identity), "OPENING_EXCEPTION_REVOKED")
    f.require(now < review.count_time(grant["expires"]), "OPENING_EXCEPTION_EXPIRED")
    f.require(_has(OP.OPENING_EXCEPTION_AUTHORIZE, company, grant["actor"])
              and _has(OP.OPENING_SIGNOFF, company, user), "OPENING_EXCEPTION_PERMISSION_CHANGED")
    if signature is None:
        f.require(not frappe.db.exists(DECISION, consumed_id), "OPENING_EXCEPTION_ALREADY_CONSUMED")


def verify_historical_signature(company, plan, checksum, identity, first_at, last_at):
    event, _ = _sealed(DECISION, identity, company, "SIGN")
    signed_at = review.count_time(event["at"])
    f.require((event["plan"], event["version"], event["digest"]) == (plan["id"], plan["version"], checksum)
              and signed_at <= first_at, DAMAGE)
    if event["exception"]:
        f.require(event["actor"] in plan["evidence"]["preparers"], DAMAGE)
        grant, _ = _exception_evidence(company, event["exception"], plan, checksum, event["actor"], identity)
        f.require(review.count_time(grant["at"]) <= signed_at and last_at < review.count_time(grant["expires"]), DAMAGE)
        if revoked := _related("EXCEPTION_REVOKE", event["exception"]):
            revocation, _ = _sealed(DECISION, revoked, company, "EXCEPTION_REVOKE")
            f.require(review.count_time(revocation["at"]) >= last_at, DAMAGE)
    else:
        f.require(event["actor"] not in plan["evidence"]["preparers"], DAMAGE)
    for revoked in frappe.db.get_values(
        DECISION, {"subject": _subject(company), "kind": "REVOKED", "reference": plan["id"]},
        "name", pluck=True, for_update=True,
    ):
        revocation, _ = _sealed(DECISION, revoked, company, "REVOKED")
        if revocation.get("signature") == identity:
            f.require(review.count_time(revocation["at"]) >= last_at, DAMAGE)


def _require_signable(company, control, plan, checksum):
    if control.first_group:
        f.require(control.state in {"EXECUTING", "PAUSED"}, "OPENING_PLAN_INACTIVE")
        valid, _ = _current_signature(company, control, plan, checksum, _now())
        f.require(not valid, "OPENING_PLAN_STILL_VALID")
    else:
        f.require(control.state == PENDING, "OPENING_PLAN_INACTIVE")


def grant_exception(company, request_id, identity, checksum, grantee, *, expires, reason):
    dt, reason, grantee = _time(expires), review.reason(reason), review.reason(grantee)

    def action(control, event):
        plan = _active(company, control, identity, checksum, started=True)
        _require_signable(company, control, plan, checksum)
        f.require(event["actor"] != grantee, "OPENING_EXCEPTION_SELF_GRANT")
        _authorize(OP.OPENING_SIGNOFF, company, user=grantee)
        f.require(grantee in plan["evidence"]["preparers"], "OPENING_EXCEPTION_NOT_REQUIRED")
        now = _now()
        f.require(dt > now, "OPENING_EXCEPTION_EXPIRED")
        _revalidate(company, control, plan, now=now)
        now = _now()
        f.require(dt > now, "OPENING_EXCEPTION_EXPIRED")
        event.update(plan=identity, digest=checksum, grantee=grantee, expires=_stamp(dt), reason=reason,
                     at=_stamp(now))
        return {}, {"id": event["id"], "plan": identity, "expires": event["expires"]}

    return _mutate(OP.OPENING_EXCEPTION_AUTHORIZE, company, request_id, "EXCEPTION_GRANT",
                   [identity, checksum, grantee, _stamp(dt), reason], action)


def revoke_exception(company, request_id, grant_id, reason):
    reason = review.reason(reason)

    def action(control, event):
        grant, _ = _sealed(DECISION, grant_id, company, "EXCEPTION_GRANT")
        f.require(not _related("EXCEPTION_REVOKE", grant_id), "OPENING_EXCEPTION_REVOKED")
        event.update(plan=grant_id, target_plan=grant["plan"], digest=grant["digest"], reason=reason)
        return {}, {"id": grant_id, "state": "REVOKED"}

    return _mutate(OP.OPENING_EXCEPTION_AUTHORIZE, company, request_id, "EXCEPTION_REVOKE", [grant_id, reason], action)


def sign(company, request_id, identity, checksum, opinion, *, exception=None):
    opinion = review.reason(opinion)

    def action(control, event):
        plan = _active(company, control, identity, checksum, started=True)
        _require_signable(company, control, plan, checksum)
        now = _now()
        _revalidate(company, control, plan, now=now)
        now = _now()
        event["at"] = _stamp(now)
        actor = event["actor"]
        if actor in plan["evidence"]["preparers"]:
            f.require(exception, "OPENING_SIGNOFF_PREPARER")
            _exception(company, exception, plan, checksum, actor, now)
            consumed = dict(id=digest(["opening-exception-consumption", exception]), company=company,
                            kind="EXCEPTION_CONSUMED", grant=exception, actor=actor, at=event["at"],
                            signature=event["id"], plan=identity, digest=checksum)
            store.seal(DECISION, consumed["id"], consumed, kind=consumed["kind"], subject=_subject(company),
                       reference=exception)
        else:
            f.require(exception is None, "OPENING_EXCEPTION_NOT_REQUIRED")
        event.update(plan=identity, version=plan["version"], digest=checksum, opinion=opinion,
                     exception=exception, previous_signature=control.signature or None)
        state = "EXECUTING" if control.first_group else SIGNED
        return dict(state=state, signature=event["id"]), dict(
            id=event["id"], at=event["at"], actor=actor, plan=identity, version=plan["version"],
            digest=checksum, opinion=opinion, state=state, method="EXCEPTION" if exception else "INDEPENDENT",
        )

    return _mutate(OP.OPENING_SIGNOFF, company, request_id, "SIGN", [identity, checksum, opinion, exception], action)


def _current_signature(company, control, plan, checksum, now):
    if not control.signature or control.state not in {SIGNED, *RUN_STATES}:
        return False, "OPENING_SIGNOFF_REQUIRED"
    if control.t0_approval != plan["evidence"]["t0_approval"]:
        return False, "OPENING_T0_APPROVAL_INACTIVE"
    try:
        event, _ = _sealed(DECISION, control.signature, company, "SIGN")
        f.require(event["plan"] == plan["id"] and event["digest"] == checksum
                  and event["version"] == plan["version"], DAMAGE)
        f.require(_has(OP.OPENING_SIGNOFF, company, event["actor"]), "OPENING_SIGNER_PERMISSION_CHANGED")
        if event["exception"]:
            f.require(event["actor"] in plan["evidence"]["preparers"], DAMAGE)
            _exception(company, event["exception"], plan, checksum, event["actor"], now,
                       signature=event["id"])
        else:
            f.require(event["actor"] not in plan["evidence"]["preparers"], DAMAGE)
    except f.Error as error:
        return False, str(error)
    return True, None


def _transition(company, request_id, identity, checksum, reason, state, allowed):
    reason = review.reason(reason)

    def action(control, event):
        if control.first_group:
            f.require(state == "REVOKED" and control.state in {"EXECUTING", "PAUSED"} and control.signature,
                      "OPENING_PLAN_INACTIVE")
            plan = _active(company, control, identity, checksum, started=True)
            event.update(plan=identity, version=plan["version"], digest=checksum, reason=reason,
                         previous=control.state, signature=control.signature)
            return {"state": "PAUSED", "signature": None}, {"id": identity, "state": "PAUSED", "event": event["id"]}
        f.require(control.state in allowed, "OPENING_PLAN_INACTIVE")
        plan = _active(company, control, identity, checksum)
        if state == "INVALIDATED":
            now = _now()
            valid, code = _current_signature(company, control, plan, checksum, now)
            try:
                _revalidate(company, control, plan, now=now)
            except f.Error as error:
                event["invalidation"] = str(error)
            else:
                f.require(control.state in {SIGNED, "PAUSED"} and not valid, "OPENING_PLAN_STILL_VALID")
                event["invalidation"] = code
        event.update(plan=identity, version=plan["version"], digest=checksum, reason=reason, previous=control.state)
        return {"state": state}, {"id": identity, "state": state, "event": event["id"]}

    return _mutate(OP.OPENING_SIGNOFF, company, request_id, state, [identity, checksum, reason], action)


def reject(company, request_id, identity, checksum, reason):
    return _transition(company, request_id, identity, checksum, reason, "REJECTED", {PENDING})


def revoke(company, request_id, identity, checksum, reason):
    return _transition(company, request_id, identity, checksum, reason, "REVOKED", {PENDING, SIGNED, "PAUSED"})


def invalidate(company, request_id, identity, checksum, reason):
    return _transition(company, request_id, identity, checksum, reason, "INVALIDATED", {PENDING, SIGNED, "PAUSED"})


def execution_subject(database, company, identity, checksum, group):
    """Take the common transaction locks and authorize the current opening actor."""
    f.require(database is frappe.local.db and getattr(database, "hp_read_committed", False)
              and database.sql("SELECT @@in_transaction")[0][0],
              "OPENING_EXECUTION_TRANSACTION_REQUIRED")
    lock_stock_writes(_company(company))
    _authorize(OP.OPENING_EXECUTE, company)
    control = _control(company)
    plan = _active(company, control, identity, checksum, started=True)
    from .execution import _group

    _group(plan["evidence"], group)
    return plan, control


def execution_qualification(company, control, plan, checksum, group):
    now = _now()
    valid, code = _current_signature(company, control, plan, checksum, now)
    f.require(valid, code)
    f.require(control.state not in EXECUTION_COMPLETE, "OPENING_EXECUTION_ALREADY_COMPLETE")
    f.require(now >= review.count_time(plan["evidence"]["t0"]), "OPENING_EXECUTION_T0_FUTURE")
    if plan["evidence"]["group_rule"] == grouping.LEGACY:
        grouping.check_legacy(plan["evidence"])
    if group != "ZERO":
        errors = configuration.opening_voucher_errors()
        f.require(not errors, errors[0] if errors else DAMAGE)


def validate_execution_in_transaction(database, company, identity, checksum, group, *, include_progress=False):
    """Validate the immutable plan on the actual write transaction and retain the stock lock."""
    plan, control = execution_subject(database, company, identity, checksum, group)
    progress = _revalidate(company, control, plan, now=_now())
    execution_qualification(company, control, plan, checksum, group)
    return (plan, control, progress) if include_progress else plan


def execution_readiness(company, identity, checksum, group):
    """Read-only projection. A future writer must repeat the checks in its own transaction."""
    with connection(read_committed=True) as db, store.quiet():
        validate_execution_in_transaction(db, company, identity, checksum, group)
        return {"status": "PRE_EXECUTION_VERIFIED", "plan": identity, "group": group}


def ensure_schema():
    from ..catalog.persistence import _index_columns

    index = "hp_v1_opening_control_subject"
    fields = ("scope_kind", "subject")
    if not _index_columns(CONTROL, index):
        frappe.db.add_unique(CONTROL, fields, constraint_name=index)
    if tuple(_index_columns(CONTROL, index)) != tuple((field, 0) for field in fields):
        frappe.throw("Invalid opening configuration and company control index.")
