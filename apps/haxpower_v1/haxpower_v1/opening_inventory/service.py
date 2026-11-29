"""Authorized backend workflow for opening counts and immutable handoff."""

from collections import defaultdict
from contextlib import contextmanager
from hashlib import sha256
import json
from uuid import uuid4

import frappe
from frappe.utils import now_datetime

from ..access import policy
from ..adapters.erpnext import warehouse as native
from ..inventory.batch.dto import BatchError
from ..inventory.guard import lock_stock_writes
from ..inventory.operations.dto import StockError
from ..inventory.operations.transaction import connection
from ..migration.formats import SOURCE_KEY, digest
from ..migration.xlsx import MAX_FILES, MAX_FILE
from ..warehouse.persistence import LOCATION
from . import formats as f, review, store
from .targets import COUNT, FREEZE, OP, PREPARE, REVIEW, Targets, authorize, authorize_all, authorize_scope, warehouse

RAW_OPERATIONS = {PREPARE, REVIEW, FREEZE}
INACTIVE = "OPENING_VERSION_INACTIVE"
FILE_DAMAGE = "OPENING_EVIDENCE_DAMAGED"


def _actor():
    return {"actor": policy.active_actor(), "at": now_datetime().isoformat()}


def _request(task, request_id, action, payload):
    key = policy._record_id(request_id)
    return (digest([task, key])[:32], digest([action, payload]))


def _uploads(uploads, maximum=MAX_FILES):
    f.require(isinstance(uploads, (tuple, list)) and 0 < len(uploads) <= maximum, "WORKBOOK_COUNT")
    for upload in uploads:
        f.require(isinstance(upload, (tuple, list)) and len(upload) == 2 and isinstance(upload[0], str)
                  and type(upload[1]) is bytes and 0 < len(upload[1]) <= MAX_FILE, "WORKBOOK_FILE_LIMIT")
    return [(name, content) for name, content in uploads]


def _checksums(uploads):
    return [(name, sha256(content).hexdigest()) for name, content in uploads]


def _version(task, identity):
    row = store.record(store.VERSION, policy._record_id(identity))
    if row.task_id != task:
        policy.deny()
    data = store.open_seal(row)
    f.require(data["task"] == task, FILE_DAMAGE)
    return data


def _access(data, operation, *, raw=False, locked=False):
    grants = authorize(operation, locked=locked)
    authorize_scope(data, locked=locked)
    if raw:
        if not grants.intersection(RAW_OPERATIONS):
            policy.deny()
        if data["source_company"]:
            authorize_all(data, locked=locked)
    return grants


def _receipt(data):
    return {field: data[field] for field in ("task", "id", "state", "sequence")}


def _append(data, task, request, state, *, parent):
    key, checksum = request
    data.update(id=key, parent=parent, request=checksum, state=state, last_actor=_actor(),
                sequence=data.get("sequence", 0) + 1)
    store.seal(store.VERSION, key, data, task_id=task)
    frappe.db.set_value(store.TASK, task, "current_version", key)
    return _receipt(data)


def _replay(task, key, checksum, operation, *, raw):
    if not frappe.db.exists(store.VERSION, key):
        return None
    prior = _version(task, key)
    _access(prior, operation, raw=raw, locked=True)
    f.require(prior["request"] == checksum and prior["last_actor"]["actor"] == policy.active_actor(),
              "OPENING_REQUEST_CONFLICT")
    return _receipt(prior)


@contextmanager
def _change(task, expected, request_id, action, payload, operation, states, *, raw=False, check_targets=False):
    with store.transaction() as pending:
        authorize(operation, locked=True)
        task = policy._record_id(task)
        header = store.record(store.TASK, task, lock=True)
        anchor = store.open_seal(header)
        _access(anchor, operation, raw=raw, locked=True)
        data = _version(task, header.current_version)
        f.require(all(data[key] == anchor[key] for key in ("company", "locations", "source_company", "mode")),
                  FILE_DAMAGE)
        request = _request(task, request_id, action, [expected, payload])
        replay = _replay(task, *request, operation, raw=raw)
        if replay:
            yield None, None, None, replay
            return
        f.require(data["id"] == expected and data["state"] in states, INACTIVE)
        if check_targets:
            lock_stock_writes(data["company"])
        yield data, request, pending, None


