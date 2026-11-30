"""Exercise V1-17A with committed synthetic facts and independent MariaDB connections."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from threading import Barrier
from time import monotonic
from unittest.mock import patch

import frappe

from access_probe import synthetic_user
from formal_catalog_probe import denied
from identity import require
from opening_probe import NOTE, _as, _id, _settings, _setup, _step
from probe import snapshot
from receipt_probe import ensure_fiscal_year

from haxpower_v1.access.config import set_scope
from haxpower_v1.access.policy import Mode, Operation as OP
from haxpower_v1.adapters.erpnext import item
from haxpower_v1.approval import service as ordinary
from haxpower_v1.inventory.operations.transaction import connection
from haxpower_v1.migration.store import pack
from haxpower_v1.opening_inventory import configuration, formats as f, service, signoff, store


def _now():
    return datetime.now(configuration.BUSINESS_TZ).replace(microsecond=0)


def _configure(t0):
    frappe.set_user("Administrator")
    settings = frappe.get_single("System Settings")
    settings.float_precision = "3"
    settings.language = settings.language or "en"
    settings.time_zone = "Asia/Shanghai"
    settings.save()
    frappe.db.set_single_value("Stock Settings", {
        "valuation_method": "FIFO",
        "allow_negative_stock": 0,
        "allow_negative_stock_for_batch": 0,
        "enable_serial_and_batch_no_for_item": 1,
        "auto_create_serial_and_batch_bundle_for_outward": 0,
        "auto_reserve_serial_and_batch": 0,
        "stock_frozen_upto": None,
        "stock_frozen_upto_days": 0,
    })
    ensure_fiscal_year(t0.date())
    frappe.db.commit()


def _configuration_failures(company, t0):
    with connection(read_committed=True) as db:
        scenarios = [
            ("System Settings", "float_precision", "2", "OPENING_CONFIG_FLOAT_PRECISION"),
            ("System Settings", "time_zone", "UTC", "OPENING_CONFIG_TIME_ZONE"),
            ("Stock Settings", "allow_negative_stock", 1, "OPENING_CONFIG_NEGATIVE_STOCK"),
            ("Stock Settings", "auto_create_serial_and_batch_bundle_for_outward", 1, "OPENING_CONFIG_BATCH"),
            ("Stock Settings", "stock_frozen_upto_days", 10, "OPENING_CONFIG_ROLLING_FREEZE"),
            ("Stock Settings", "valuation_method", "Moving Average", "OPENING_CONFIG_FIFO"),
        ]
        for doctype, field, value, expected in scenarios:
            db.savepoint("signoff_config_error")
            db.set_single_value(doctype, field, value)
            _, errors = configuration.site_snapshot()
            require(expected in errors, f"configuration error missed: {expected}")
            db.rollback(save_point="signoff_config_error")
            db.release_savepoint("signoff_config_error")
        db.set_single_value("Stock Settings", "stock_frozen_upto", t0.date().isoformat())
        site, _ = configuration.site_snapshot()
        company_values, _ = configuration.company_snapshot(company)
        require("OPENING_CONFIG_PERIOD_CLOSED" in configuration.posting_conditions(site, company_values, t0),
                "native inclusive stock freeze date did not block approved T0")
        db.rollback()


def _users(company, actors):
    tag = _id()[:8]
    for role, operations in {
        "authority": (OP.SYSTEM_MAINTAIN, OP.OPENING_T0_APPROVE, OP.OPENING_EXCEPTION_AUTHORIZE),
        "signer": (OP.OPENING_SIGNOFF,),
        "executor": (OP.OPENING_EXECUTE,),
        "signer-selected": (OP.OPENING_SIGNOFF,),
    }.items():
        actor, _ = synthetic_user(tag, role, *operations)
        actors[role] = actor
        if role == "signer-selected":
            warehouses = frappe.get_all(
                "HP V1 Warehouse", filters={"company": company, "kind": "Physical"}, pluck="name",
            )
            set_scope(actor, company, Mode.SELECTED, warehouses)
        else:
            set_scope(actor, company, Mode.ALL)
    counter = frappe.get_doc("User", actors["counter"])
    counter.add_roles(OP.OPENING_SIGNOFF.role, OP.OPENING_EXCEPTION_AUTHORIZE.role)
    frappe.db.commit()


def _compete(site, company, plan, actor, exception=None, *, same_key=False):
    gate = Barrier(2)
    request = _id()

    def attempt():
        frappe.init(site=site, sites_path=str(Path.cwd()))
        frappe.connect()
        frappe.set_user(actor)
        frappe.conf[item.SETTINGS] = _settings()
        try:
            gate.wait(timeout=15)
            return signoff.sign(company, request if same_key else _id(), plan["id"], plan["digest"], NOTE,
                                exception=exception)
        except f.Error as error:
            require(str(error) == "OPENING_PLAN_INACTIVE", f"Unexpected concurrent result {error}")
            return None
        finally:
            frappe.destroy()

    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(attempt) for _ in range(2)]
        results = [future.result(timeout=120) for future in futures]
    if same_key:
        require(results[0] and results[0] == results[1], "same-key signoff did not replay")
        return results[0]
    result, = [result for result in results if result]
    return result


def _stock_snapshot():
    with connection(snapshot=True):
        before = snapshot()
        before["posted"]["Batch"] = frappe.get_all("Batch", fields=["*"], order_by="name")
        return {key: before[key] for key in (
            "sku", "warehouse", "batch", "posted", "operations", "inventory", "approval", "corrections",
        )}


def _round_trip(company, plan):
    with connection(read_committed=True):
        stored, checksum = signoff._sealed(signoff.PLAN, plan["id"], company)
        return stored, checksum


def run(site, company, actors, verified, *, scale=False, execute_small=False, partial=False):
    """Use the production V1-16C workflow's sealed data and real test users."""
    started = monotonic()
    t0 = _now() + (timedelta(seconds=-1) if scale or execute_small else timedelta(minutes=20))
    _configure(t0)
    _users(company, actors)
    if not scale:
        _configuration_failures(company, t0)
    before = _stock_snapshot()
    held_since = "2026-01-01T00:00:00+08:00"
    manifest = verified["manifest"]
    refs = [{"task": manifest["task"], "version": manifest["id"], "digest": verified["digest"]}]
    labels = {row["counter"]: dict(user=actors["counter"], evidence=NOTE)
              for row in manifest["counts"].values() if row["actual"] is not None}
    for row in manifest["review"]["source_coverage"].values():
        for key in ("observer", "custodian"):
            if key in row:
                labels[row[key]] = dict(user=actors["counter"], evidence=NOTE)
    _as(actors, "authority")
    with patch.dict(frappe.conf, {"hp_v1_opening_site_config_approvers": [actors["authority"]]}):
        with connection(read_committed=True):
            current = signoff._control(None)
            company_control = signoff._control(company)
        signoff.approve_configuration(None, _id(), NOTE, expected_previous=current.configuration if current else None)
        signoff.approve_configuration(company, _id(), NOTE,
                                      expected_previous=company_control.configuration if company_control else None)
    if labels:
        denied(f.Error, lambda: signoff.approve_t0(
            company, _id(), refs, t0.isoformat(), approval_reference=NOTE, movement_control=NOTE, held_since=held_since, confirmations={},
        ), "OPENING_PREPARER_IDENTITY_REQUIRED")

    def approve(dt):
        return signoff.approve_t0(company, _id(), refs, dt.isoformat(), approval_reference=NOTE, movement_control=NOTE,
                                  held_since=held_since, confirmations={manifest["task"]: labels})

    approved = approve(t0)
    diagnostic = signoff.diagnose_configuration(company, t0=t0.isoformat())
    require(diagnostic["status"] == "VERIFIED", f"formal configuration rejected: {diagnostic['codes']}")
    _as(actors, "signer-selected")
    denied(frappe.PermissionError, lambda: signoff.create_plan(company, _id(), approved["id"]), "access is denied")
    _as(actors, "signer")
    readiness = signoff.readiness(company, approved["id"])
    checks = readiness["dimensions"]
    elapsed = monotonic()
    request = _id()
    acquired = []
    base_lock = signoff.lock_stock_writes

    def timed_lock(target=None):
        base_lock(target)
        acquired.append(monotonic())

    try:
        with patch.object(signoff, "lock_stock_writes", timed_lock):
            plan = signoff.create_plan(company, request, approved["id"])
    except f.Error as error:
        raise ValueError(f"Opening plan blocked by {error}, dimensions={checks}") from error
    planning = monotonic() - elapsed
    lock_window = monotonic() - acquired[0]
    require(plan["t0"] == ("REACHED" if scale or execute_small else "FUTURE"), "wrong T0 readiness")
    stored, checksum = _round_trip(company, plan)
    require(checksum == plan["digest"], "plan digest did not round-trip")
    require(signoff.create_plan(company, request, approved["id"]) == plan, "plan replay changed")
    denied(f.Error, lambda: signoff.create_plan(company, _id(), approved["id"]), "OPENING_COMPANY_PLAN_EXISTS")
    data = stored["evidence"]
    first_plan = plan
    if not scale:
        _review_evidence(company, actors, plan, stored, manifest)
    require(actors["counter"] in data["preparers"] and actors["authority"] in data["preparers"]
            and actors["signer"] not in data["preparers"],
            "workbook identity or authenticated preparer evidence missing")
    require(not any(data["buckets"][bucket]["total"] == "0"
                    for group in data["groups"].values() for bucket in group["buckets"]),
            "physical zero became an execution group item")
    if plan["groups"]:
        group = next(iter(data["groups"]))
    receipt = _sign_with_lost_response(company, plan) if not scale else signoff.sign(
        company, _id(), plan["id"], plan["digest"], NOTE,
    )
    require(receipt["method"] == "INDEPENDENT", "normal signoff did not record independent actor")
    if execute_small:
        from opening_execution_probe import small

        return small(company, actors, plan, stored, partial=partial)
    if scale:
        require(_stock_snapshot() == before, "scaled signoff altered quantity or business facts")
        _report(plan, stored, started, planning, lock_window, scale=True)
        from opening_execution_probe import run as execute_scale

        return execute_scale(company, actors, plan, stored)
    if plan["groups"]:
        _as(actors, "executor")
        denied(f.Error, lambda: signoff.execution_readiness(company, plan["id"], plan["digest"], group),
               "OPENING_EXECUTION_T0_FUTURE")
        if not scale:
            with patch.object(signoff, "_now", return_value=t0 + timedelta(seconds=1)):
                require(signoff.execution_readiness(company, plan["id"], plan["digest"], group)["status"] ==
                        "PRE_EXECUTION_VERIFIED", "reached T0 did not qualify valid plan")
    _as(actors, "signer")
    require(signoff.readiness(company, approved["id"])["dimensions"]["signoff"]["effective"],
            "independent signoff did not revalidate")
    frappe.set_user("Administrator")
    frappe.db.set_value("Company", company, "enable_perpetual_inventory", 1)
    frappe.db.commit()
    _as(actors, "signer")
    changed = signoff.readiness(company, approved["id"])["dimensions"]
    require("OPENING_CONFIG_DRIFT" in changed["configuration"]["codes"] and not changed["signoff"]["effective"],
            "configuration drift left signoff effective")
    signoff.invalidate(company, _id(), plan["id"], plan["digest"], NOTE)
    frappe.set_user("Administrator")
    frappe.db.set_value("Company", company, "enable_perpetual_inventory", 0)
    frappe.db.commit()

    _as(actors, "signer")
    plan = signoff.create_plan(company, _id(), approved["id"])
    historical = signoff.review_plan(company, first_plan["id"], first_plan["digest"], category="BUCKETS", limit=1)
    current = signoff.review_plan(company, plan["id"], plan["digest"], category="BUCKETS", limit=1)
    require(not historical["current"] and historical["state"] == "INVALIDATED"
            and historical["digest"] == first_plan["digest"] and current["current"]
            and current["state"] == signoff.PENDING and historical["entries"] == current["entries"],
            "historical review substituted another digest or state")
    _as(actors, "counter")
    denied(f.Error, lambda: signoff.sign(company, _id(), plan["id"], plan["digest"], NOTE),
           "OPENING_SIGNOFF_PREPARER")
    denied(f.Error, lambda: signoff.grant_exception(
        company, _id(), plan["id"], plan["digest"], actors["counter"],
        expires=(t0 + timedelta(days=1)).isoformat(), reason=NOTE,
    ), "OPENING_EXCEPTION_SELF_GRANT")
    _as(actors, "authority")
    if not scale:
        denied(f.Error, lambda: signoff.grant_exception(
            company, _id(), plan["id"], plan["digest"], actors["counter"],
            expires=(_now() - timedelta(seconds=1)).isoformat(), reason=NOTE,
        ), "OPENING_EXCEPTION_EXPIRED")
        denied(frappe.PermissionError, lambda: signoff.grant_exception(
            company, _id(), plan["id"], plan["digest"], actors["executor"],
            expires=(t0 + timedelta(days=1)).isoformat(), reason=NOTE,
        ), "access is denied")
    grant = signoff.grant_exception(company, _id(), plan["id"], plan["digest"], actors["counter"],
                                    expires=(t0 + timedelta(days=1)).isoformat(), reason=NOTE)
    _as(actors, "counter")
    _assert_rollback(company, plan, grant["id"])
    receipt = _compete(site, company, plan, actors["counter"], grant["id"], same_key=False)
    require(receipt["method"] == "EXCEPTION", "single-use self-signoff missing")
    if not scale:
        _as(actors, "signer")
        with patch.object(signoff, "_now", return_value=t0 + timedelta(days=2)):
            require(signoff.readiness(company, approved["id"])["dimensions"]["signoff"]["code"] ==
                    "OPENING_EXCEPTION_EXPIRED", "consumed exception bypassed expiry at execution validation")
        frappe.set_user("Administrator")
        frappe.db.set_value("User", actors["counter"], "enabled", 0)
        frappe.db.commit()
        _as(actors, "signer")
        require(signoff.readiness(company, approved["id"])["dimensions"]["signoff"]["code"] ==
                "OPENING_SIGNER_PERMISSION_CHANGED", "disabled signer retained effective signoff")
        frappe.set_user("Administrator")
        frappe.db.set_value("User", actors["counter"], "enabled", 1)
        frappe.db.commit()
    _as(actors, "authority")
    signoff.revoke_exception(company, _id(), grant["id"], NOTE)
    _as(actors, "signer")
    require(signoff.readiness(company, approved["id"])["dimensions"]["signoff"]["code"] == "OPENING_EXCEPTION_REVOKED",
            "revoked used exception still authorizes execution")
    signoff.invalidate(company, _id(), plan["id"], plan["digest"], NOTE)
    require(_stock_snapshot() == before, "opening signoff altered quantity or business facts")
    _report(plan, stored, started, planning, lock_window, scale=False)
    return first_plan


