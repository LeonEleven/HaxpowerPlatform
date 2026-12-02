"""Persistent coordination for composite DEMO commands.

The draft and count checkpoints commit with the respective business changes.
Final results continue to come from the formal submission services.
"""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict
import json

import frappe
from frappe.utils import now_datetime


TABLE = "HP V1 Demo Request"
FIELDS = {"draft", "recorded"}
_checkpoint = ContextVar("hp_v1_demo_checkpoint", default=None)


def open_request(action, key, payload):
    from . import demo, policy
    from ..catalog.validation import KEY
    from ..inventory.guard import lock_stock_writes
    from ..inventory.operations.dto import StockError
    from ..inventory.operations.transaction import connection
    from ..migration.formats import digest

    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise StockError("STOCK_INVALID_REQUEST_KEY")
    with connection(read_committed=True) as db:
        lock_stock_writes(demo.COMPANY)
        generation = demo.ready_generation()
        actor = policy.active_actor(locked=True)
        identity = digest([generation, actor, demo.COMPANY, action, key])
        fingerprint = digest(payload)
        record = db.get_value(TABLE, identity, ("payload_digest", "draft", "recorded"),
                              as_dict=True, for_update=True)
        if record:
            if record.payload_digest != fingerprint:
                raise StockError("DEMO_REQUEST_CONTENT_CONFLICT")
            return identity, {field: json.loads(record[field]) for field in FIELDS if record[field]}
        now = now_datetime()
        db.sql(f"""INSERT INTO `tab{TABLE}` (name, owner, modified_by, creation, modified, payload_digest)
                   VALUES (%s, %s, %s, %s, %s, %s)""", (identity, actor, actor, now, now, fingerprint))
        db.sql("COMMIT")
    return identity, {}


@contextmanager
def save_with_operation(identity, field):
    if field not in FIELDS or _checkpoint.get() is not None:
        raise ValueError("invalid DEMO checkpoint scope")
    token = _checkpoint.set((identity, field, frappe.session.user))
    try:
        yield
    finally:
        _checkpoint.reset(token)


def capture(company, field, value):
    """Called under the business guard on the connection about to commit."""
    active = _checkpoint.get()
    if active is None:
        return
    from . import demo, policy
    from ..inventory.operations.persistence import _assert_updated

    identity, expected, actor = active
    if company != demo.COMPANY or field != expected or actor != frappe.session.user:
        policy.deny()
    demo.ready_generation()
    content = json.dumps(asdict(value), sort_keys=True, default=str)
    frappe.db.sql(f"""UPDATE `tab{TABLE}` SET `{expected}`=%s, modified=%s
                      WHERE name=%s AND owner=%s AND `{expected}` IS NULL""",
                  (content, now_datetime(), identity, actor))
    _assert_updated("DEMO_REQUEST_CHECKPOINT_CHANGED")