def create(request_id, company, locations, mode, *, dataset=None, source_company=None):
    """Open an explicitly scoped task. A legacy task is restricted to one source company."""
    authorize(PREPARE)
    f.require(isinstance(company, str) and 0 < len(company) <= 140 and mode in f.MODES
              and isinstance(locations, (tuple, list)) and 0 < len(locations) <= 500
              and all(isinstance(location, str) for location in locations)
              and len(set(locations)) == len(locations), "OPENING_SCOPE")
    f.require((dataset is None and source_company is None) or (
        isinstance(dataset, str) and SOURCE_KEY.fullmatch(dataset) and isinstance(source_company, str)
        and 0 < len(source_company) <= 140 and source_company == source_company.strip()
    ), "OPENING_SOURCE_NAMESPACE")
    task = policy._record_id(request_id)
    request = _request(task, request_id, "create", [company, sorted(locations), mode, dataset, source_company])
    with store.transaction():
        authorize(PREPARE, locked=True)
        scope = policy._scope(company=company, locked=True)
        if not scope or source_company and scope.mode != policy.Mode.ALL:
            policy.deny()
        if frappe.db.exists(store.TASK, task):
            header = store.record(store.TASK, task, lock=True)
            current = _version(task, header.current_version)
            _access(current, PREPARE, raw=True, locked=True)
            replay = _replay(task, *request, PREPARE, raw=True)
            f.require(replay, FILE_DAMAGE)
            return replay
        if not native._company(company, locked=True):
            policy.deny()
        resolved = policy.lock_execution_locations(company, locations)
        data = dict(task=task, company=company, mode=mode, dataset=dataset, source_company=source_company,
                    locations={key: row.warehouse for key, row in resolved.items()}, prepared=_actor(),
                    scope_kind="EXPLICIT_LOCATIONS",
                    sources={}, files=[], counts={}, dispositions={}, expected={}, coverage={},
                    uploads={}, review=None, frozen=None, field_confirmation=None)
        store.seal(store.TASK, task, dict(id=task, company=company, mode=mode, source_company=source_company,
                                         locations=data["locations"]))
        return _append(data, task, request, "DRAFT", parent=None)


def ingest_legacy(task, version, request_id, uploads, *, adapter=f.LEGACY):
    authorize(PREPARE)
    f.require(adapter == f.LEGACY, "OPENING_ADAPTER_VERSION")
    supplied = _uploads(uploads)
    with _change(task, version, request_id, "ingest", [adapter, _checksums(supplied)], PREPARE,
                 {"DRAFT", "PARSED"}, raw=True, check_targets=True) as (data, request, pending, replay):
        if replay:
            return replay
        f.require(data["source_company"], "OPENING_SOURCE_NAMESPACE")
        files = [(uuid4().hex, name, content) for name, content in supplied]
        parsed = f.legacy(files)
        f.require(all(f.source_id(row, "company_id") in (None, data["source_company"])
                      for rows in parsed.values() for row in rows.values()), "OPENING_CROSS_COMPANY_SOURCE")
        _bind_company(data)
        data["files"] = [item for item in data["files"] if item["purpose"] == "count"] + [store.save_file(pending, task, key, name, "legacy",
                                       lambda stream: stream.write(content)) for key, name, content in files]
        data.update(sources=parsed, dispositions={}, field_confirmation=None)
        return _append(data, task, request, "PARSED", parent=version)


def _binding_key(data, kind, identity):
    return digest(["legacy-material", data["dataset"], data["source_company"], kind, identity])


def _binding(data, kind, identity):
    key = _binding_key(data, kind, identity)
    if not frappe.db.exists(store.BINDING, key):
        return None
    binding = store.open_seal(store.record(store.BINDING, key))
    f.require((binding["dataset"], binding["source_company"], binding["kind"], binding["source_id"])
              == (data["dataset"], data["source_company"], kind, identity), FILE_DAMAGE)
    f.require(binding["company"] == data["company"], "OPENING_COMPANY_MAPPING_CONFLICT")
    return binding