def _report(plan, stored, started, planning, lock_window, *, scale):
    phases = f"plan={planning:.2f}s guard_to_return={lock_window:.2f}s total={monotonic()-started:.2f}s"
    print(f"V1-17A {'scale' if scale else 'signoff'} buckets={plan['buckets']} explicit_zero={plan['zero_buckets']} "
          f"groups={plan['groups']} evidence_bytes={len(pack(stored))} {phases}. Native and domain stock unchanged.",
          flush=True)
    frappe.set_user("Administrator")



def _sign_with_lost_response(company, plan):
    @contextmanager
    def uncertain(**kwargs):
        with connection(**kwargs) as db:
            commit = db.commit

            def lose_response():
                commit()
                raise OSError("synthetic loss of COMMIT response")

            with patch.object(db, "commit", lose_response):
                yield db

    request = _id()
    with patch.object(signoff, "connection", uncertain):
        result = signoff.sign(company, request, plan["id"], plan["digest"], NOTE)
    require(result == signoff.sign(company, request, plan["id"], plan["digest"], NOTE),
            "COMMIT confirmation did not replay durable receipt")
    return result


def _assert_rollback(company, plan, grant_id):
    seal = store.seal
    request = _id()

    def fail_sign(table, key, data, **indexed):
        if table == signoff.DECISION and data["kind"] == "SIGN":
            raise RuntimeError("synthetic failure after exception consumption")
        return seal(table, key, data, **indexed)

    with patch.object(store, "seal", fail_sign):
        denied(RuntimeError, lambda: signoff.sign(company, request, plan["id"], plan["digest"], NOTE,
                                                   exception=grant_id), "synthetic failure")
    with connection(read_committed=True):
        require(not signoff._related("EXCEPTION_CONSUMED", grant_id)
                and signoff._control(company).state == signoff.PENDING,
                "failed signing left an exception consumed or plan state changed")


