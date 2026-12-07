#!/usr/bin/env python3
"""Manage this host's Haxpower task worktrees and pinned Local UAT identity."""

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys
from tempfile import NamedTemporaryFile


VERSION = "1"
REPOSITORY = "LeonEleven/HaxpowerPlatform"
ORIGIN = f"https://github.com/{REPOSITORY}.git"
USER_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
PROJECTS = USER_HOME / "projects"
DEMO = PROJECTS / "HaxpowerPlatform"
TASK_ROOT = PROJECTS / "HaxpowerPlatform-worktrees"
STATE = USER_HOME / ".local/state/haxpower-platform"
PROJECT = "haxpower-v1-demo"
OWNER_LABEL = "org.haxpower.v1.checkout"
TASK = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
BRANCH = re.compile(r"(?:codex|feat)/[a-z0-9]+(?:-[a-z0-9]+)*")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def hex_string(value, length):
    return isinstance(value, str) and re.fullmatch(rf"[a-f0-9]{{{length}}}", value) is not None


def keys(value, *expected):
    return isinstance(value, dict) and value.keys() == set(expected)


def canonical(path):
    require(path.is_absolute() and path.resolve() == path and ".." not in path.parts,
            f"unsafe or symbolic path: {path}")
    return path


def present(path):
    return path.exists() or path.is_symlink()


def trusted_directory(path):
    info = canonical(path).stat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o022,
            f"unsafe directory ownership or mode: {path}")
    return path