def _bindings(data):
    result = {}
    for kind in (f.WAREHOUSE, f.AREA):
        for company, identity in review.index(data, kind):
            if company != data["source_company"]:
                continue
            binding = _binding(data, kind, identity)
            if binding:
                result[(kind, identity)] = binding
    return result


def _bind_company(data):
    identity = [data["dataset"], data["source_company"]]
    key = digest(["legacy-material", *identity, "company"])
    if frappe.db.exists(store.BINDING, key):
        company = store.open_seal(store.record(store.BINDING, key))
        f.require(company["source"] == identity and company["company"] == data["company"],
                  "OPENING_COMPANY_MAPPING_CONFLICT")
    else:
        store.seal(store.BINDING, key, dict(id=key, source=identity, company=data["company"], **_actor()))


def bind_positions(task, version, request_id, mappings):
    """Bind source positions using uniquely identified rows from the uploaded files."""
    with _change(task, version, request_id, "bind", mappings, REVIEW, {"PARSED"}, raw=True,
                 check_targets=True) as (data, request, _, replay):
        if replay:
            return replay
        f.require(isinstance(mappings, list) and 0 < len(mappings) <= 500, "OPENING_POSITION_MAPPING")
        _verify_files(data)
        _bind_company(data)
        targets = Targets(data["company"], data["locations"], locked=True)
        for kind in (f.WAREHOUSE, f.AREA):
            source = review.index(data, kind)
            for entry in mappings:
                required = {"kind", "source_id", "target", "reason"}
                f.require(isinstance(entry, dict) and required <= entry.keys() <= required | {"expected"}
                          and entry["kind"] in (f.WAREHOUSE, f.AREA), "OPENING_POSITION_MAPPING")
                if entry["kind"] != kind:
                    continue
                identity = entry["source_id"]
                f.require(isinstance(identity, str) and (data["source_company"], identity) in source,
                          "OPENING_POSITION_SOURCE_MISSING")
                row = source[(data["source_company"], identity)]
                target = policy._record_id(entry["target"])
                if kind == f.WAREHOUSE:
                    parent = warehouse(target, data["company"], locked=True)
                else:
                    _, parent = targets.location(target)
                    mapped = _binding(data, f.WAREHOUSE, f.source_id(row, "warehouse_id"))
                    f.require(mapped and mapped["target"] == parent.name, "OPENING_POSITION_PARENT_CONFLICT")
                note = review.reason(entry["reason"])
                key = _binding_key(data, kind, identity)
                prior = _binding(data, kind, identity)
                if prior and (prior["target"], prior["warehouse"]) == (target, parent.name):
                    continue
                f.require(entry.get("expected") == (digest(prior) if prior else None),
                          "OPENING_POSITION_ALREADY_BOUND")
                binding = dict(id=key, dataset=data["dataset"], company=data["company"],
                               source_company=data["source_company"], source_id=identity, kind=kind,
                               target=target, warehouse=parent.name, raw=row, task=task, source_version=version,
                               reason=note, **_actor())
                if prior:
                    archive = digest(["opening-binding-revision", digest(prior)])
                    preserved = dict(prior, id=archive, original_id=key)
                    store.seal(store.BINDING, archive, preserved)
                    binding["previous"] = archive
                    frappe.db.set_value(store.BINDING, key, dict(evidence=store.pack(binding), checksum=digest(binding)))
                else:
                    store.seal(store.BINDING, key, binding)
        return _append(data, task, request, "PARSED", parent=version)


def review_sources(task, version, request_id, dispositions, *, batch_field_reason=None):
    """Record batch-field provenance and explicit per-source review decisions."""
    with _change(task, version, request_id, "sources", [dispositions, batch_field_reason], REVIEW,
                 {"PARSED"}, raw=True, check_targets=True) as (data, request, _, replay):
        if replay:
            return replay
        _verify_files(data)
        if batch_field_reason is not None:
            data["field_confirmation"] = dict(field="product_no", adapter=f.LEGACY,
                                              reason=review.reason(batch_field_reason), **_actor())
        targets = Targets(data["company"], data["locations"], locked=True)
        preview = review.candidates(data, targets, _bindings(data))
        data["dispositions"].update(review.normalize_dispositions(dispositions, preview, _actor()))
        return _append(data, task, request, "PARSED", parent=version)