def _freeze_empty(company, locations, actors):
    _as(actors, "operator")
    state = service.create(_id(), company, list(locations), "BLIND")
    state = _step(service.start_count, state, NOTE)
    _as(actors, "counter")
    state = _step(service.submit, state, {loc: NOTE for loc in locations})
    _as(actors, "reviewer")
    approved = _step(service.approve, state, rows={}, buckets={}, scope_reason=NOTE,
                     transit={"state": "NONE", "reason": NOTE})
    _as(actors, "freezer")
    return _step(service.freeze, approved)


def _ref(frozen):
    verified = service.verify_frozen(frozen["task"], frozen["id"])
    require(verified["status"] == "VALID", "workflow failed to freeze empty physical coverage")
    return {"task": frozen["task"], "version": frozen["id"], "digest": verified["digest"]}


def multi(site):
    with patch.dict(frappe.conf, {item.SETTINGS: _settings()}):
        company, _, locations, actors = _setup(_id()[:8])
        first = _ref(_freeze_empty(company, {locations["L1"]}, actors))
        second = _ref(_freeze_empty(company, set(locations.values()) - {locations["L1"]}, actors))
        duplicate = _ref(_freeze_empty(company, {locations["L1"]}, actors))
        t0 = _now() - timedelta(seconds=1)
        _configure(t0)
        _users(company, actors)
        _as(actors, "authority")
        setting = ordinary.get_settings()
        ordinary.configure(True, setting.revision, NOTE)
        before = _stock_snapshot()
        with patch.dict(frappe.conf, {"hp_v1_opening_site_config_approvers": [actors["authority"]]}):
            with connection(read_committed=True):
                current = signoff._control(None)
            signoff.approve_configuration(None, _id(), NOTE, expected_previous=current.configuration if current else None)
            signoff.approve_configuration(company, _id(), NOTE)

        def t0_for(refs):
            _as(actors, "authority")
            result = signoff.approve_t0(company, _id(), refs, t0.isoformat(), approval_reference=NOTE,
                                        movement_control=NOTE, held_since=t0.isoformat(), confirmations={})
            _as(actors, "signer")
            return result["id"]

        incomplete = t0_for([first])
        require(signoff.readiness(company, incomplete)["dimensions"]["coverage"]["code"] ==
                "OPENING_COMPANY_LOCATION_COVERAGE", "missing empty leaf did not block company coverage")
        overlap = t0_for([first, second, duplicate])
        require(signoff.readiness(company, overlap)["dimensions"]["coverage"]["code"] ==
                "OPENING_COMPANY_DUPLICATE_LOCATION", "duplicate leaf did not block company coverage")

        approved = t0_for([second, first])
        plan = signoff.create_plan(company, _id(), approved)
        stored, _ = _round_trip(company, plan)
        require(len(stored["evidence"]["references"]) == 2 and len(stored["evidence"]["positions"]) == 7
                and plan["groups"] == 0 and plan["buckets"] == 0,
                "two frozen empty scopes did not form a single deterministic plan")
        require(_compete(site, company, plan, actors["signer"], same_key=True)["method"] == "INDEPENDENT",
                "ordinary approval switch prevented independent signoff")
        foreign = frappe.db.get_value(
            signoff.PLAN, {"subject": ("!=", signoff._subject(company))}, ("name", "checksum"),
        )
        if foreign:
            denied(frappe.PermissionError, lambda: signoff.review_plan(company, *foreign, category="BUCKETS"),
                   "access is denied")
        with connection(read_committed=True), store.quiet():
            denied(frappe.PermissionError, lambda: frappe.get_doc(
                doctype=signoff.CONTROL, subject="Synthetic forgery", scope_kind="COMPANY",
            ).insert(ignore_permissions=True), "access is denied")
        require(_stock_snapshot() == before, "multi-task signoff altered existing quantity and operation facts")
        from haxpower_v1.opening_inventory import execution
        _as(actors, "executor")
        request = _id()
        from opening_recovery_probe import abandon, interrupt_commit

        args = company, plan["id"], plan["digest"], execution.ZERO
        abandon(args, request, "before_stock_transaction")
        denied(f.Error, lambda: execution.execute_group(*args, _id()), "OPENING_COMMIT_RECOVERY_REQUIRED")
        absent = execution.recover_group(*args, request)
        require(absent["group_status"] == "NOT_COMMITTED" and absent["can_execute"], str(absent))
        interrupt_commit(args, request, phase="stock", committed=True, recovery_unavailable=True)
        zero = execution.recover_group(*args, request)
        require(zero["group_status"] == "COMMITTED" and zero["receipt"]["status"] == execution.COMPLETE
                and zero["receipt"]["document"] is None, "zero initialization lacked durable replay evidence")
        _as(actors, "authority")
        denied(f.Error, lambda: signoff.approve_t0(
            company, _id(), [first, second], t0.isoformat(), approval_reference=NOTE, movement_control=NOTE,
            held_since=t0.isoformat(), confirmations={},
        ), "OPENING_INITIALIZATION_ALREADY_STARTED")
        require(_stock_snapshot() == before, "zero completion changed native or domain stock facts")
        from opening_reconciliation_probe import closed
        from haxpower_v1.opening_inventory.reconciliation import reconcile

        closed(company, actors, plan, count=0, zeros=0, physical=0)
        from haxpower_v1.warehouse import service as warehouse
        frappe.set_user("Administrator")
        parent = frappe.db.get_value("HP V1 Warehouse", {"company": company, "kind": "Physical"}, "name")
        warehouse.create_location(parent, code="AFTER", display_name="Synthetic after signoff")
        frappe.db.commit()
        _as(actors, "signer")
        changed = signoff.readiness(company, approved)["dimensions"]
        require(changed["coverage"]["code"] == "OPENING_COMPANY_LOCATION_COVERAGE"
                and not changed["signoff"]["effective"], "new physical leaf left signoff effective")
        _as(actors, "reconciler")
        report = reconcile(company, plan["id"], plan["digest"], _id())
        require(report["state"] == "RECONCILIATION_BLOCKED" and report["summary"]["missing_locations"] == 1,
                "an uncovered empty leaf did not block company reconciliation")
        _as(actors, "authority")
        current = ordinary.get_settings()
        ordinary.configure(setting.inventory_approval_enabled, current.revision, NOTE)
    frappe.set_user("Administrator")
    print("V1-17A multi-task coverage: two freezes, seven empty leaves, overlap and missing scope rejected.", flush=True)




