"""Site-side DEMO lifecycle commands. The host runner owns service coordination."""

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import tarfile
from tempfile import TemporaryDirectory

import bench
from identity import require


ROOT = bench.SITES / bench.SITE
JOURNAL = bench.BENCH.parent / ".haxpower-demo.json"
LOCK = bench.BENCH.parent / ".haxpower-demo.lock"
TREE = ("public/files", "private/files", "private/haxpower_v1")
NAMES = ("site.sql.gz", "site-config.json", "facts.json")
FENCE = {"INITIALIZING", "BACKING_UP", "RESTORING", "BLOCKED"}


@contextmanager
def guard():
    fd = os.open(LOCK, os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
    with os.fdopen(fd, "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def read(path):
    require(path.resolve() == path and path.is_file() and path.stat().st_uid == os.getuid()
            and path.stat().st_mode & 0o077 == 0, "missing or unsafe DEMO journal")
    return json.loads(path.read_text())


def write(path, value):
    temporary = path.with_suffix(".new")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(value, handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        temporary.unlink(missing_ok=True)


def new_journal(generation):
    require(isinstance(generation, str) and re.fullmatch("[a-f0-9]{32}", generation), "invalid DEMO generation")
    write(JOURNAL, {"phase": "INITIALIZING", "generation": generation, "source": source_version()})


def source_version():
    digest = hashlib.sha256()
    for path, data in sorted(bench.source_files(bench.SOURCE).items()):
        digest.update(str(path).encode() + b"\0" + hashlib.sha256(data).digest())
    digest.update(json.dumps(bench.LOCK, sort_keys=True).encode())
    return digest.hexdigest()


def phase(expected):
    current = read(JOURNAL)
    require(current["phase"] in expected, "DEMO state does not admit this command")
    require(current["source"] == source_version(), "DEMO VERSION_MISMATCH")
    return current


@contextmanager
def session():
    import frappe

    os.chdir(bench.SITES)
    require(bench.check_targets(), "DEMO site is missing")
    frappe.init(site=bench.SITE, sites_path=str(bench.SITES))
    frappe.connect()
    try:
        schema, user, version = frappe.db.sql("SELECT DATABASE(), CURRENT_USER(), VERSION()")[0]
        require(schema == user.split("@")[0] == bench.DATABASE
                and version.split("-", 1)[0] == bench.LOCK["tools"]["mariadb"], "live DEMO database differs from identity")
        yield frappe
    finally:
        frappe.destroy()


def package_versions():
    import erpnext
    import frappe
    import haxpower_v1

    return {app.__name__: app.__version__ for app in (frappe, erpnext, haxpower_v1)}


def version_check(frappe):
    from frappe.modules.patch_handler import get_all_patches

    versions = package_versions()
    actual = {row.app_name: row.app_version for row in
              frappe.get_single("Installed Applications").installed_applications}
    require(actual == versions and set(frappe.get_installed_apps()) == versions.keys(), "DEMO VERSION_MISMATCH")
    applied = set(frappe.db.get_values("Patch Log", {"skipped": 0}, "patch", pluck=True))
    require(all(patch in applied or patch.removeprefix("finally:") in applied for patch in get_all_patches()),
            "DEMO VERSION_MISMATCH: pending patch")
    return versions


def verify_evidence(frappe, generation):
    from demo_initialize import EVIDENCE
    from haxpower_v1.access import demo
    from haxpower_v1.opening_inventory import reconciliation

    registry, evidence = read(demo.REGISTRY), read(EVIDENCE)
    require(registry == {"company": demo.COMPANY, "generation": generation,
                         "users": {demo.address(label): label for label in demo.ACCOUNTS}}
            and evidence["generation"] == generation, "DEMO initialization evidence does not match site")
    report, checksum = reconciliation._event(demo.COMPANY, evidence["report"])
    require(checksum == evidence["report_digest"] and report["plan"] == evidence["plan"]
            and report["plan_digest"] == evidence["plan_digest"] and report["status"] == "VERIFIED"
            and report["state"] == "RECONCILED" and report["production_acceptance"] == "PENDING",
            "opening report integrity failed")
    require(frappe.conf.get("mute_emails") == 1 and frappe.conf.get("disable_scheduler") == 1,
            "DEMO email or scheduled execution configuration changed")
    return evidence


def validate_ready(generation=None):
    current = phase({"READY"})
    require(generation is None or generation == current["generation"], "DEMO host and site generations differ")
    bench.check_bench()
    with session() as frappe:
        version_check(frappe)
        verify_evidence(frappe, current["generation"])


def verify_runtime():
    bench.run(bench.PYTHON, "/opt/hp-v1/demo_site.py", "demo-runtime", cwd=bench.BENCH, capture=True)


def set_phase(payload):
    target = payload["phase"]
    require(target in FENCE | {"READY"}, "unknown DEMO phase")
    current = phase(FENCE | {"READY"})
    require(payload["generation"] == current["generation"], "DEMO generation changed")
    if target == "READY":
        require(current["phase"] in {"INITIALIZING", "BACKING_UP", "RESTORING"},
                "blocked DEMO requires verified recovery")
        with session() as frappe:
            version_check(frappe)
            verify_evidence(frappe, current["generation"])
    write(JOURNAL, dict(current, phase=target, previous=current["phase"]))


def install(payload):
    require(not JOURNAL.exists() and not JOURNAL.is_symlink() and not bench.BENCH.exists(),
            "DEMO installation requires an unused Bench volume")
    new_journal(payload["generation"])
    install_site()


def install_site():
    if not bench.BENCH.exists():
        bench.prepare()
    bench.create_site()
    for setting in ("mute_emails", "disable_scheduler"):
        bench.site_command("set-config", setting, "1", "--parse", capture=True)
    bench.site_command("install-app", "erpnext", capture=True)
    bench.site_command("install-app", "haxpower_v1", capture=True)
    bench.site_command("migrate", "--skip-search-index", capture=True)
    bench.check_installed()


def drain_initial_queue():
    """Complete only the native setup jobs observed during an empty-site install."""
    from redis import Redis
    from rq.job import Job, JobStatus
    from haxpower_v1.access import demo

    phase({"INITIALIZING"})
    redis = Redis(host="redis-queue")
    for registry in ("wip", "deferred", "scheduled", "failed"):
        require(not any(redis.scan_iter(match=f"rq:{registry}:*")), "unexpected DEMO initial queue registry")
    identities = []
    users = {demo.address(label) for label in demo.ACCOUNTS}
    for queue in redis.scan_iter(match="rq:queue:*"):
        require(redis.type(queue) == b"list" and redis.llen(queue) <= 200, "unexpected initial queue")
        for raw in redis.lrange(queue, 0, -1):
            job = Job.fetch(raw.decode(), connection=redis)
            data = job.kwargs
            method, args = data.get("method"), data.get("kwargs", {})
            allowed = (
                method == "frappe.model.delete_doc.delete_dynamic_links"
                and set(args) == {"doctype", "name"} and args["doctype"] == "Property Setter"
            ) or (
                method == "frappe.core.doctype.user.user.create_contact"
                and set(args) == {"user", "ignore_mandatory"}
                and getattr(args["user"], "doctype", None) == "User"
                and getattr(args["user"], "name", None) in users
            )
            require(job.func_name == "frappe.utils.background_jobs.execute_job" and data.get("site") == bench.SITE
                    and data.get("user") == "Administrator" and job.is_queued and allowed,
                    "unexpected job in DEMO initial queue")
            identities.append(job.id)
    if identities:
        bench.run("bench", "worker", "--burst", capture=True)
        require(all(Job.fetch(identity, connection=redis).get_status() == JobStatus.FINISHED for identity in identities),
                "DEMO native setup job did not finish")
    print(f"DEMO completed {len(identities)} checked native setup jobs.", flush=True)


def quiescent(frappe):
    sessions = frappe.db.sql("SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE DB=DATABASE()")[0][0]
    require(sessions == 1, "other DEMO database sessions are active")


def facts(frappe, generation):
    from haxpower_v1.access import demo, policy
    from haxpower_v1.inventory.operations.transaction import connection
    from haxpower_v1.inventory.read.facts import Facts
    from haxpower_v1.migration.formats import digest

    versions = version_check(frappe)
    evidence = verify_evidence(frappe, generation)
    with connection(snapshot=True):
        stock = Facts(demo.COMPANY)
        balances = sorted((bucket.sku_id, bucket.location_id, bucket.batch_id or "", str(value))
                          for bucket, value in stock.balances.items())
        ledger = sorted((str(bucket), sorted(map(str, entries))) for bucket, entries in stock.entries.items())
        permissions = {}
        for label in demo.ACCOUNTS:
            user = demo.address(label)
            row = frappe.db.get_value(policy.SCOPE, {"user": user}, ("name", "company", "mode"), as_dict=True)
            enabled = frappe.db.get_value("User", user, "enabled")
            require(row and enabled is not None and row.company == demo.COMPANY, "invalid demo account scope")
            permissions[user] = [bool(enabled), row.mode, sorted(policy._selected_warehouses(row.name)),
                                 sorted(policy.granted_operations(user=user)) if enabled else []]
        result = {
            "balances": digest(balances), "ledger": digest(ledger),
            "documents": digest(frappe.get_all("HP V1 Stock Document", filters={"company": demo.COMPANY},
                                              fields=["name", "status", "revision", "effective_operation"],
                                              order_by="name")),
            "transfers": digest([{key: str(value) for key, value in row.items()} for row in stock.transfers]),
            "permissions": digest(permissions),
            "native_movements": len(stock.movements), "current_buckets": len(balances),
            "opening_buckets": evidence["buckets"], "opening_report_sha256": evidence["report_digest"],
            "initialization": {"generation": generation, "specifications": evidence["master"]["specifications"],
                               "skus": evidence["master"]["skus"], "freeze": evidence["freeze"]["digest"],
                               "signoff": evidence["signature"], "t0": evidence["t0"],
                               "groups": evidence["groups"], "zero_buckets": evidence["zeros"]},
            "versions": versions,
        }
    return result


def tree_entries(root, *, allow_missing=False):
    for name in TREE:
        base = root / name
        if allow_missing and not base.exists() and not base.is_symlink():
            require(base.resolve() == base and base.parent.is_dir(), "unsafe new DEMO evidence directory")
            continue
        require(base.resolve() == base and base.is_dir(), "missing or unsafe DEMO evidence directory")
        for path in (base, *sorted(base.rglob("*"))):
            info = path.lstat()
            require(stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode), "unsafe DEMO backup entry")
            yield path


def backup():
    current = phase({"INITIALIZING", "BACKING_UP", "RESTORING"})
    with TemporaryDirectory(prefix="demo-backup-", dir=bench.BENCH.parent) as work:
        folder = Path(work)
        with session() as frappe:
            quiescent(frappe)
            write(folder / "facts.json", facts(frappe, current["generation"]))
        bench.site_command("backup", "--backup-path-db", str(folder / "site.sql.gz"),
                           "--backup-path-conf", str(folder / "site-config.json"), capture=True)
        # Frappe may generate its backup encryption key after writing the configuration copy.
        shutil.copyfile(ROOT / "site_config.json", folder / "site-config.json")
        for name in NAMES:
            require((folder / name).is_file() and (folder / name).stat().st_size > 0, "incomplete DEMO backup")
        with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as output:
            for name in NAMES:
                output.add(folder / name, arcname=name, recursive=False)
            for path in tree_entries(ROOT):
                output.add(path, arcname=str(path.relative_to(ROOT)), recursive=False)


def extract(folder):
    seen = set()
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|*") as source:
        for entry in source:
            name = PurePosixPath(entry.name)
            raw = str(name)
            require(not name.is_absolute() and ".." not in name.parts and raw == entry.name.rstrip("/")
                    and raw not in seen and (raw in NAMES or any(raw == t or raw.startswith(t + "/") for t in TREE))
                    and (entry.isfile() or entry.isdir() and raw not in NAMES), "unsafe DEMO restore archive")
            seen.add(raw)
            path = folder / name
            if entry.isdir():
                path.mkdir(exist_ok=True, mode=0o700, parents=True)
            else:
                path.parent.mkdir(exist_ok=True, mode=0o700, parents=True)
                with path.open("xb") as output:
                    os.fchmod(output.fileno(), 0o600)
                    shutil.copyfileobj(source.extractfile(entry), output)
    require(set(NAMES) | set(TREE) <= seen, "incomplete DEMO restore archive")


def restore(*, baseline):
    current = phase({"RESTORING"})
    with TemporaryDirectory(prefix="demo-restore-", dir=bench.BENCH.parent) as work:
        directory = Path(work)
        extract(directory)
        saved_facts = read(directory / "facts.json")
        require(saved_facts["versions"] == package_versions(), "DEMO VERSION_MISMATCH")
        with session() as frappe:
            quiescent(frappe)
            if current.get("previous") not in {"BLOCKED", "RESTORING", "BACKING_UP"}:
                version_check(frappe)
        config_path = ROOT / "site_config.json"
        config = json.loads(config_path.read_text())
        saved = read(directory / "site-config.json")
        require(all(saved.get(key) == config.get(key) for key in ("db_name", "db_type", "db_host", "db_user", "db_port"))
                and set(saved) <= {"db_name", "db_type", "db_host", "db_user", "db_password", "db_port",
                                   "encryption_key", "backup_encryption_key", "hp_v1_sku_settings",
                                   "hp_v1_opening_site_config_approvers", "disable_scheduler", "mute_emails",
                                   "developer_mode", "maintenance_mode", "pause_scheduler", "installed_apps"},
                "unsafe DEMO backup configuration")
        target = dict(saved, db_password=config["db_password"])
        write(config_path, target)
        require(bench.check_targets(), "unsafe DEMO restore database")
        bench.site_command("restore", str(directory / "site.sql.gz"), "--db-root-password", "@db-root@", capture=True)
        # Only validated directories in this isolated site are replaced. Never follow an existing symlink.
        list(tree_entries(ROOT, allow_missing=current.get("previous") in {
            "INITIALIZING", "BLOCKED", "RESTORING", "BACKING_UP",
        }))
        for name in TREE:
            old = ROOT / name
            if old.exists():
                shutil.rmtree(old)
            shutil.copytree(directory / name, old)
        with session() as frappe:
            result = facts(frappe, current["generation"])
            require(result == saved_facts, "restored DEMO facts or permissions differ from snapshot")
            if baseline:
                from demo_initialize import verify_baseline

                verify_baseline(verify_evidence(frappe, current["generation"]))
        print(json.dumps(result, sort_keys=True), flush=True)


def rebuild(payload):
    current = phase({"RESTORING"})
    transition, generation = payload["transition"], payload["generation"]
    require(current["generation"] == payload["previous"] and generation != current["generation"]
            and all(isinstance(value, str) and re.fullmatch("[a-f0-9]{32}", value)
                    for value in (transition, generation)), "DEMO rebuild identity differs")
    with session() as frappe:
        quiescent(frappe)
        version_check(frappe)
    write(JOURNAL, dict(current, transition=transition, next_generation=generation, rebuild_step="DROPPING"))
    bench.site_command("drop-site", bench.SITE, "--no-backup", "--db-root-password", "@db-root@", capture=True)
    require(not bench.check_targets(), "DEMO site was not archived")
    write(JOURNAL, dict(current, phase="INITIALIZING", generation=generation, transition=transition,
                        previous_generation=current["generation"], rebuild_step="INSTALLING"))
    install_site()
    write(JOURNAL, dict(read(JOURNAL), rebuild_step="INSTALLED"))


def operate(action):
    require(bench.IS_DEMO, "DEMO commands require the fixed Compose identity")
    if action != "demo-install" and Path(sys.executable) != bench.PYTHON:
        os.execv(bench.PYTHON, [str(bench.PYTHON), __file__, action])
    if action == "demo-check":
        validate_ready(json.load(sys.stdin)["generation"])
        return
    if action == "demo-runtime":
        validate_ready()
        return
    require(bench.SECRET_MARKERS["@site-admin@"].is_file(), "DEMO commands require the local Bench backend")
    with guard():
        if action == "demo-install":
            install(json.load(sys.stdin))
        elif action == "demo-rebuild":
            rebuild(json.load(sys.stdin))
        elif action == "demo-phase":
            set_phase(json.load(sys.stdin))
        elif action == "demo-initialize":
            from demo_initialize import run

            current = phase({"INITIALIZING"})
            with session() as frappe:
                version_check(frappe)
                run(current["generation"], json.load(sys.stdin))
        elif action == "demo-backup":
            backup()
        elif action == "demo-drain-initial-queue":
            drain_initial_queue()
        elif action in {"demo-reset", "demo-restore"}:
            restore(baseline=action == "demo-reset")
        elif action == "demo-facts":
            current = phase({"READY"})
            with session() as frappe:
                print(json.dumps(facts(frappe, current["generation"]), sort_keys=True))
        elif action == "demo-post":
            phase({"READY"})
            from demo_operations import dispatch

            with session() as frappe:
                validate_ready_identity = read(JOURNAL)["generation"]
                version_check(frappe)
                verify_evidence(frappe, validate_ready_identity)
                dispatch(json.load(sys.stdin))
        elif action == "demo-recover-opening":
            phase({"INITIALIZING", "RESTORING", "BLOCKED"})
            from demo_initialize import as_account
            from haxpower_v1.access import demo
            from haxpower_v1.opening_inventory import execution

            request = json.load(sys.stdin)
            require(set(request) == {"plan", "digest", "group", "request_id"}, "invalid opening recovery request")
            with session() as frappe:
                version_check(frappe)
                with as_account("executor"), demo.scope(demo.Capability.RECOVER):
                    result = execution.recover_group(demo.COMPANY, request["plan"], request["digest"],
                                                     request["group"], request["request_id"])
            print(json.dumps(result, sort_keys=True), flush=True)
        else:
            raise ValueError("unknown DEMO site command")


if __name__ == "__main__":
    try:
        operate(sys.argv[1])
    except (OSError, ValueError, KeyError) as error:
        print(f"DEMO site refused: {bench.redact(str(error))}", file=sys.stderr)
        sys.exit(1)