def private(info, mode, *, directory=False):
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    require(kind(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == mode
            and (directory or info.st_nlink == 1), "unsafe workspace state ownership, type or mode")


def private_json(path):
    canonical(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "r") as handle:
        private(os.fstat(handle.fileno()), 0o600)
        return json.load(handle, object_pairs_hook=unique_object)


def unique_object(items):
    value = dict(items)
    require(len(value) == len(items), "duplicate JSON keys in workspace state")
    return value


def task_path(task):
    require(isinstance(task, str) and len(task) <= 48 and TASK.fullmatch(task), "invalid task identifier")
    return canonical(TASK_ROOT / task)


def owner(path):
    return hashlib.sha256(os.fsencode(path)).hexdigest()


def valid_entry(task, entry):
    return (keys(entry, "path", "branch", "base") and entry["path"] == str(task_path(task))
            and isinstance(entry["branch"], str) and len(entry["branch"]) <= 100
            and BRANCH.fullmatch(entry["branch"]) and hex_string(entry["base"], 40))


def registry(path):
    data = private_json(path)
    require(keys(data, "schema", "repository", "origin", "common", "task_root", "demo", "tasks")
            and type(data["schema"]) is int and data["schema"] == 1, "invalid or unknown workspace schema")
    require((data["repository"], data["origin"], data["common"], data["task_root"])
            == (REPOSITORY, ORIGIN, str(DEMO / ".git"), str(TASK_ROOT)), "workspace registry repository differs")
    demo = data["demo"]
    require(keys(demo, "path", "sha", "source", "owner") and demo["path"] == str(DEMO)
            and hex_string(demo["sha"], 40) and hex_string(demo["source"], 64)
            and demo["owner"] == owner(DEMO), "invalid registered DEMO identity")
    tasks = data["tasks"]
    require(isinstance(tasks, dict) and all(valid_entry(task, entry) for task, entry in tasks.items()),
            "invalid registered task")
    require(len({entry["branch"] for entry in tasks.values()}) == len(tasks), "duplicate registered branches")
    return data


@contextmanager
def locked(*, initialize=False, read_only=False):
    canonical(STATE)
    if initialize:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.mkdir(mode=0o700, exist_ok=True)
    private(STATE.lstat(), 0o700, directory=True)
    path = STATE / "workspaces.lock"
    mode = os.O_RDONLY if read_only else os.O_CREAT | os.O_RDWR
    fd = os.open(path, mode | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "r" if read_only else "r+") as handle:
        private(os.fstat(handle.fileno()), 0o600)
        fcntl.flock(handle, fcntl.LOCK_SH if read_only else fcntl.LOCK_EX)
        yield STATE / "workspaces.json"


def save(path, data):
    with NamedTemporaryFile(dir=path.parent, prefix=".workspaces-", delete=False, mode="w") as handle:
        temporary = Path(handle.name)
        try:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
            temporary.replace(path)
            fd = os.open(path.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            temporary.unlink(missing_ok=True)


def git(path, *args, allowed=(0,)):
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    result = subprocess.run(["git", "--no-replace-objects", "-c", "core.hooksPath=/dev/null",
                             "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false",
                             "-C", str(path), *args], env=env, capture_output=True, text=True)
    require(result.returncode in allowed, f"Git {args[0]} failed at {path} (exit {result.returncode}); inspect with git")
    return result


def output(path, *args, allowed=(0,)):
    return git(path, *args, allowed=allowed).stdout.rstrip("\n")


def identify(path):
    trusted_directory(path)
    require(output(path, "rev-parse", "--show-toplevel") == str(path), "checkout root differs")
    require(output(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
            == str(trusted_directory(DEMO / ".git")),
            "common Git directory differs")
    for args in (("config", "--get-all", "remote.origin.url"),
                 ("remote", "get-url", "--all", "origin"), ("remote", "get-url", "--push", "--all", "origin")):
        require(output(path, *args) == ORIGIN, "origin differs from the approved repository")
    return output(path, "rev-parse", "--verify", "HEAD")


def worktrees():
    records = {}
    for item in output(DEMO, "worktree", "list", "--porcelain", "-z").rstrip("\0").split("\0\0"):
        fields = dict(line.partition(" ")[::2] for line in item.rstrip("\0").split("\0"))
        path = fields.pop("worktree")
        require(path not in records, "duplicate Git worktree")
        records[path] = fields
    return records


def ancestor(before, after):
    return git(DEMO, "merge-base", "--is-ancestor", before, after, allowed=(0, 1)).returncode == 0


def remote_ref(ref):
    result = output(DEMO, "ls-remote", "origin", ref)
    if not result:
        return None
    sha, _, name = result.partition("\t")
    require(name == ref and hex_string(sha, 40), "unexpected remote ref response")
    return sha


def main_sha():
    local = output(DEMO, "rev-parse", "--verify", "refs/remotes/origin/main^{commit}")
    require(remote_ref("refs/heads/main") == local, "remote main changed; fetch origin and verify the intended SHA")
    return local


def journal_identity(sha):
    location = DEMO / "dev/v1/.runtime" / PROJECT
    private(canonical(location).lstat(), 0o700, directory=True)
    journal = private_json(location / "demo.json")
    expected = {"project": PROJECT, "site": f"{PROJECT}.localhost", "database": "hpv1_demo", "checkout": owner(DEMO)}
    require(isinstance(journal, dict) and journal.get("owner") == expected and hex_string(journal.get("source"), 64),
            "DEMO journal has a different owner or invalid source")
    return dict(path=str(DEMO), sha=sha, source=journal["source"], owner=owner(DEMO))


def host_source():
    """Read the fingerprint used by the deployed V1-17D host journal."""
    digest = hashlib.sha256()
    directory = DEMO / "dev/v1"
    for root in (DEMO / "apps/haxpower_v1", directory / "container"):
        require(canonical(root).is_dir(), "DEMO source directory missing")
        for path in sorted(root.rglob("*")):
            require(not path.is_symlink(), "symbolic link in DEMO source")
            if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
                digest.update(os.fsencode(path.relative_to(root)) + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    for name in ("versions.lock.json", "demo.py", "v1.py", "compose.yaml"):
        digest.update(hashlib.sha256(canonical(directory / name).read_bytes()).digest())
    return digest.hexdigest()


def pinned(data):
    pending = DEMO / "dev/v1/.runtime" / PROJECT / "rebuild-pending.json"
    require(not present(pending) or private_json(pending).get("action") != "uat-upgrade",
            "UAT version transition pending")
    require(identify(DEMO) == data["demo"]["sha"], "original DEMO Git SHA differs")
    git_state = worktrees().get(str(DEMO), {})
    require("detached" in git_state and git_state.get("HEAD") == data["demo"]["sha"],
            "original DEMO must be pinned at its registered detached HEAD")
    require(journal_identity(data["demo"]["sha"]) == data["demo"], "original DEMO journal identity differs")
    require(host_source() == data["demo"]["source"], "original DEMO host source fingerprint differs")


def initial_registry(sha, source):
    require(hex_string(sha, 40) and hex_string(source, 64), "supply the verified SHA and host source fingerprint")
    data = dict(schema=1, repository=REPOSITORY, origin=ORIGIN, common=str(DEMO / ".git"),
                task_root=str(trusted_directory(TASK_ROOT)), demo=journal_identity(sha), tasks={})
    pinned(data)
    require(not output(DEMO, "status", "--porcelain=v1", "--untracked-files=all"),
            "original DEMO checkout has local changes")
    require(ancestor(sha, main_sha()) and data["demo"]["source"] == source, "DEMO baseline evidence differs")
    return data


def check_task(entry, *, records=None):
    path = canonical(Path(entry["path"]))
    head = identify(path)
    if records is None:
        records = worktrees()
    actual = records.get(str(path), {})
    require(actual.get("branch") == f"refs/heads/{entry['branch']}" and actual.get("HEAD") == head
            and not ({"locked", "prunable"} & actual.keys()), "task worktree branch or registration differs")
    require(ancestor(entry["base"], head), "task head does not descend from its recorded base")
    return head


def clean(path):
    require(not output(path, "status", "--porcelain=v1", "--untracked-files=all", "--ignored=matching"),
            "worktree contains changes or untracked/ignored content")
    entries = output(path, "ls-files", "-v", "-z").rstrip("\0").split("\0")
    require(all(entry.startswith("H ") for entry in entries), "Git index has hidden or unmerged paths")
    for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_START", "rebase-merge",
                   "rebase-apply", "sequencer"):
        location = Path(output(path, "rev-parse", "--path-format=absolute", "--git-path", marker))
        require(not present(location), "worktree has an unfinished Git operation")
    parents = {parent for entry in entries for parent in Path(entry[2:]).parents}
    for folder, directories, _ in os.walk(path):
        relative = Path(folder).relative_to(path)
        require(all(relative / name in parents for name in directories),
                "worktree contains an untracked directory")


def create(data, task, branch, base, *, adopt):
    trusted_directory(TASK_ROOT)
    path = task_path(task)
    entry = dict(path=str(path), branch=branch, base=base)
    require(valid_entry(task, entry), "invalid branch or base SHA")
    require(task not in data["tasks"] and all(t["branch"] != branch for t in data["tasks"].values()),
            "task or branch already registered")
    records = worktrees()
    current = main_sha()
    if adopt:
        require(ancestor(base, current), "existing task base is not in verified main history")
        require(check_task(entry, records=records) == base, "adoption requires the pristine recorded base")
        require(remote_ref(f"refs/heads/{branch}") in {None, base}, "remote task branch differs")
        clean(path)
    else:
        require(base == current, f"selected base differs from verified origin/main {current}")
        require(not present(path) and str(path) not in records,
                "target exists or is listed by Git; inspect it before retrying")
        require(not output(DEMO, "for-each-ref", "--format=%(refname)",
                           f"refs/heads/{branch}", f"refs/remotes/origin/{branch}")
                and remote_ref(f"refs/heads/{branch}") is None, "task branch already exists")
        git(DEMO, "worktree", "add", "-b", branch, str(path), base)
        require(check_task(entry) == base, "created worktree identity differs; inspect it before retrying")
        clean(path)
    data["tasks"][task] = entry
    return dict(entry, head=base)


def docker_clear(path):
    env = {key: value for key, value in os.environ.items() if not key.startswith(("DOCKER_", "COMPOSE_"))}
    require(os.environ.get("DOCKER_CONTEXT", "default") == "default"
            and os.environ.get("DOCKER_HOST", "unix:///var/run/docker.sock") == "unix:///var/run/docker.sock"
            and not os.environ.get("DOCKER_CONFIG"), "conflicting Docker target")

    def docker(*args):
        result = subprocess.run(["docker", "--context", "default", *args], env=env, capture_output=True, text=True)
        require(result.returncode == 0, f"Docker {args[0]} failed; resource absence cannot be verified")
        return result.stdout.splitlines()
    require(docker("context", "inspect", "default", "--format", "{{.Endpoints.docker.Host}}")
            == ["unix:///var/run/docker.sock"], "Docker default context must use the local socket")
    label = f"label={OWNER_LABEL}={owner(path)}"
    for kind, flags in (("container", "-aq"), ("network", "-q"), ("volume", "-q")):
        require(not docker(kind, "ls", flags, "--filter", label), "task still owns Docker resources")
    ids = docker("container", "ls", "-aq")
    if ids:
        fmt = '{{json .Mounts}} {{json (index .Config.Labels "com.docker.compose.project.working_dir")}}'
        for row in docker("container", "inspect", "--format", fmt, *ids):
            mounts, end = json.JSONDecoder().raw_decode(row)
            working = json.loads(row[end:])
            binds = [Path(mount["Source"]).resolve() for mount in mounts or [] if mount["Type"] == "bind"]
            require(not (working and Path(working).resolve().is_relative_to(path))
                    and not any(location.is_relative_to(path) or path.is_relative_to(location) for location in binds),
                    "a Docker container still references the task path")


def verify_merged_pr(number, entry, head, main):
    require(number > 0, "invalid PR number")
    result = subprocess.run(["gh", "api", "--hostname", "github.com", f"repos/{REPOSITORY}/pulls/{number}"],
                            capture_output=True, text=True)
    require(result.returncode == 0, "could not verify the merged PR with GitHub")
    pr = json.loads(result.stdout)
    merge_sha = pr.get("merge_commit_sha")
    require(pr["merged"] is True and pr["base"]["ref"] == "main"
            and pr["base"]["repo"]["full_name"] == pr["head"]["repo"]["full_name"] == REPOSITORY
            and pr["head"]["ref"] == entry["branch"] and pr["head"]["sha"] == head
            and hex_string(merge_sha, 40) and ancestor(merge_sha, main), "PR does not verify this exact task head")


def retire(data, task, *, confirm, abandon, merged_pr):
    require(confirm == task, f"explicit retirement requires --confirm {task}")
    require(task in data["tasks"], "unknown registered task")
    trusted_directory(TASK_ROOT)
    entry = data["tasks"][task]
    path = task_path(task)
    actual = worktrees()
    exists = present(path) or str(path) in actual
    ref = f"refs/heads/{entry['branch']}"
    head = check_task(entry, records=actual) if exists else output(DEMO, "rev-parse", "--verify", ref)
    require(ancestor(entry["base"], head), "task branch no longer descends from its recorded base")
    if exists:
        require(not Path.cwd().resolve().is_relative_to(path), "run retire from outside the target worktree")
        clean(path)
    main = main_sha()
    if not ancestor(head, main):
        if abandon:
            require(head == entry["base"] or remote_ref(ref) == head,
                    "abandonment requires all task commits to be preserved on origin")
        else:
            require(merged_pr is not None, "task head is unmerged; supply verified --merged-pr or --abandon")
            verify_merged_pr(merged_pr, entry, head, main)
    docker_clear(path)
    if exists:
        git(DEMO, "worktree", "remove", str(path))
    del data["tasks"][task]
    return {"retired": task, "head": head, "branch": entry["branch"]}


def allow_local_demo(root):
    require(root == DEMO, "DEMO requires the original Local UAT checkout")
    with locked(read_only=True) as path:
        pinned(registry(path))


def allow_preview(root):
    require(root.parent == TASK_ROOT, "preview requires a registered task worktree")
    with locked(read_only=True) as path:
        data = registry(path)
        pinned(data)
        entry = data["tasks"].get(root.name)
        require(entry and entry["path"] == str(root), "preview requires a registered task worktree")
        check_task(entry)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=f"workspace {VERSION}")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init")
    init.add_argument("--demo-sha", required=True)
    init.add_argument("--demo-source", required=True)
    commands.add_parser("status")
    commands.add_parser("list")
    check = commands.add_parser("check")
    check.add_argument("task")
    new = commands.add_parser("create")
    new.add_argument("task")
    new.add_argument("--branch", required=True)
    new.add_argument("--base", required=True)
    new.add_argument("--adopt", action="store_true")
    remove = commands.add_parser("retire")
    remove.add_argument("task")
    remove.add_argument("--confirm", required=True)
    disposition = remove.add_mutually_exclusive_group()
    disposition.add_argument("--abandon", action="store_true")
    disposition.add_argument("--merged-pr", type=int)
    args = parser.parse_args()

    try:
        read_only = args.command in {"status", "list", "check"}
        with locked(initialize=args.command == "init", read_only=read_only) as path:
            if args.command == "init":
                if present(path):
                    data = registry(path)
                    pinned(data)
                    require((args.demo_sha, args.demo_source) == (data["demo"]["sha"], data["demo"]["source"]),
                            "existing registry disagrees; keep it for inspection")
                else:
                    data = initial_registry(args.demo_sha, args.demo_source)
                    save(path, data)
                result = data["demo"]
            else:
                data = registry(path)
                pinned(data)
                if args.command == "create":
                    result = create(data, args.task, args.branch, args.base, adopt=args.adopt)
                    save(path, data)
                elif args.command == "retire":
                    result = retire(data, args.task, confirm=args.confirm, abandon=args.abandon, merged_pr=args.merged_pr)
                    save(path, data)
                elif args.command == "check":
                    require(args.task in data["tasks"], "unknown registered task")
                    entry = data["tasks"][args.task]
                    require(Path.cwd().resolve() == Path(entry["path"]), "run check at the registered task root")
                    result = dict(entry, head=check_task(entry))
                else:
                    result = {"registered": data["tasks"], "git_worktrees": worktrees()}
                    if args.command == "status":
                        result.update(registry=str(path), demo=data["demo"], common=data["common"])
        print(json.dumps(result, indent=2, sort_keys=True))
    except (ValueError, OSError, KeyError, RuntimeError) as error:
        print(f"Workspace refused: {error}", file=sys.stderr)
        if args.command in {"create", "retire"}:
            print("Inspect 'workspace list' and 'git worktree list --porcelain' before retrying.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