def start_count(task, version, request_id, scope_reason):
    with _change(task, version, request_id, "start", scope_reason, PREPARE, {"DRAFT", "PARSED"}, raw=True,
                 check_targets=True) as (data, request, _, replay):
        if replay:
            return replay
        _verify_files(data)
        if data["source_company"]:
            f.require(data["state"] == "PARSED" and data["field_confirmation"], "OPENING_BATCH_FIELD_UNCONFIRMED")
        targets = Targets(data["company"], data["locations"], locked=True)
        references = review.references(data, targets, _bindings(data))
        for key, group in references.items():
            if key not in data["expected"]:
                row_key = digest([task, key])[:32]
                data["expected"][key] = row_key
                data["counts"].setdefault(row_key, dict(bucket=group["bucket"], expected_bucket=key,
                                                        actual=None, counter=None, counted_at=None, note=None))
        data["scope_confirmation"] = dict(reason=review.reason(scope_reason), **_actor())
        return _append(data, task, request, "COUNTING", parent=version)


def upload_count(task, version, request_id, name, content):
    authorize(COUNT)
    supplied = _uploads([(name, content)], maximum=1)
    checksums = _checksums(supplied)
    with _change(task, version, request_id, "count", checksums, COUNT, {"COUNTING"},
                 check_targets=True) as (data, request, pending, replay):
        if replay:
            return replay
        file_id = uuid4().hex
        rows = f.count((file_id, name, content), task, data["mode"])
        f.require(rows and len(data["uploads"]) < 100, "OPENING_COUNT_UPLOAD_LIMIT")
        targets = Targets(data["company"], data["locations"], locked=True)
        seen = set()
        for source, row in rows.items():
            supplied_key = f.text(row, "row_key")
            f.require(supplied_key or row["cells"]["row_key"]["kind"] == "blank", "OPENING_COUNT_ROW_KEY")
            if supplied_key:
                existing = data["counts"].get(supplied_key)
                f.require(existing, "OPENING_COUNT_ROW_KEY")
                key = supplied_key
            else:
                # The same file/row re-upload updates its own discovery, even under a new request.
                key = digest([task, checksums[0][1], row["number"]])[:32]
                existing = data["counts"].get(key)
            f.require(key not in seen, "OPENING_COUNT_DUPLICATE_ROW")
            seen.add(key)
            line = review.count_input(row, targets)
            expected = None
            if existing:
                expected = existing["expected_bucket"] or existing["bucket"]["key"]
            data["counts"][key] = dict(line, expected_bucket=expected, upload=source, uploaded=_actor())
        f.require(len(data["counts"]) <= f.MAX_ROWS, "OPENING_ROW_LIMIT")
        f.require(sum(len(json.dumps(item, ensure_ascii=True)) for item in data["uploads"].values())
                  + len(json.dumps(rows, ensure_ascii=True)) <= f.MAX_EVIDENCE_CHARS * 2,
                  "OPENING_COUNT_UPLOAD_LIMIT")
        data["uploads"][file_id] = rows
        data["files"].append(store.save_file(pending, task, file_id, name, "count", lambda stream: stream.write(content)))
        return _append(data, task, request, "COUNTING", parent=version)


def submit(task, version, request_id, coverage):
    """Record full physical coverage of the immutable location scope."""
    with _change(task, version, request_id, "submit", coverage, COUNT, {"COUNTING"}) as (data, request, _, replay):
        if replay:
            return replay
        f.require(isinstance(coverage, dict) and coverage.keys() == data["locations"].keys(),
                  "OPENING_COVERAGE_REQUIRED")
        data["coverage"] = {key: dict(reason=review.reason(note), **_actor()) for key, note in coverage.items()}
        return _append(data, task, request, "PENDING_REVIEW", parent=version)


def _verify_files(data):
    legacy = []
    count_ids = set()
    try:
        for expected in data["files"]:
            item = store.file(data["task"], expected["id"], expected=expected)
            supplied = (item["id"], item["name"], store.read_file(item))
            if item["purpose"] == "legacy":
                legacy.append(supplied)
            elif item["purpose"] == "count":
                count_ids.add(item["id"])
                f.require(data["uploads"].get(item["id"]) == f.count(supplied, data["task"], data["mode"]),
                          FILE_DAMAGE)
        f.require((f.legacy(legacy) if legacy else {}) == data["sources"]
                  and count_ids == data["uploads"].keys(), FILE_DAMAGE)
    except (f.Error, StockError, frappe.PermissionError, FileNotFoundError):
        raise f.Error(FILE_DAMAGE) from None


