"""Private, durable UAT transition journal."""

from contextlib import contextmanager
import fcntl
import os
from uuid import uuid4

import workspace as ws


PHASES = {
    "PLANNED", "QUIESCING", "BACKUP_VERIFIED", "SOURCE_SWITCHED", "MIGRATING",
    "VALIDATING", "COMMITTING", "VERSION_COMMITTED", "OPENING", "COMPLETED", "BLOCKED",
    "ROLLBACK_SAVING", "ROLLING_BACK", "ROLLED_BACK",
}
FIELDS = {
    "schema", "id", "phase", "intent", "completed", "source", "target", "binding",
    "environment", "evidence", "restore", "snapshot", "checkpoint", "previous",
    "failure", "active_since", "confirmation", "original", "displaced", "timing", "observed",
}


def identifier(value):
    ws.require(ws.hex_string(value, 32), "expected a full transition or plan ID")
    return value


def validate(record, identity):
    ws.require(isinstance(record, dict) and record.keys() == FIELDS and type(record["schema"]) is int
               and record["schema"] == 1 and record["id"] == identity and record["phase"] in PHASES,
               "unknown or invalid UAT transition record")
    return record


def fsync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Store:
    def __init__(self, directory, *, create=False):
        self.path = ws.canonical(directory)
        ws.private(directory.parent.lstat(), 0o700, directory=True)
        if create and not ws.present(directory):
            directory.mkdir(mode=0o700)
            fsync_directory(directory.parent)
        if ws.present(directory):
            ws.private(directory.lstat(), 0o700, directory=True)
        self.active = directory / "active.json"

    @contextmanager
    def lock(self):
        path = self.path / "transition.lock"
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        with os.fdopen(fd, "r+") as handle:
            ws.private(os.fstat(handle.fileno()), 0o600)
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield handle.fileno()

    def record(self, identity):
        path = self.path / f"{identifier(identity)}.json"
        return validate(ws.private_json(path), identity)

    def save(self, record):
        identity = identifier(record["id"])
        path = self.path / f"{identity}.json"
        if ws.present(path):
            self.record(identity)
        ws.save(path, validate(record, identity))

    def pointer(self):
        if not ws.present(self.active):
            return {"schema": 1, "pending": None, "latest": None}
        pointer = ws.private_json(self.active)
        ws.require(ws.keys(pointer, "schema", "pending", "latest") and type(pointer["schema"]) is int
                   and pointer["schema"] == 1, "unknown or invalid active UAT record")
        for field in ("pending", "latest"):
            if pointer[field] is not None:
                self.record(pointer[field])
        return pointer

    def point(self, *, pending, latest):
        ws.save(self.active, {"schema": 1, "pending": pending, "latest": latest})

    def new(self, **plan):
        record = dict.fromkeys(FIELDS)
        record.update(schema=1, id=uuid4().hex, phase="PLANNED", completed=[], **plan)
        self.save(record)
        return record

    def step(self, record, phase, *, intent=None, **updates):
        record.update(updates, phase=phase, intent=intent)
        if not intent and (not record["completed"] or record["completed"][-1] != phase):
            record["completed"].append(phase)
        self.save(record)
