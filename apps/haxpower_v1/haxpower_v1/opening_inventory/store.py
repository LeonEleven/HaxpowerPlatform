"""Private append-only workflow revisions, files and source bindings."""

from contextlib import contextmanager
from contextvars import ContextVar

import frappe
from frappe.model.document import Document

from ..access import policy
from ..migration.formats import digest
from ..migration.store import DecodeError, pack, quiet, record, unpack
from ..reporting import private_files
from ..inventory.operations.transaction import connection
from .formats import Error

TASK = "HP V1 Opening Task"
VERSION = "HP V1 Opening Version"
FILE = "HP V1 Opening File"
BINDING = "HP V1 Opening Binding"
AREA = private_files.Area.OPENING
_writing = ContextVar("hp_v1_opening_write", default=False)


class OpeningDocument(Document):
    def validate(self):
        if not _writing.get() or not self.is_new():
            policy.deny()

    def before_change(self):
        policy.deny()

    def on_trash(self):
        policy.deny()

    def before_rename(self, old, new, merge=False):
        policy.deny()

    def notify_update(self):
        pass


def insert(table, key, **values):
    token = _writing.set(True)
    try:
        return frappe.get_doc(doctype=table, **values).insert(ignore_permissions=True, set_name=key)
    finally:
        _writing.reset(token)


def seal(table, key, data, **indexed):
    return insert(table, key, evidence=pack(data), checksum=digest(data), **indexed)


def open_seal(row):
    try:
        data = unpack(row.evidence)
        if digest(data) == row.checksum and data["id"] == row.name:
            return data
    except (ValueError, KeyError, TypeError, OverflowError, DecodeError):
        pass
    raise Error("OPENING_EVIDENCE_DAMAGED")


@contextmanager
def transaction():
    files = []
    try:
        with connection(read_committed=True) as db, quiet():
            yield files
            db.commit()
    except Exception:
        for key in files:
            with connection(read_committed=True):
                if not frappe.db.exists(FILE, key):
                    private_files.filename(key, area=AREA).unlink(missing_ok=True)
        raise


def save_file(pending, task, key, name, purpose, writer, *, version=None, product_fields=(), workbook_version=None):
    pending.append(key)
    try:
        size, checksum = private_files.store(key, writer, area=AREA)
    except OSError:
        raise Error("OPENING_FILE_STORAGE") from None
    data = dict(id=key, task=task, name=name, purpose=purpose, size=size, sha256=checksum,
                version=version, product_fields=sorted(product_fields), workbook_version=workbook_version)
    seal(FILE, key, data, task_id=task)
    return data


def file(task, key, *, expected=None):
    row = record(FILE, key)
    if row.task_id != task:
        policy.deny()
    data = open_seal(row)
    if data["task"] != task or (expected is not None and expected != data):
        raise Error("OPENING_EVIDENCE_DAMAGED")
    return data


def read_file(data):
    return private_files.read(data["id"], data["size"], data["sha256"], area=AREA)
