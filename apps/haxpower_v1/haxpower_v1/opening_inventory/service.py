"""Authorized backend workflow for opening counts and immutable handoff."""

from collections import defaultdict
from contextlib import contextmanager
from hashlib import sha256
import json
from uuid import uuid4

import frappe
from frappe.utils import now_datetime

from ..access import policy
from ..inventory.batch.dto import BatchError
from ..inventory.guard import lock_stock_writes
from ..inventory.operations.dto import StockError
from ..inventory.operations.transaction import connection
from ..migration.formats import SOURCE_KEY, digest
from ..migration.xlsx import MAX_FILES, MAX_FILE
from ..warehouse.persistence import LOCATION
from . import coverage, formats as f, review, store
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
        lock_stock_writes()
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
        lock_stock_writes(company)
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
        resolved = policy.lock_execution_locations(company, locations)
        data = dict(task=task, company=company, mode=mode, dataset=dataset, source_company=source_company,
                    locations={key: row.warehouse for key, row in resolved.items()}, prepared=_actor(),
                    scope_kind="EXPLICIT_LOCATIONS",
                    sources={}, files=[], counts={}, dispositions={}, expected={}, coverage={},
                    uploads={}, source_coverage={}, review=None, frozen=None, field_confirmation=None)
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
        data.update(sources=parsed, dispositions={}, source_coverage={}, field_confirmation=None)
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
        data["source_coverage"] = {key: outcome for key, outcome in data.get("source_coverage", {}).items()
                                   if key not in dispositions}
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
        base, rows = f.read_count((file_id, name, content), task, data["mode"])
        if any(entry["purpose"] == "count" and entry["sha256"] == checksums[0][1] for entry in data["files"]):
            return _append(data, task, request, "COUNTING", parent=version)
        f.require(base == version, "OPENING_TEMPLATE_STALE")
        f.require(rows and len(data["uploads"]) < 100, "OPENING_COUNT_UPLOAD_LIMIT")
        targets = Targets(data["company"], data["locations"], locked=True)
        seen = set()
        for source, row in rows.items():
            supplied_key = f.text(row, "row_key")
            discovery = f.text(row, "discovery_key")
            f.require(all(row["cells"][field]["kind"] in {"text", "blank"}
                          for field in ("row_key", "discovery_key")), "OPENING_COUNT_ROW_KEY")
            if supplied_key:
                existing = data["counts"].get(supplied_key)
                f.require(existing and not discovery, "OPENING_COUNT_ROW_KEY")
                key = supplied_key
            else:
                f.require(discovery and len(discovery) == 32 and all(c in "0123456789abcdef" for c in discovery),
                          "OPENING_DISCOVERY_KEY_REQUIRED")
                key = digest([task, "discovery", discovery])[:32]
                f.require(key not in data["counts"], "OPENING_DISCOVERY_ALREADY_RECORDED")
                existing = None
            f.require(key not in seen, "OPENING_COUNT_DUPLICATE_ROW")
            seen.add(key)
            line = review.count_input(row, targets)
            expected = None
            if existing:
                expected = existing["expected_bucket"] or existing["bucket"]["key"]
            data["counts"][key] = dict(line, expected_bucket=expected, upload=source, uploaded=_actor(),
                                       discovery_key=discovery or (existing and existing.get("discovery_key")))
        f.require(len(data["counts"]) <= f.MAX_ROWS, "OPENING_ROW_LIMIT")
        f.require(sum(len(json.dumps(item, ensure_ascii=True)) for item in data["uploads"].values())
                  + len(json.dumps(rows, ensure_ascii=True)) <= f.MAX_EVIDENCE_CHARS * 2,
                  "OPENING_COUNT_UPLOAD_LIMIT")
        data["uploads"][file_id] = rows
        data["files"].append(store.save_file(
            pending, task, file_id, name, "count", lambda stream: stream.write(content),
            version=version, product_fields=f.count_product_fields(rows), workbook_version=f.COUNT,
        ))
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