def _review_evidence(company, actors, plan, stored, manifest):
    from opening_review_probe import _without
    from haxpower_v1.access import policy

    def read(category="BUCKETS", **kwargs):
        return signoff.review_plan(company, plan["id"], plan["digest"], category=category, **kwargs)

    def evidence_snapshot():
        with connection(snapshot=True):
            return (
                {table: frappe.get_all(table, fields=["*"], order_by="name") for table in (
                    signoff.CONTROL, signoff.PLAN, signoff.DECISION, store.TASK, store.VERSION, store.FILE, store.BINDING,
                )},
                frappe.db.get_value("Company", company, "*", as_dict=True),
                frappe.db.sql("SELECT doctype,field,value FROM tabSingles "
                              "WHERE doctype IN ('Stock Settings','System Settings') ORDER BY doctype,field"),
            )

    snapshot_before = evidence_snapshot()
    quantity_before = _stock_snapshot()
    require(policy.granted_operations() == {OP.OPENING_SIGNOFF}, "reviewer had unrelated permissions")
    data = stored["evidence"]
    with patch.object(service, "_frozen_in_transaction", side_effect=AssertionError("review used live readiness")):
        first = read(limit=2)
        bucket_rows = first["entries"] + read(offset=2, limit=100)["entries"]
        require(first["digest"] == plan["digest"] and first["current"] and first["state"] == signoff.PENDING
                and first["total"] == len(data["buckets"]) and len(first["entries"]) == 2,
                "incorrect signoff review page metadata")
        require(read(offset=first["total"])["entries"] == [], "out-of-range page was not empty")

    expected = data["buckets"]
    require({row["bucket"]: (row["quantity"], row["explicit_zero"], row["sku"], row["batch"], row["unit"])
             for row in bucket_rows} ==
            {key: (row["total"], f.Decimal(row["total"]) == 0, row["sku"], row["batch"], row["unit"])
             for key, row in expected.items()}, "reviewed quantities or bucket identities differ from the plan")
    frozen_groups = manifest["review"]["groups"]
    require(all(row["reference"] == frozen_groups[row["bucket"]]["result"]["reference"]
                and row["comparison"] == frozen_groups[row["bucket"]]["result"]["comparison"]
                and row["difference"] == frozen_groups[row["bucket"]]["result"]["difference"]
                and "product" not in row and not set(f.PRODUCT_FIELDS) & row.keys()
                for row in bucket_rows), "sealed aggregate differences changed or restricted fields leaked")
    lines = read("COUNT_LINES", limit=100)["entries"]
    require({(row["bucket"], row["count_row"], row["quantity"]) for row in lines} ==
            {(key, line["row_key"], line["actual"]) for key, row in expected.items() for line in row["lines"]},
            "effective count associations changed")
    groups = read("GROUPS", limit=100)["entries"]
    require({(row["group"], row["bucket"], row["quantity"]) for row in groups} ==
            {(group, key, expected[key]["total"]) for group, row in data["groups"].items() for key in row["buckets"]},
            "execution group review changed sealed assignments")
    require({row["location"] for row in read("COVERAGE")["entries"]} == data["positions"].keys(),
            "coverage omitted a frozen leaf")
    decisions = read("DISPOSITIONS", limit=100)["entries"]
    require(len(decisions) >= len(manifest["dispositions"])
            and any(row.get("outcome") == "ABSENT" for row in decisions), "physical disposition review missing")
    serialized = frappe.as_json([bucket_rows, lines, groups, decisions, read("COVERAGE")])
    require(all(fragment not in serialized for fragment in (
        "Synthetic physical counter", '"counter"', '"observer"', '"sha256"', '"evidence"', "template_product",
        "enable_perpetual_inventory", "legacy_sku_code", "legacy_spec_code", "attributes",
    )), "audit projection leaked sensitive fields or operators")

    for kwargs, code in (({"offset": -1}, "OPENING_PAGE"), ({"offset": 2**31}, "OPENING_PAGE"),
                         ({"limit": 0}, "OPENING_PAGE"), ({"limit": 101}, "OPENING_PAGE"),
                         ({"limit": True}, "OPENING_PAGE"), ({"category": "RAW"}, "OPENING_PLAN_REVIEW_CATEGORY")):
        denied(f.Error, lambda: read(**kwargs), code)
    denied(f.Error, lambda: signoff.review_plan(company, plan["id"], "0" * 64, category="BUCKETS"),
           "OPENING_PLAN_DIGEST_CHANGED")
    denied(frappe.PermissionError, lambda: signoff.review_plan("Other Company", plan["id"], plan["digest"],
                                                              category="BUCKETS"), "access is denied")
    for file in manifest["files"]:
        denied(frappe.PermissionError, lambda: service.download(manifest["task"], file["id"]), "access is denied")
    denied(frappe.PermissionError, lambda: service.source_rows(manifest["task"], manifest["id"], f.STOCK),
           "access is denied")
    require(evidence_snapshot() == snapshot_before and _stock_snapshot() == quantity_before,
            "review changed configuration, preparation, signoff, or quantity facts")

    _as(actors, "signer-selected")
    denied(frappe.PermissionError, read, "access is denied")
    frappe.set_user("Administrator")
    set_scope(actors["signer-selected"], company, Mode.NONE)
    frappe.db.commit()
    _as(actors, "signer-selected")
    denied(frappe.PermissionError, read, "access is denied")
    _as(actors, "signer")
    with _without(actors["signer"], OP.OPENING_SIGNOFF):
        denied(frappe.PermissionError, read, "access is denied")
    frappe.set_user("Administrator")
    user = frappe.get_doc("User", actors["signer"])
    frappe.db.set_value("User", user.name, "enabled", 0)
    frappe.db.commit()
    _as(actors, "signer")
    denied(frappe.PermissionError, read, "access is denied")
    frappe.set_user("Administrator")
    frappe.db.set_value("User", user.name, "enabled", 1)
    user.append("roles", {"role": OP.PRODUCT_READ.role}).db_insert()
    frappe.db.commit()
    _as(actors, "signer")
    permitted = read(limit=100)["entries"]
    require(all("product" in row for row in permitted) and any(
        row["product"]["legacy_sku_code"] or row["product"]["legacy_spec_code"] or row["product"]["attributes"]
        for row in permitted
    ), "Product Read was not applied to sealed technical evidence")
    for file in manifest["files"]:
        denied(frappe.PermissionError, lambda: service.download(manifest["task"], file["id"]), "access is denied")
    frappe.set_user("Administrator")
    frappe.db.delete("Has Role", {"parent": user.name, "role": OP.PRODUCT_READ.role})
    frappe.db.commit()
    _as(actors, "signer")
    require("product" not in read(limit=1)["entries"][0], "Product Read revocation left technical data visible")
    require(evidence_snapshot() == snapshot_before and _stock_snapshot() == quantity_before,
            "review permissions probe changed configuration, preparation, signoff, or quantity facts")
    print("P2-01 exact paged bucket, count, difference, disposition, coverage and group review; signing-only access, "
          "live authorization, withheld files/fields and read-only snapshots verified.", flush=True)