def _assemble(data, row_choices, bucket_choices):
    targets = Targets(data["company"], data["locations"], locked=True)
    for location in sorted(data["locations"]):
        targets.location(location)
    bindings = _bindings(data)
    reference = review.references(data, targets, bindings)
    groups, excluded = review.reconciliation(data, targets, reference, row_choices, bucket_choices)
    dependencies = dict(targets.dependencies(), bindings={entry["id"]: entry for entry in bindings.values()})
    return groups, excluded, dependencies


def approve(task, version, request_id, *, rows, buckets, scope_reason, transit):
    with _change(task, version, request_id, "approve", [rows, buckets, scope_reason, transit], REVIEW,
                 {"PENDING_REVIEW"}, raw=True, check_targets=True) as (data, request, _, replay):
        if replay:
            return replay
        _verify_files(data)
        f.require(isinstance(transit, dict) and set(transit) == {"state", "reason"}
                  and transit["state"] in {"NONE", "EXCLUDED_WITH_HANDOFF"}, "OPENING_TRANSIT_REVIEW")
        f.require(transit["state"] == "EXCLUDED_WITH_HANDOFF" or all(
            row["action"] != "TRANSIT" for row in data["dispositions"].values()), "OPENING_TRANSIT_REVIEW")
        groups, excluded, dependencies = _assemble(data, rows, buckets)
        data["review"] = dict(rows=rows, choices=buckets, groups=groups, excluded=excluded,
                              dependencies=dependencies, scope_reason=review.reason(scope_reason),
                              transit=dict(state=transit["state"], reason=review.reason(transit["reason"])),
                              version=version, **_actor())
        return _append(data, task, request, "APPROVED", parent=version)


def _review_current(data):
    approved = data["review"]
    try:
        groups, excluded, dependencies = _assemble(data, approved["rows"], approved["choices"])
    except (f.Error, BatchError, StockError, frappe.ValidationError):
        return False
    def identities(buckets):
        return {key: (value["result"], [source["row"] for source in value["sources"]],
                      [(row["row_key"], row["actual"]) for row in value["physical"]])
                for key, value in buckets.items()}
    return (dependencies == approved["dependencies"] and excluded == approved["excluded"]
            and identities(groups) == identities(approved["groups"]))


def freeze(task, version, request_id):
    with _change(task, version, request_id, "freeze", None, FREEZE, {"APPROVED"}, raw=True,
                 check_targets=True) as (data, request, _, replay):
        if replay:
            return replay
        _verify_files(data)
        f.require(_review_current(data), "OPENING_DEPENDENCIES_CHANGED")
        data["frozen"] = dict(approved_version=version, **_actor())
        return _append(data, task, request, "FROZEN", parent=version)


def revise(task, version, request_id, reason, *, sources=False):
    f.require(type(sources) is bool, "OPENING_REVISION_MODE")
    with _change(task, version, request_id, "revise", [sources, reason], REVIEW,
                 {"COUNTING", "PENDING_REVIEW", "APPROVED", "FROZEN"}, raw=True) as (
                     data, request, _, replay):
        if replay:
            return replay
        if sources:
            f.require(data["source_company"], "OPENING_SOURCE_NAMESPACE")
            data.update(expected={}, counts={})
        data.update(review=None, frozen=None, coverage={}, revision=dict(reason=review.reason(reason), **_actor()))
        return _append(data, task, request, "PARSED" if sources else "COUNTING", parent=version)


def _anchor(task):
    row = store.record(store.TASK, task)
    return row, store.open_seal(row)


def _read(task, version, operation=None, *, raw=False):
    authorize(operation)
    task = policy._record_id(task)
    header, anchor = _anchor(task)
    _access(anchor, operation, raw=raw)
    data = _version(task, version or header.current_version)
    f.require(all(data[key] == anchor[key] for key in ("company", "locations", "source_company", "mode")),
              FILE_DAMAGE)
    return header, data