def review_exclusions(task, version, request_id, outcomes):
    with _change(task, version, request_id, "exclusions", outcomes, REVIEW,
                 {"PENDING_REVIEW"}, raw=True) as (data, request, _, replay):
        if replay:
            return replay
        data.setdefault("source_coverage", {}).update(coverage.record(data, outcomes, _actor()))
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
                archived = "workbook_version" not in item
                base, rows = f.read_count(supplied, data["task"], data["mode"], archived_v1=archived)
                f.require(data["uploads"].get(item["id"]) == rows and (
                    archived or (item["workbook_version"] == f.COUNT and item["version"] == base
                                 and item["product_fields"] == f.count_product_fields(rows))
                ), FILE_DAMAGE)
        f.require((f.legacy(legacy) if legacy else {}) == data["sources"]
                  and count_ids == data["uploads"].keys(), FILE_DAMAGE)
    except (f.Error, StockError, frappe.PermissionError, FileNotFoundError):
        raise f.Error(FILE_DAMAGE) from None


def _assemble(data, row_choices, bucket_choices):
    targets = Targets(data["company"], data["locations"], locked=True)
    for location in sorted(data["locations"]):
        targets.location(location)
    bindings = _bindings(data)
    preview = review.candidates(data, targets, bindings)
    reference = review.references(data, targets, bindings, preview=preview)
    groups, excluded = review.reconciliation(data, targets, reference, row_choices, bucket_choices)
    physical = coverage.reconcile(data, targets, bindings, preview, groups)
    dependencies = dict(targets.dependencies(), bindings={entry["id"]: entry for entry in bindings.values()})
    return groups, excluded, dependencies, physical


def approve(task, version, request_id, *, rows, buckets, scope_reason, transit):
    with _change(task, version, request_id, "approve", [rows, buckets, scope_reason, transit], REVIEW,
                 {"PENDING_REVIEW"}, raw=True, check_targets=True) as (data, request, _, replay):
        if replay:
            return replay
        _verify_files(data)
        f.require(isinstance(transit, dict) and set(transit) == {"state", "reason"}
                  and transit["state"] in {"NONE", "EXCLUDED_WITH_HANDOFF"}, "OPENING_TRANSIT_REVIEW")
        groups, excluded, dependencies, physical = _assemble(data, rows, buckets)
        handoffs = sorted(key for key, outcome in physical.items() if outcome["outcome"] == "HANDOFF")
        f.require(bool(handoffs) == (transit["state"] == "EXCLUDED_WITH_HANDOFF"), "OPENING_TRANSIT_REVIEW")
        data["review"] = dict(rows=rows, choices=buckets, groups=groups, excluded=excluded,
                              dependencies=dependencies, scope_reason=review.reason(scope_reason),
                              source_coverage=physical, handoffs=handoffs,
                              template_product=_product_projection(data),
                              transit=dict(state=transit["state"], reason=review.reason(transit["reason"])),
                              version=version, **_actor())
        return _append(data, task, request, "APPROVED", parent=version)


