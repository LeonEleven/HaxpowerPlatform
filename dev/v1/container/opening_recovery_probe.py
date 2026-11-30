"""Independent MariaDB processes for interrupted opening attempts."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from multiprocessing import get_context
import os
from threading import Event
from unittest.mock import patch

import frappe

from formal_catalog_probe import denied
from identity import require
from opening_probe import _id
from stock_probe import session

from haxpower_v1.adapters.erpnext import item
from haxpower_v1.opening_inventory import execution, formats as f, signoff

EXIT_AT_CHECKPOINT = 91


def _abandon(site, actor, settings, args, request, phase):
    with session(site, actor, args[0]):
        frappe.conf[item.SETTINGS] = settings
        commit = execution.kernel._commit
        stage = execution._stage
        calls = 0

        def exit_at_stage(*args, **kwargs):
            os._exit(EXIT_AT_CHECKPOINT)

        def exit_at_commit(db):
            nonlocal calls
            calls += 1
            if calls == 2:
                if phase == "after_stock_commit":
                    commit(db)
                os._exit(EXIT_AT_CHECKPOINT)
            commit(db)

        with (
            patch.object(execution, "_stage", exit_at_stage if phase == "before_stock_transaction" else stage),
            patch.object(execution.kernel, "_commit", exit_at_commit),
        ):
            execution.execute_group(*args, request)


def abandon(args, request, phase):
    site, actor = frappe.local.site, frappe.session.user
    settings = dict(frappe.conf[item.SETTINGS])
    process = get_context("spawn").Process(target=_abandon, args=(site, actor, settings, args, request, phase))
    process.start()
    try:
        process.join(300)
        require(process.exitcode == EXIT_AT_CHECKPOINT, f"{phase} did not reach its process-exit checkpoint")
    finally:
        if process.is_alive():
            process.terminate()
            process.join(10)
        process.close()


def interrupt_commit(args, request, *, phase, committed, recovery_unavailable=False):
    commit = execution.kernel._commit
    connect = execution.connection
    calls = connections = 0

    def lose_response(db):
        nonlocal calls
        calls += 1
        if calls == (1 if phase == "registration" else 2):
            if committed:
                commit(db)
            raise OSError("synthetic COMMIT response loss")
        commit(db)

    @contextmanager
    def unavailable(**kwargs):
        nonlocal connections
        connections += 1
        if recovery_unavailable and connections > 2:
            raise OSError("independent MariaDB connection unavailable")
        with connect(**kwargs) as db:
            yield db

    code = ("OPENING_ATTEMPT_REGISTRATION_UNKNOWN" if phase == "registration" else
            "OPENING_COMMIT_UNKNOWN" if recovery_unavailable else "OPENING_COMMIT_ROLLED_BACK")
    with (
        patch.object(execution, "connection", unavailable),
        patch.object(execution.kernel, "_commit", lose_response),
    ):
        denied(f.Error, lambda: execution.execute_group(*args, request), code)
    if recovery_unavailable:
        require(connections >= 4, "recovery and its supplemental audit did not both hit unavailable connections")


def resolve_in_registration_gap(args, request, observer):
    """A different connection resolves the pending attempt before the writer enters."""
    site, actor = frappe.local.site, frappe.session.user
    settings = dict(frappe.conf[item.SETTINGS])
    ready, release = Event(), Event()
    stage = execution._stage

    def staged(*args, **kwargs):
        ready.set()
        require(release.wait(120), "recovery never completed")
        return stage(*args, **kwargs)

    def execute():
        with session(site, actor, args[0]):
            frappe.conf[item.SETTINGS] = settings
            denied(f.Error, lambda: execution.execute_group(*args, request), "OPENING_ATTEMPT_INACTIVE")

    with patch.object(execution, "_stage", staged), ThreadPoolExecutor(1) as pool:
        writer = pool.submit(execute)
        try:
            require(ready.wait(120), "attempt was not durably registered")
            frappe.set_user(observer)
            denied(f.Error, lambda: execution.execute_group(*args, _id()), "OPENING_COMMIT_RECOVERY_REQUIRED")
            result = execution.recover_group(*args, _id())
            require(result["group_status"] == "NOT_COMMITTED" and result["can_execute"]
                    and result["attempts"][-1]["confirmed_by"] == observer, str(result))
        finally:
            frappe.set_user(actor)
            release.set()
        writer.result(timeout=240)


def recover_during_stock_transaction(args, request, observer):
    """The recovery connection waits for the real stock transaction to finish."""
    site, actor = frappe.local.site, frappe.session.user
    settings = dict(frappe.conf[item.SETTINGS])
    ready, release, observing, observed = Event(), Event(), Event(), Event()
    commit = execution.kernel._commit

    def interrupted(db):
        if frappe.session.user == actor and not ready.is_set():
            # The first commit is registration; the second belongs to the stock transaction.
            if getattr(db, "hp_probe_stock", False):
                ready.set()
                require(release.wait(120), "race never released the writer")
                raise OSError("synthetic COMMIT failure before sending COMMIT")
        commit(db)

    stage = execution._stage

    def staged(db, *args, **kwargs):
        result = stage(db, *args, **kwargs)
        db.hp_probe_stock = True
        return result

    def execute():
        with session(site, actor, args[0]):
            frappe.conf[item.SETTINGS] = settings
            denied(f.Error, lambda: execution.execute_group(*args, request), "OPENING_COMMIT_ROLLED_BACK")

    lock = signoff.lock_stock_writes

    def acquire(company):
        if frappe.session.user == observer:
            observing.set()
        lock(company)

    def recover():
        with session(site, observer, args[0]):
            frappe.conf[item.SETTINGS] = settings
            result = execution.recover_group(*args, _id())
            observed.set()
            return result

    with (
        patch.object(execution, "_stage", staged),
        patch.object(execution.kernel, "_commit", interrupted),
        patch.object(signoff, "lock_stock_writes", acquire),
        ThreadPoolExecutor(2) as pool,
    ):
        writer = pool.submit(execute)
        try:
            require(ready.wait(180), "stock transaction never reached COMMIT")
            reader = pool.submit(recover)
            require(observing.wait(20) and not observed.wait(1), "recovery bypassed the stock transaction lock")
        finally:
            release.set()
        result = reader.result(timeout=240)
        writer.result(timeout=240)
    require(result["group_status"] == "NOT_COMMITTED" and result["can_execute"]
            and result["attempts"][-1]["status"] == "ROLLED_BACK", str(result))