def _references(data):
    targets = Targets(data["company"], data["locations"])
    return review.references(data, targets, _bindings(data))


def inspect_sources(task, version=None, *, offset=0, limit=100):
    with connection(snapshot=True):
        _, data = _read(task, version, raw=True)
        targets = Targets(data["company"], data["locations"])
        bindings = _bindings(data)
        rows = review.candidates(data, targets, bindings)
        return dict(_receipt(data), total=len(rows), entries=_page(rows, offset, limit),
                    bindings=[dict(entry, checksum=digest(entry)) for entry in bindings.values()],
                    field_confirmation=data["field_confirmation"],
                    files=[item for item in data["files"] if item["purpose"] == "legacy"])


def source_rows(task, version, sheet, *, offset=0, limit=100):
    with connection(snapshot=True):
        _, data = _read(task, version, raw=True)
        return _page(data["sources"].get(sheet, {}), offset, limit)


def _page(rows, offset, limit):
    f.require(type(offset) is int and type(limit) is int and offset >= 0 and 1 <= limit <= 100,
              "OPENING_PAGE")
    keys = sorted(rows)[offset:offset + limit]
    return {key: rows[key] for key in keys}


def count_view(task, version=None, *, offset=0, limit=100):
    """Return the physical count projection with no historical source fields."""
    with connection(snapshot=True):
        _, data = _read(task, version, COUNT)
        rows = _page(data["counts"], offset, limit)
        return dict(_receipt(data), mode=data["mode"], locations=data["locations"], total=len(data["counts"]),
                    entries={key: {field: item[field] for field in ("bucket", "actual", "counter", "counted_at", "note")}
                             for key, item in rows.items()})


def _difference_preview(data):
    reference = _references(data)
    physical = defaultdict(list)
    for key, row in data["counts"].items():
        physical[row["bucket"]["key"]].append(dict(row, row_key=key))
    result = {}
    for key in reference.keys() | physical.keys():
        group = reference.get(key)
        lines = physical[key]
        complete = bool(lines) and all(line["actual"] is not None for line in lines)
        difference = review.comparable_group(group, lines) if complete else None
        result[key] = dict(bucket=group["bucket"] if group else lines[0]["bucket"],
                           sources=group["sources"] if group else [], physical=lines,
                           old_reference=group["old_reference"] if group else None, result=difference)
    return result


def inspect_review(task, version=None, *, offset=0, limit=100):
    with connection(snapshot=True):
        _, data = _read(task, version, REVIEW, raw=True)
        groups = _difference_preview(data)
        return dict(_receipt(data), total=len(groups), entries=_page(groups, offset, limit),
                    coverage=data["coverage"], files=[item for item in data["files"] if item["purpose"] == "count"])


def _template_rows(data, *, product):
    from ..catalog import read as products

    references = _references(data) if data["mode"] == "OPEN" else {}
    projection = {}
    if product:
        for row in products.by_ids({line["bucket"]["sku"] for line in data["counts"].values()},
                                   include_specification=True).values():
            projection[row["id"]] = row["specification"]["attributes"]
    for key, line in sorted(data["counts"].items()):
        bucket = line["bucket"]
        attrs = projection.get(bucket["sku"])
        row = dict(row_key=key, sku_code=bucket["sku_code"], product=bucket["product"], brand=bucket["brand"],
                   attributes=json.dumps(attrs, ensure_ascii=False, default=str) if attrs else None,
                   warehouse=bucket["warehouse_name"], location_id=bucket["location"], location=bucket["location_name"],
                   batch_type=bucket["batch"]["mode"], batch_no=bucket["batch"].get("batchNo"), unit=bucket["unit"],
                   actual=line["actual"], counter=line["counter"], counted_at=line["counted_at"], note=line["note"])
        if reference := references.get(bucket["key"]):
            row["old_reference"] = reference["old_reference"]
            codes = {source["source"]["legacy_sku_code"] for source in reference["sources"]}
            if len(codes) == 1:
                row["legacy_sku_code"] = next(iter(codes))
        yield row