def _review_current(data, *, execution=None):
    approved = data["review"]
    try:
        groups, excluded, dependencies, physical = _assemble(data, approved["rows"], approved["choices"])
    except (f.Error, BatchError, StockError, frappe.ValidationError):
        return False
    def identities(buckets):
        return {key: (value["result"], [source["row"] for source in value["sources"]],
                      [(row["row_key"], row["actual"]) for row in value["physical"]])
                for key, value in buckets.items()}
    if execution:
        dependencies = execution.original_dependencies(dependencies, approved["dependencies"])
    return (dependencies == approved["dependencies"] and excluded == approved["excluded"]
            and physical == approved.get("source_coverage")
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
            data.update(expected={}, counts={}, source_coverage={})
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
        entries = _page(rows, offset, limit)
        if OP.PRODUCT_READ not in policy.granted_operations():
            entries = {key: {field: value for field, value in row.items() if field not in f.PRODUCT_FIELDS}
                       for key, row in entries.items()}
        return dict(_receipt(data), total=len(rows), entries=entries,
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
                           old_reference=group["old_reference"] if group else None, result=difference,
                           suspected_duplicates=sorted(review.suspected_duplicates(lines)))
    return result


def inspect_review(task, version=None, *, offset=0, limit=100):
    with connection(snapshot=True):
        _, data = _read(task, version, REVIEW, raw=True)
        approved = data["review"]
        groups = approved["groups"] if approved else _difference_preview(data)
        entries = _page(groups, offset, limit)
        if OP.PRODUCT_READ not in policy.granted_operations():
            entries = _restrict_group_products(entries)
        return dict(_receipt(data), total=len(groups), entries=entries, coverage=data["coverage"],
                    source_coverage=approved["source_coverage"] if approved and "source_coverage" in approved
                    else data.get("source_coverage", {}),
                    files=[item for item in data["files"] if item["purpose"] == "count"])


def _restrict_group_products(groups):
    return {key: dict(group, sources=[
        dict(source, source={field: value for field, value in source["source"].items()
                             if field not in f.PRODUCT_FIELDS}) for source in group["sources"]
    ]) for key, group in groups.items()}


def _only(values):
    items = {value for value in values if value}
    return next(iter(items)) if len(items) == 1 else None


def _product_projection(data):
    from ..catalog import read as products

    return {row["id"]: dict(
        attributes=json.dumps(row["specification"]["attributes"], ensure_ascii=False, default=str)
        if row["specification"]["attributes"] else None,
        legacy_sku_code=_only(item["value"] for item in row["identifiers"]
                              if item["kind"] == "LEGACY" and item["source"] == "legacy-material"),
        legacy_spec_code=_only(item["value"] for item in row["specification"]["historical_identifiers"]
                               if item["source"] == "legacy-material"),
    ) for row in products.by_ids({line["bucket"]["sku"] for line in data["counts"].values()}, details=True).values()}


def _template_rows(data, *, product):
    approved = data["review"]
    references = {}
    if data["mode"] == "OPEN":
        if approved:
            references = {key: dict(group, old_reference=group["result"]["reference"])
                          for key, group in approved["groups"].items()}
        else:
            references = _references(data)
    projection = {}
    if product:
        if approved:
            f.require("template_product" in approved, "OPENING_HISTORICAL_PROJECTION_UNAVAILABLE")
            projection = approved["template_product"]
        else:
            projection = _product_projection(data)
    rows = {line["row_key"]: line for group in approved["groups"].values()
            for line in group["physical"]} if approved else data["counts"]
    for key, line in sorted(rows.items()):
        bucket = line["bucket"]
        row = dict(row_key=key, sku_code=bucket["sku_code"], product=bucket["product"], brand=bucket["brand"],
                   warehouse=bucket["warehouse_name"], location_id=bucket["location"], location=bucket["location_name"],
                   batch_type=bucket["batch"]["mode"], batch_no=bucket["batch"].get("batchNo"), unit=bucket["unit"],
                   actual=line["actual"], counter=line["counter"], counted_at=line["counted_at"], note=line["note"])
        row.update(projection.get(bucket["sku"], {}))
        if reference := references.get(bucket["key"]):
            row["old_reference"] = reference["old_reference"]
            if product:
                code = _only(source["source"]["legacy_sku_code"] for source in reference["sources"])
                row["legacy_sku_code"] = code or row.get("legacy_sku_code")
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
        header, data = _read(task, version, COUNT)
        f.require(data["review"] or (data["id"] == header.current_version and
                                    data["state"] in {"COUNTING", "PENDING_REVIEW"}), INACTIVE)
        purpose = data["mode"].lower()
        _export_permission(data, purpose, product, locked=True)
        rows = list(_template_rows(data, product=product))
        fields = {field for row in rows for field in f.PRODUCT_FIELDS if row.get(field)}
        return store.save_file(pending, task, uuid4().hex, f"opening-{purpose}.xlsx", purpose,
                               lambda stream: f.write_count(stream, task, data["mode"], rows, revision=data["id"]),
                               version=data["id"], product_fields=fields, workbook_version=f.COUNT)


def export_report(task, version):
    from ..migration import xlsx

    with store.transaction() as pending:
        authorize(REVIEW, locked=True)
        _, data = _read(task, version, REVIEW, raw=True)
        _export_permission(data, "report", False, locked=True)
        f.require(data["review"], "OPENING_REVIEW_REQUIRED")
        _verify_files(data)
        headers = ("bucket", "sku", "warehouse", "location", "batch_type", "batch_no", "unit",
                   "old_reference", "trusted_subtotal", "actual", "difference", "comparison", "reason")
        lines = [headers]
        for key, group in sorted(data["review"]["groups"].items()):
            bucket, result = group["bucket"], group["result"]
            lines.append((key, bucket["sku_code"], bucket["warehouse_name"], bucket["location_name"],
                          bucket["batch"]["mode"], bucket["batch"].get("batchNo"), bucket["unit"],
                          result["reference"], result.get("trusted_subtotal"), result["actual"], result["difference"], result["comparison"],
                          group["decision"].get("difference")))
        disposed = [("source", "disposition", "reason", "reviewer", "time")]
        disposed.extend((key, item["action"], item["reason"], item["actor"], item["at"])
                        for key, item in sorted(data["dispositions"].items()))
        physical = [("source", "outcome", "evidence", "count_row", "handoff", "reviewer", "time")]
        physical.extend((key, row["outcome"], row.get("evidence") or row.get("reason"),
                         row.get("row") or row.get("retained"), row.get("reference"), row["actor"], row["at"])
                        for key, row in sorted(data["review"].get("source_coverage", {}).items()))
        scope = [("task", "version", "location", "warehouse", "handoff_count", "company_readiness")]
        scope.extend((task, data["id"], location, warehouse_id, str(len(data["review"].get("handoffs", []))),
                      "NOT_EVALUATED") for location, warehouse_id in sorted(data["locations"].items()))
        return store.save_file(pending, task, uuid4().hex, "opening-review.xlsx", "report",
                               lambda stream: xlsx.write(stream, {"Reconciliation": lines, "Sources": disposed,
                                                                 "Physical outcomes": physical, "Scope": scope}),
                               version=data["id"])


def download(task, file_id):
    with connection(snapshot=True):
        _, data = _read(task, None)
        item = store.file(task, policy._record_id(file_id))
        purpose = item["purpose"]
        if purpose == "legacy":
            _access(data, None, raw=True)
        elif purpose == "count":
            grants = _access(data, REVIEW, raw=True)
            required = {OP.PRODUCT_READ, OP.EXPORT}
            if data["mode"] == "OPEN":
                required.add(OP.OPENING_OPEN_BOOK)
            if not required <= grants:
                policy.deny()
        else:
            if "product_fields" not in item:
                policy.deny()
            _, evidence = _read(task, item["version"])
            _export_permission(evidence, purpose, bool(item["product_fields"]))
        return item["name"], store.read_file(item)


def _frozen_in_transaction(task, version, header, *, execution=None):
    """Verify sealed evidence on the caller's READ COMMITTED connection under the stock guard."""
    try:
        anchor = store.open_seal(header)
        data = _version(task, version)
        f.require(header.name == task and all(data[key] == anchor[key] for key in (
            "company", "locations", "source_company", "mode",
        )), FILE_DAMAGE)
    except (f.Error, KeyError):
        return "EVIDENCE_DAMAGED", None
    if data["state"] != "FROZEN":
        return "NOT_FROZEN", None
    try:
        _verify_files(data)
        approved = _version(task, data["frozen"]["approved_version"])
        f.require(approved["id"] == data["parent"] and approved["state"] == "APPROVED"
                  and data["sequence"] == approved["sequence"] + 1
                  and approved["review"] == data["review"]
                  and all(approved[key] == data[key] for key in (
                      "company", "locations", "files", "sources", "dispositions", "coverage", "counts",
                  )) and approved.get("source_coverage") == data.get("source_coverage"), FILE_DAMAGE)
    except (f.Error, KeyError, frappe.PermissionError):
        return "EVIDENCE_DAMAGED", None
    if header.current_version != version:
        return "SUPERSEDED", None
    if "source_coverage" not in data["review"]:
        return "REVIEW_REQUIRED", None
    if not _review_current(data, execution=execution):
        return "DEPENDENCIES_CHANGED", None
    return "VALID", data


def verify_frozen(task, version):
    """Return an eligible manifest only for the current intact frozen revision."""
    with connection(read_committed=True):
        authorize(FREEZE)
        lock_stock_writes()
        authorize(FREEZE, locked=True)
        task = policy._record_id(task)
        header = store.record(store.TASK, task, lock=True)
        anchor = store.open_seal(header)
        grants = _access(anchor, FREEZE, raw=True, locked=True)
        status, data = _frozen_in_transaction(task, version, header)
        if status != "VALID":
            return {"status": status}
        # The digest binds the full sealed record, including withheld evidence.
        manifest = {key: value for key, value in data.items() if key != "uploads"}
        if OP.PRODUCT_READ not in grants:
            manifest["review"] = {key: value for key, value in data["review"].items() if key != "template_product"}
            manifest["review"]["groups"] = _restrict_group_products(data["review"]["groups"])
        return {"status": status, "digest": digest(data), "manifest": manifest,
                "coverage": {"scope": data["scope_kind"], "locations": sorted(data["locations"]),
                             "handoff_count": len(data["review"]["handoffs"]),
                             "company_readiness": "NOT_EVALUATED"}}
