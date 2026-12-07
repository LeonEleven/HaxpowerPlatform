"""Fixed-site UAT actions, executed in the verified Bench container."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
import hashlib
from http.client import HTTPConnection, HTTPException
from importlib.metadata import version
import json
import os
from pathlib import Path
import sys
import signal
import shutil
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory
from time import monotonic, sleep

sys.path.insert(0, "/opt/hp-v1")
import bench
import demo_site as site
from identity import DEMO_PORTS, require


NATIVE = {
    "tabItem", "tabItem Default", "tabItem Barcode", "tabUOM", "tabUOM Conversion Detail",
    "tabWarehouse", "tabBatch", "tabBin", "tabStock Ledger Entry", "tabStock Entry",
    "tabStock Entry Detail", "tabSerial and Batch Bundle", "tabSerial and Batch Entry",
    "tabStock Reconciliation", "tabStock Reconciliation Item", "tabCompany", "tabFiscal Year",
    "tabGL Entry", "tabPayment Ledger Entry", "tabCustom DocPerm",
    "tabUser", "tabHas Role", "tabRole", "tabUser Permission", "tabRole Profile",
    "tabRole Profile Role", "tabUser Group", "tabUser Group Member", "tabFile", "tabSingles", "__Auth",
}
# Frappe records authentication activity independently of account authorization.
ACTIVITY_COLUMNS = {"last_login", "last_active", "last_ip"}
SETUP_FLAG = ("System Settings", "setup_complete")
SETUP_WRITE = ("System Settings", "modified")
MARKER = site.JOURNAL.with_name(".haxpower-uat.json")
PERMIT = site.JOURNAL.with_name(".haxpower-uat-permit.json")


def typed(value):
    if isinstance(value, Decimal):
        return ["decimal", format(value, "f")]
    if isinstance(value, float):
        return ["float", value.hex()]
    if isinstance(value, (date, datetime, time)):
        return [type(value).__name__, value.isoformat()]
    if isinstance(value, timedelta):
        return ["timedelta", value.days, value.seconds, value.microseconds]
    if isinstance(value, bytes):
        return ["bytes", value.hex()]
    require(value is None or isinstance(value, (str, int, bool)), "unknown business fact type")
    return value


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode()


def hash_rows(rows):
    digest = hashlib.sha256()
    for item in sorted(canonical([typed(value) for value in row]) for row in rows):
        digest.update(item + b"\n")
    return {"rows": len(rows), "sha256": digest.hexdigest()}


def identifier(name):
    return "`" + name.replace("`", "``") + "`"


def quiescent(frappe, *, attached=True):
    from frappe.database.mariadb.setup_db import get_root_connection

    frappe.flags.root_login = "root"
    frappe.flags.root_password = bench.SECRET_MARKERS["@db-root@"].read_text().strip()
    root = get_root_connection()
    try:
        rows = root.sql("SELECT ID, USER, HOST, DB FROM information_schema.PROCESSLIST WHERE ID <> CONNECTION_ID()")
        session_id = frappe.db.sql("SELECT CONNECTION_ID()")[0][0] if attached else None
        expected = [session_id] if attached else []
        require([row[0] for row in rows if row[1] == bench.DATABASE and row[3] == bench.DATABASE] == expected,
                "unexpected DEMO database session identity")
        require(all(row[0] == session_id or (
            row[3] is None and (row[1] == "system user" or
                               row[1] in {"root", "healthcheck"} and row[2] == "localhost")
        ) for row in rows), "other database sessions are active")
    finally:
        root.close()
        frappe.local.flags.root_connection = None
        frappe.flags.root_password = None


def disconnected_quiescence():
    # A previously interrupted native restore can leave the target database
    # absent. The independent root session still verifies there are no writers.
    import frappe

    os.chdir(bench.SITES)
    frappe.init(site=bench.SITE, sites_path=str(bench.SITES))
    try:
        quiescent(frappe, attached=False)
    finally:
        frappe.destroy()


def write_state(path, value):
    require(path.resolve() == path and path.parent.is_dir(), "unsafe fixed UAT journal path")
    with NamedTemporaryFile(dir=path.parent, prefix=".uat-state-", mode="wb", delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(canonical(value) + b"\n")
            handle.flush()
            os.fsync(handle.fileno())
            temporary.replace(path)
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            temporary.unlink(missing_ok=True)


def setup_state(frappe):
    from frappe.core.doctype.installed_applications.installed_applications import has_company, has_non_admin_user

    installed = frappe.get_all(
        "Installed Application", filters={"app_name": ("in", ("frappe", "erpnext"))},
        fields=["app_name", "is_setup_complete", "has_setup_wizard"],
    )
    require({row.app_name for row in installed} == {"frappe", "erpnext"} and len(installed) == 2
            and all(row.has_setup_wizard == 1 and row.is_setup_complete in (0, 1) for row in installed),
            "unexpected core setup wizard records")
    # The V1-17D lifecycle creates Company and User records after its initial
    # migration. Frappe reconciles these derived flags on the next migration.
    require(has_company() and has_non_admin_user(), "the UAT site setup facts are incomplete")
    flags = {row.app_name: int(row.is_setup_complete) for row in installed}
    stored = frappe.db.get_single_value(*SETUP_FLAG)
    require(stored in (0, 1) and bool(stored) == all(flags.values()),
            "stored UAT setup flag differs from installed application setup flags")
    modified, = frappe.db.sql("SELECT value FROM tabSingles WHERE doctype=%s AND field=%s", SETUP_WRITE)
    return {"apps": flags, "modified": datetime.fromisoformat(modified[0]).isoformat()}


def project_setup_flag(rows, fields):
    offsets = {name: index for index, (name, _) in enumerate(fields)}
    projected = []
    for row in rows:
        key = row[offsets["doctype"]], row[offsets["field"]]
        if key == SETUP_FLAG:
            row = list(row)
            require(row[offsets["value"]] in ("0", "1"), "unexpected framework setup completion representation")
            row[offsets["value"]] = "1"
        elif key == SETUP_WRITE:
            row = list(row)
            datetime.fromisoformat(row[offsets["value"]])
            row[offsets["value"]] = "framework-managed"
        projected.append(row)
    return projected


def inventory(frappe, generation, projection):
    site.verify_evidence(frappe, generation)
    result = site.facts(frappe, generation)
    result.pop("versions")
    columns = {}
    for table, column, data_type in frappe.db.sql(
        "SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME, ORDINAL_POSITION"
    ):
        if table.startswith("tabHP V1 ") or table in NATIVE:
            if table != "tabUser" or column not in ACTIVITY_COLUMNS:
                columns.setdefault(table, []).append([column, data_type])
    require({"tabUser", "tabItem", "tabWarehouse", "tabBin", "tabStock Ledger Entry", "tabFile", "__Auth",
             "tabHP V1 Product Specification", "tabHP V1 Stock Document"} <= columns.keys(),
            "required business fact tables are missing")
    tables = {}
    for table, fields in columns.items():
        # The locked Frappe MariaDB driver converts NEWDECIMAL to float.
        # Fetch its decimal representation directly from MariaDB instead.
        fields_sql = ", ".join(
            f"CAST({identifier(name)} AS CHAR)" if data_type in {"decimal", "numeric"} else identifier(name)
            for name, data_type in fields
        )
        statement = f"SELECT {fields_sql} FROM {identifier(table)}"
        if table == "tabSingles":
            rows = frappe.db.sql(statement + " WHERE doctype LIKE %s OR doctype IN (%s,%s,%s)",
                                 ("HP V1 %", "Stock Settings", "System Settings", "Accounts Settings"))
            rows = project_setup_flag(rows, fields)
        else:
            rows = frappe.db.sql(statement)
        tables[table] = hash_rows(rows)
        # The column digests support private diagnosis. They do not replace the
        # row digest, which detects changes in associations between columns.
        tables[table]["columns"] = {
            name: hash_rows([(row[index],) for row in rows])["sha256"]
            for index, (name, _) in enumerate(fields)
        }
        if table == "tabSingles":
            offsets = {name: index for index, (name, _) in enumerate(fields)}
            groups = {}
            for row in rows:
                key = f"{row[offsets['doctype']]}.{row[offsets['field']]}"
                groups.setdefault(key, []).append(row)
            tables[table]["settings"] = {key: hash_rows(group)["sha256"] for key, group in groups.items()}
    files = {}
    for path in site.tree_entries(site.ROOT):
        if path.is_file():
            with path.open("rb") as stream:
                files[str(path.relative_to(site.ROOT))] = [path.stat().st_size, hashlib.file_digest(stream, "sha256").hexdigest()]
    if projection is not None:
        require(all(columns.get(table) == fields for table, fields in projection.items())
                and all(not tables[table]["rows"] for table in columns.keys() - projection),
                "schema differs from the admitted business fact projection")
        tables = {table: tables[table] for table in projection}
        columns = projection
    return {"schema": 1, "demo": result, "columns": columns, "tables": tables, "files": files}


def runtime_metadata():
    config = json.loads((site.ROOT / "site_config.json").read_bytes())
    assets = bench.SITES / "assets"
    require(assets.is_dir() and assets.resolve() == assets, "unexpected Bench asset directory")
    manifest = {}
    for path in sorted(assets.rglob("*")):
        key = str(path.relative_to(assets))
        if path.is_symlink():
            require(path.exists(), "broken Bench asset link")
            manifest[key] = ["link", os.readlink(path)]
        elif path.is_file():
            with path.open("rb") as stream:
                manifest[key] = ["file", hashlib.file_digest(stream, "sha256").hexdigest()]
    return {
        "config": hashlib.sha256(canonical(config)).hexdigest(),
        "config_without_backup_key": hashlib.sha256(canonical({
            key: value for key, value in config.items() if key != "backup_encryption_key"
        })).hexdigest(),
        "assets": hashlib.sha256(canonical(manifest)).hexdigest(),
    }


def assert_environment(request):
    require(bench.IS_DEMO and (bench.WEB, bench.SOCKET) == DEMO_PORTS
            and (bench.PROJECT, bench.SITE, bench.DATABASE) == tuple(request["environment"])
            and bench.SECRET_MARKERS["@site-admin@"].is_file(), "wrong fixed UAT container identity")
    require(bench.check_targets(), "fixed UAT site is missing")
    require(isinstance(request["id"], str) and len(request["id"]) == 32
            and all(ch in "0123456789abcdef" for ch in request["id"]), "invalid transition ID")


def execute(action, request):
    assert_environment(request)
    current = site.read(site.JOURNAL)
    require(type(current.get("schema", 1)) is int and current.get("schema", 1) == 1,
            "unknown UAT site journal schema")
    require(current["generation"] == request["generation"], "UAT site generation differs")
    expected = request["site_source"]
    require(site.source_version() == expected, "UAT mounted source differs")
    if action == "inspect":
        require(current["source"] == expected, "UAT site journal source differs")
        bench.verify_tools()
        bench.check_bench()
        with site.session() as frappe:
            versions = site.version_check(frappe)
            require(versions["haxpower_v1"] == version("haxpower_v1") == request["app"],
                    "wrong installed UAT App version")
            if request["check_sessions"]:
                quiescent(frappe)
            database_bytes = int(frappe.db.sql(
                "SELECT COALESCE(SUM(DATA_LENGTH + INDEX_LENGTH), 0) FROM information_schema.TABLES "
                "WHERE TABLE_SCHEMA = DATABASE()"
            )[0][0])
            metadata = dict(runtime_metadata(), setup=setup_state(frappe))
            return {"journal": current, "versions": versions, "metadata": metadata, "database_bytes": database_bytes,
                    "facts": inventory(frappe, current["generation"], request["projection"])}
    token = {"schema": 1, "id": request["id"], "generation": request["generation"],
             "source": request["old_site"], "target": request["new_site"],
             "source_sha": request["old_sha"], "target_sha": request["new_sha"]}
    if action == "fence":
        require(current["phase"] in {"READY", "BACKING_UP", "BLOCKED", "RESTORING"}
                and current["source"] in {token["source"], token["target"]}, "wrong UAT site phase")
        if MARKER.exists() or MARKER.is_symlink():
            require(site.read(MARKER) == token, "another UAT transition is pending in Bench")
        else:
            write_state(MARKER, token)
        write_state(site.JOURNAL, dict(current, previous=current["phase"], phase="BACKING_UP"))
        return {}
    require(site.read(MARKER) == token, "UAT site transition binding differs")
    require(current["phase"] in {"BACKING_UP", "BLOCKED", "RESTORING", "READY"}, "unexpected UAT recovery phase")
    if action == "authorize":
        snapshot = request["snapshot"]
        require(current["source"] == token["source"] and current["phase"] == "BACKING_UP"
                and snapshot and snapshot["bytes"] > 0, "no verified recovery point for UAT migration")
        require(not PERMIT.exists() and not PERMIT.is_symlink(), "a UAT migration is already authorized")
        write_state(PERMIT, {"token": token, "snapshot": snapshot})
        return {}
    if action in {"migrate", "rollback-source"}:
        restore = action == "rollback-source"
        if restore:
            disconnected_quiescence()
        else:
            with site.session() as frappe:
                quiescent(frappe)
        if not restore:
            require(current["phase"] == "BACKING_UP" and current["source"] == token["source"]
                    and expected == token["target"] and request["snapshot"]
                    and site.read(PERMIT) == {"token": token, "snapshot": request["snapshot"]},
                    "migration requires a fenced site and a verified recovery point")
        write_state(site.JOURNAL, dict(current, source=expected, previous="BLOCKED",
                                     phase="RESTORING" if restore else "BLOCKED"))
        bench.verify_tools()
        for name in ("frappe", "erpnext"):
            bench.check_upstream(name)
        bench.deploy_app()
        bench.check_bench()
        if not restore:
            bench.site_command("migrate", "--skip-search-index", capture=True)
            with site.session() as frappe:
                site.version_check(frappe)
                site.verify_evidence(frappe, current["generation"])
            write_state(site.JOURNAL, dict(site.read(site.JOURNAL), phase="BACKING_UP"))
        return {}
    if action == "restore":
        require(current["source"] == token["source"] == expected and current["phase"] == "RESTORING"
                and request["snapshot"], "rollback requires the fixed old App and verified archive")
        restore_site(current)
        return {}
    if action == "publish":
        replacement = request["journal"]
        require(replacement["source"] == expected and replacement["generation"] == current["generation"]
                and replacement["phase"] == "READY", "invalid UAT publication state")
        site.validate_ready(current["generation"]) if current["phase"] == "READY" else check_ready(current)
        write_state(site.JOURNAL, replacement)
        return {}
    if action == "smoke":
        require(current["phase"] == "READY", "internal smoke requires validated site identities")
        smoke()
        return {}
    if action == "clear":
        require(current["phase"] == "READY" and current["source"] == expected, "cannot clear site transition")
        if PERMIT.exists() or PERMIT.is_symlink():
            require(site.read(PERMIT)["token"] == token, "unexpected UAT migration permit")
            PERMIT.unlink()
        MARKER.unlink()
        fd = os.open(MARKER.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return {}
    raise ValueError("unknown UAT site action")


def restore_site(current):
    with TemporaryDirectory(prefix="uat-restore-", dir=bench.BENCH.parent) as work:
        folder = Path(work)
        site.extract(folder)
        saved_facts = site.read(folder / "facts.json")
        require(saved_facts["versions"] == site.package_versions(), "UAT recovery backup App version differs")
        config_path = site.ROOT / "site_config.json"
        current_config = json.loads(config_path.read_bytes())
        saved_config = site.read(folder / "site-config.json")
        require(all(saved_config.get(key) == current_config.get(key) for key in (
            "db_name", "db_type", "db_host", "db_user", "db_port", "db_password",
        )) and set(saved_config) <= {
            "db_name", "db_type", "db_user", "db_host", "db_port", "db_password",
            "encryption_key", "backup_encryption_key", "hp_v1_sku_settings",
            "hp_v1_opening_site_config_approvers", "disable_scheduler", "mute_emails",
            "developer_mode", "maintenance_mode", "pause_scheduler", "installed_apps",
        }, "invalid UAT recovery site configuration")
        list(site.tree_entries(site.ROOT, allow_missing=True))
        disconnected_quiescence()
        write_state(config_path, saved_config)
        require(bench.check_targets(), "invalid fixed site configuration during restore")
        bench.site_command("restore", str(folder / "site.sql.gz"), "--db-root-password", "@db-root@", capture=True)
        for name in site.TREE:
            directory = site.ROOT / name
            if directory.exists():
                shutil.rmtree(directory)
            shutil.copytree(folder / name, directory)
        with site.session() as frappe:
            require(site.facts(frappe, current["generation"]) == saved_facts,
                    "UAT native restore did not recover the saved business facts")


def smoke():
    def request(port, host, path):
        client = HTTPConnection("127.0.0.1", int(port), timeout=3)
        try:
            client.request("GET", path, headers={"Host": host, "Origin": f"http://{bench.SITE}:{bench.WEB}"})
            response = client.getresponse()
            return response.status, response.read(2048)
        finally:
            client.close()

    processes = []
    try:
        for service in ("web", "socketio"):
            processes.append(subprocess.Popen(["python", "/opt/hp-v1/bench.py", service], cwd=bench.BENCH,
                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                              start_new_session=True))
        deadline = monotonic() + 90
        while monotonic() < deadline and all(process.poll() is None for process in processes):
            try:
                web = request(bench.WEB, bench.SITE, "/api/method/ping")
                socket = request(bench.SOCKET, bench.SITE, "/socket.io/?EIO=4&transport=polling")
                if web[0] == 200 and b"pong" in web[1] and socket[0] == 200 and socket[1].startswith(b"0{"):
                    require(request(bench.WEB, "unregistered-v1.localhost", "/api/method/ping")[0] == 404,
                            "internal UAT accepted unknown Host")
                    return
            except (OSError, HTTPException):
                pass
            sleep(1)
        raise ValueError("internal UAT Web or Socket.IO failed")
    finally:
        for process in processes:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()


def check_ready(current):
    bench.check_bench()
    with site.session() as frappe:
        site.version_check(frappe)
        site.verify_evidence(frappe, current["generation"])


if __name__ == "__main__":
    try:
        with site.guard():
            request = json.loads(sys.argv[2]) if sys.argv[1] == "restore" else json.load(sys.stdin)
            print(json.dumps(execute(sys.argv[1], request), sort_keys=True), flush=True)
    except Exception as error:
        # Never forward SQL, tool output, configuration or account facts to a log.
        print(f"UAT site {sys.argv[1]} blocked ({type(error).__name__})", file=sys.stderr)
        sys.exit(1)