def verify_handoff(company, locations, first, actors, *verified):
    from haxpower_v1.opening_inventory import company_evidence

    emptied = _ref(_freeze_empty(company, set(locations.values()) - {first}, actors))
    t0 = _now() + timedelta(minutes=20)
    manifests = [checked["manifest"] for checked in verified]
    references = [dict(task=manifest["task"], version=manifest["id"], digest=checked["digest"])
                  for manifest, checked in zip(manifests, verified, strict=True)]
    before = _stock_snapshot()

    def approve(refs):
        _as(actors, "authority")
        result = signoff.approve_t0(
            company, _id(), [*refs, emptied], t0.isoformat(), approval_reference=NOTE,
            movement_control=NOTE, held_since=_now().isoformat(),
            confirmations={ref["task"]: {"Synthetic receiving custodian": {
                "user": actors["counter"], "evidence": NOTE,
            }} for ref in refs},
        )
        _as(actors, "signer")
        return result["id"]

    if len(references) > 1:
        approved = approve(references)
        denied(f.Error, lambda: signoff.create_plan(company, _id(), approved), "OPENING_COMPANY_DUPLICATE_LOCATION")
        # V1-16C requires the dispatch source to be in scope for every handoff.
        # Read both real frozen tasks to exercise the additional line check
        # independently of the plan's earlier overlapping-location rejection.
        with signoff._read(OP.OPENING_SIGNOFF, company):
            frozen = signoff._frozen(company, references)
            positions = company_evidence.physical_locations(company)
            denied(f.Error, lambda: company_evidence.exclusions_and_handoffs(frozen, positions, {}),
                   "OPENING_COMPANY_DUPLICATE_HANDOFF")

    for reference in references:
        approved = approve([reference])
        check = signoff.readiness(company, approved)["dimensions"]
        require(check["transit"]["status"] == "VERIFIED" and check["inventory"]["status"] == "VERIFIED",
                f"legitimate reconciled transit was not accepted: {check}")
        plan = signoff.create_plan(company, _id(), approved)
        stored, _ = _round_trip(company, plan)
        baseline = stored["evidence"]["baseline"]["handoffs"]
        require(len(baseline) == 1 and not plan["groups"] and not plan["buckets"],
                "transit handoff was mixed into physical quantities")
        selected, = signoff.review_plan(company, plan["id"], plan["digest"], category="HANDOFFS")["entries"]
        sealed, = baseline.values()
        require(all(sealed["line"][key] == value for key, value in selected.items())
                and selected["remaining"] == "5" and "custodian" not in selected, "handoff review changed evidence")
        signoff.sign(company, _id(), plan["id"], plan["digest"], NOTE)
        signoff.revoke(company, _id(), plan["id"], plan["digest"], NOTE)

    from haxpower_v1.opening_inventory import execution

    _as(actors, "authority")
    reference = references[0]
    reached = _now() - timedelta(seconds=1)
    confirmation = {reference["task"]: {"Synthetic receiving custodian": {
        "user": actors["counter"], "evidence": NOTE,
    }}}
    approved = signoff.approve_t0(
        company, _id(), [reference, emptied], reached.isoformat(), approval_reference=NOTE,
        movement_control=NOTE, held_since=reached.isoformat(), confirmations=confirmation,
    )["id"]
    _as(actors, "signer")
    plan = signoff.create_plan(company, _id(), approved)
    signoff.sign(company, _id(), plan["id"], plan["digest"], NOTE)
    _as(actors, "executor")
    empty = execution.execute_group(company, plan["id"], plan["digest"], execution.ZERO, _id())
    require(empty["status"] == execution.COMPLETE and empty["document"] is None,
            "transit-only initialization produced a native voucher")
    require(_stock_snapshot() == before, "transit signoff or zero initialization altered quantity facts")
    from opening_reconciliation_probe import closed

    closed(company, actors, plan, count=0, zeros=0, physical=0, transit=5)
    _as(actors, "freezer")
    print("P1-01 real HANDOFF freezes: invalid line denied in V1-16C, duplicate company ownership blocked, "
          "valid handoffs with and without legacy ID signed; P2-01 sealed transit page verified.", flush=True)
