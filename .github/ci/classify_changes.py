#!/usr/bin/env python3
"""Fail-closed classification of an event-pinned Git candidate (stdlib only)."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
SHA = re.compile(r"[0-9a-f]{40}")
GOVERNANCE = {
    "AGENTS.md", "docs/CI-STRATEGY.md", "docs/ARCHITECTURE-DECISION-RECORD.md", "docs/DECISIONS.md",
    "docs/ENG-02-WORKSPACE-ISOLATION.md",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def git(root, *args):
    return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=root)


def commit(root, sha):
    require(isinstance(sha, str) and SHA.fullmatch(sha), "invalid or missing SHA")
    require(git(root, "rev-parse", "--verify", sha + "^{commit}").decode().strip() == sha,
            "SHA does not identify the exact commit")
    return sha


def changes(root, before, after, source):
    raw = git(root, "diff", "--raw", "--no-abbrev", "-z", "--no-ext-diff", "--no-textconv",
              "--find-renames", "--find-copies", "--find-copies-harder", before, after, "--")
    fields = raw.split(b"\0")
    require(fields.pop() == b"", "unterminated Git diff")
    result = []
    while fields:
        header = fields.pop(0).decode("ascii").split()
        require(len(header) == 5 and header[0].startswith(":"), "invalid raw diff header")
        old_mode, new_mode, old_blob, new_blob, status = header
        require(re.fullmatch(r"[ACDMRTUXB][0-9]*", status), "invalid diff status")
        count = 2 if status[0] in "RC" else 1
        require(len(fields) >= count, "missing Git diff path")
        paths = [fields.pop(0).decode("utf-8", errors="strict") for _ in range(count)]
        result.append(dict(source=source, status=status, paths=paths,
                           old_mode=old_mode[1:], new_mode=new_mode,
                           old_blob=old_blob, new_blob=new_blob))
    return result


def low_risk(change, allowlist):
    if change["status"][0] not in "ACDMR":
        return False
    if any(mode not in {"000000", "100644"} for mode in
           (change["old_mode"], change["new_mode"])):
        return False
    for path in change["paths"]:
        p = PurePosixPath(path)
        allowed_location = path in {"README.md", "dev/v1/README.md"} or path.startswith("docs/")
        if (not allowed_location or path in GOVERNANCE or path not in allowlist or p.suffix != ".md" or str(p) != path
                or any(part in {".", ".."} for part in p.parts)):
            return False
    return True


def classify(root, event_name, event, env, allowlist):
    require(git(root, "rev-parse", "--is-shallow-repository").strip() == b"false",
            "complete Git history required")
    candidate = commit(root, env.get("GITHUB_SHA"))
    require(git(root, "rev-parse", "HEAD").decode().strip() == candidate, "checkout SHA mismatch")
    repository = env.get("GITHUB_REPOSITORY")
    require(repository and event.get("repository", {}).get("full_name") == repository,
            "event repository mismatch")
    require(re.fullmatch(r"[1-9][0-9]*", env.get("GITHUB_RUN_ID", "")) and
            re.fullmatch(r"[1-9][0-9]*", env.get("GITHUB_RUN_ATTEMPT", "")), "missing run identity")
    context = dict(schema=1, event=event_name, repository=repository, candidate=candidate,
                   tree=git(root, "rev-parse", candidate + "^{tree}").decode().strip(),
                   run_id=env["GITHUB_RUN_ID"], run_attempt=env["GITHUB_RUN_ATTEMPT"], pr=None)
    items = []
    reasons = []
    if event_name == "pull_request":
        pr = event["pull_request"]
        require(pr["base"]["ref"] == "main", "PR must target main")
        number = event.get("number")
        require(type(number) is int and number > 0 and number == pr["number"], "PR number mismatch")
        require(env.get("GITHUB_REF") == f"refs/pull/{number}/merge", "not a PR merge candidate ref")
        base, head = commit(root, pr["base"]["sha"]), commit(root, pr["head"]["sha"])
        parents = git(root, "show", "-s", "--format=%P", candidate).decode().split()
        require(parents == [base, head], "candidate parents differ from event base/head")
        metadata_sha = pr.get("merge_commit_sha")
        require(metadata_sha is None or (isinstance(metadata_sha, str) and SHA.fullmatch(metadata_sha)),
                "invalid advisory merge metadata SHA")
        # GitHub computes mergeability asynchronously. The webhook snapshot may
        # contain null/old merge metadata; GITHUB_SHA and verified parents pin the
        # actual candidate. Never fetch a mutable PR ref or use metadata as checkout.
        context["advisory_merge_commit_sha"] = metadata_sha
        bases = git(root, "merge-base", "--all", base, head).decode().split()
        require(len(bases) == 1, "ambiguous or missing PR merge base")
        context.update(base=base, head=head, merge_base=bases[0], pr=number)
        items += changes(root, bases[0], head, "complete-pr")
        items += changes(root, base, candidate, "candidate-tree")
        require(items and any(i["source"] == "complete-pr" for i in items)
                and any(i["source"] == "candidate-tree" for i in items), "empty PR or candidate diff")
    elif event_name == "push":
        require(event.get("ref") == env.get("GITHUB_REF") == "refs/heads/main", "push must target main")
        require(event.get("after") == candidate and not event.get("deleted"), "push candidate mismatch")
        before = event.get("before")
        context.update(base=before, head=candidate)
        if before == "0" * 40:
            reasons.append("new main ref has no trustworthy before range; force L3")
        else:
            commit(root, before)  # Missing/non-commit before explicitly fails closed.
            require(subprocess.run(["git", "--no-replace-objects", "merge-base", "--is-ancestor", before,
                                    candidate], cwd=root, check=False).returncode == 0,
                    "non-ancestor push range")
            items = changes(root, before, candidate, "push-range")
            require(items, "empty push diff")
    elif event_name == "workflow_dispatch":
        context.update(base=candidate, head=candidate)
        reasons.append("manual validation always forces L3; event inputs cannot lower risk")
    else:
        raise ValueError("unsupported event")
    risk = "L3" if reasons or any(not low_risk(i, allowlist) for i in items) else "L1"
    if not reasons:
        reasons = ["all old/new paths are registered ordinary Markdown regular files" if risk == "L1"
                   else "unregistered path, governance, non-Markdown or unsafe file type requires full suite"]
    evidence = dict(context=context, risk=risk, reasons=reasons, changes=items)
    evidence["binding"] = hashlib.sha256(json.dumps(evidence, sort_keys=True, ensure_ascii=True).encode()).hexdigest()
    return evidence


def current(root=ROOT, env=None):
    env = os.environ if env is None else env
    allowlist = json.loads((root / ".github/ci/doc_paths.json").read_text(encoding="utf-8"))
    require(isinstance(allowlist, list) and all(isinstance(p, str) for p in allowlist), "invalid doc allowlist")
    require(not GOVERNANCE.intersection(allowlist),
            "governance cannot be low risk")
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    return classify(root, env["GITHUB_EVENT_NAME"], event, env, set(allowlist))


def emit(evidence):
    rendered = json.dumps(evidence, ensure_ascii=True, sort_keys=True, indent=2)
    print(rendered)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            for name, value in (("risk", evidence["risk"]), ("candidate", evidence["context"]["candidate"]),
                                ("base", evidence["context"]["base"]), ("binding", evidence["binding"])):
                output.write(f"{name}={value}\n")
    return rendered


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence", type=Path)
    args = parser.parse_args()
    evidence = current()
    rendered = emit(evidence)
    if args.evidence:
        args.evidence.parent.mkdir(parents=True, exist_ok=True)
        args.evidence.write_text(rendered + "\n", encoding="utf-8")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"classification blocked: {exc}")