def _export_permission(data, purpose, product, *, locked=False):
    operation = COUNT if purpose in {"blind", "open"} else REVIEW
    grants = _access(data, operation, raw=purpose == "report", locked=locked)
    if OP.EXPORT not in grants or product and OP.PRODUCT_READ not in grants:
        policy.deny()
    if purpose == "open" and OP.OPENING_OPEN_BOOK not in grants:
        policy.deny()
    if purpose == "open" and data["source_company"]:
        authorize_all(data, locked=locked)


def export_template(task, version, *, product=False):
    f.require(type(product) is bool, "OPENING_TEMPLATE_PROJECTION")
    with store.transaction() as pending:
        authorize(COUNT, locked=True)
        _, data = _read(task, version, COUNT)
        f.require(data["state"] in {"COUNTING", "PENDING_REVIEW", "APPROVED", "FROZEN"}, INACTIVE)
        purpose = data["mode"].lower()
        _export_permission(data, purpose, product, locked=True)
        return store.save_file(pending, task, uuid4().hex, f"opening-{purpose}.xlsx", purpose,
                               lambda stream: f.write_count(stream, task, data["mode"], _template_rows(data, product=product)),
                               version=data["id"], product=product)


def export_report(task, version):
    from ..migration import xlsx

    with store.transaction() as pending:
        authorize(REVIEW, locked=True)
        _, data = _read(task, version, REVIEW, raw=True)
        _export_permission(data, "report", False, locked=True)
        f.require(data["review"], "OPENING_REVIEW_REQUIRED")
        _verify_files(data)
        headers = ("bucket", "sku", "warehouse", "location", "batch_type", "batch_no", "unit",
                   "old_reference", "actual", "difference", "comparison", "reason")
        lines = [headers]
        for key, group in sorted(data["review"]["groups"].items()):
            bucket, result = group["bucket"], group["result"]
            lines.append((key, bucket["sku_code"], bucket["warehouse_name"], bucket["location_name"],
                          bucket["batch"]["mode"], bucket["batch"].get("batchNo"), bucket["unit"],
                          result["reference"], result["actual"], result["difference"], result["comparison"],
                          group["decision"].get("difference")))
        disposed = [("source", "disposition", "reason", "reviewer", "time")]
        disposed.extend((key, item["action"], item["reason"], item["actor"], item["at"])
                        for key, item in sorted(data["dispositions"].items()))
        return store.save_file(pending, task, uuid4().hex, "opening-review.xlsx", "report",
                               lambda stream: xlsx.write(stream, {"Reconciliation": lines, "Sources": disposed}),
                               version=data["id"])


def download(task, file_id):
    with connection(snapshot=True):
        _, data = _read(task, None)
        item = store.file(task, policy._record_id(file_id))
        purpose = item["purpose"]
        if purpose in {"legacy", "count"}:
            _access(data, REVIEW if purpose == "count" else None, raw=True)
        else:
            _, evidence = _read(task, item["version"])
            _export_permission(evidence, purpose, item["product"])
        return item["name"], store.read_file(item)


def verify_frozen(task, version):
    """Return an eligible manifest only for the current intact frozen revision."""
    with connection(read_committed=True):
        authorize(FREEZE, locked=True)
        task = policy._record_id(task)
        header = store.record(store.TASK, task, lock=True)
        anchor = store.open_seal(header)
        _access(anchor, FREEZE, raw=True, locked=True)
        try:
            data = _version(task, version)
        except f.Error:
            return {"status": "EVIDENCE_DAMAGED"}
        if data["state"] != "FROZEN":
            return {"status": "NOT_FROZEN"}
        try:
            _verify_files(data)
            approved = _version(task, data["frozen"]["approved_version"])
            f.require(approved["id"] == data["parent"] and approved["state"] == "APPROVED"
                      and approved["review"] == data["review"]
                      and all(approved[key] == data[key] for key in (
                          "company", "locations", "files", "sources", "dispositions", "coverage", "counts",
                      )), FILE_DAMAGE)
        except (f.Error, KeyError, frappe.PermissionError):
            return {"status": "EVIDENCE_DAMAGED"}
        if header.current_version != version:
            return {"status": "SUPERSEDED"}
        lock_stock_writes()
        if not _review_current(data):
            return {"status": "DEPENDENCIES_CHANGED"}
        return {"status": "VALID", "digest": digest(data), "manifest": data}
