"""Online, candidate-bound admission. Recovery never calls this module."""

import hashlib
import io
import json
import subprocess
import zipfile

import workspace as ws
from classify_changes import GOVERNANCE, changes, low_risk

from .contract import PROTOCOL, blob, entries


WORKFLOWS = {"pull_request": (424590747, "v1-engineering.yml"),
             "push": (437246042, "v1-baseline.yml")}
ACTIONS_APP = 15368
RESULTS = {"pull_request": ("v1-required-gate", "pr-gate", "pr"),
           "push": ("v1-baseline-result", "baseline-or-manual-result", "baseline")}
FULL = {"full / isolated-install-and-migrate", "full / opening-scale-and-restore",
        "full / persistent-demo-lifecycle"}
LIGHT_REASON = "all old/new paths are registered ordinary Markdown regular files"
FULL_REASON = "unregistered path, governance, non-Markdown or unsafe file type requires full suite"


def decode(content):
    return json.loads(content, object_pairs_hook=ws.unique_object)


class GitHub:
    @staticmethod
    def bytes(path):
        try:
            return subprocess.run(
                ["gh", "api", "--hostname", "github.com", f"repos/{ws.REPOSITORY}/{path}"],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=90,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            raise ValueError("unable to read trusted GitHub evidence") from None

    def get(self, path):
        return decode(self.bytes(path))

    def artifact(self, run, attempt, name):
        name = f"{name}-{run}-{attempt}"
        response = self.get(f"actions/runs/{run}/artifacts?name={name}")
        matches = [item for item in response["artifacts"] if item["name"] == name and not item["expired"]]
        ws.require(len(matches) == 1, "required GitHub receipt is missing or expired")
        meta = matches[0]
        content = self.bytes(f"actions/artifacts/{meta['id']}/zip")
        ws.require(len(content) <= 4_000_000
                   and meta.get("digest") == "sha256:" + hashlib.sha256(content).hexdigest(),
                   "GitHub receipt archive digest differs")
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            members = archive.infolist()
            ws.require(len(members) == 1 and members[0].filename == "gate.json"
                       and 0 < members[0].file_size <= 1_000_000, "invalid GitHub gate archive")
            return decode(archive.read(members[0]))


def verify_receipt(receipt, run, event, head, tree):
    gate, _, kind = RESULTS[event]
    context = receipt["context"]
    risk = receipt["risk"]
    candidate, binding = receipt["candidate"], receipt["binding"]
    ws.require(receipt["result"] == "success" and receipt["kind"] == kind and risk in {"L1", "L3"}
               and ws.hex_string(candidate, 40) and ws.hex_string(binding, 64)
               and (context["event"], context["repository"], context["schema"], context["tree"],
                    context["head"], context["candidate"], context["run_id"], context["run_attempt"])
               == (event, ws.REPOSITORY, 1, tree, head, candidate, str(run["id"]), str(run["run_attempt"])),
               "wrong gate event, run, attempt or candidate")
    for name in ("classify", "lightweight"):
        job = receipt["needs"][name]
        ws.require(job["result"] == "success" and all(job["outputs"].get(key) == value for key, value in
                   {"risk": risk, "binding": binding, "candidate": candidate}.items()), "invalid lightweight receipt")
    full = receipt["needs"]["full"]
    if risk == "L1":
        ws.require(full["result"] == "skipped", "L1 full suite status differs")
    else:
        ws.require(full["result"] == "success" and all(
            (full["outputs"].get(f"{name}_candidate"), full["outputs"].get(f"{name}_binding")) == (candidate, binding)
            for name in ("install", "scale", "demo")), "missing full engineering receipt")
    return gate


def github_run(api, event, head, tree, branch):
    workflow, filename = WORKFLOWS[event]
    found = api.get(f"actions/workflows/{workflow}/runs?event={event}&head_sha={head}&per_page=100")
    ws.require(0 < found["total_count"] <= 100, "missing or ambiguous workflow runs")
    matching = [item for item in found["workflow_runs"] if item["head_branch"] == branch]
    ws.require(matching, "missing workflow run for exact branch and commit")
    latest = max(matching, key=lambda item: item["id"])
    run = api.get(f"actions/runs/{latest['id']}")
    ws.require((run["id"], run["run_attempt"]) == (latest["id"], latest["run_attempt"])
               and (run["workflow_id"], run["path"], run["head_sha"], run["head_branch"], run["event"],
                    run["status"], run["conclusion"], run["repository"]["full_name"], run["head_repository"]["full_name"])
               == (workflow, f".github/workflows/{filename}", head, branch, event, "completed", "success",
                   ws.REPOSITORY, ws.REPOSITORY), "workflow identity or success differs")
    return run


def gate(api, run, event, head, tree):
    run_id, attempt = run["id"], run["run_attempt"]
    receipt = api.artifact(run_id, attempt, RESULTS[event][1])
    name = verify_receipt(receipt, run, event, head, tree)
    jobs = api.get(f"actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100")
    expected = {name, "classify", "lightweight"}
    if receipt["risk"] == "L3":
        expected |= FULL
    else:
        expected.add("full")
    by_name = {job["name"]: job for job in jobs["jobs"]}
    ws.require(len(by_name) == jobs["total_count"] == len(jobs["jobs"]) and by_name.keys() == expected,
               "unexpected GitHub workflow jobs")
    for job_name, job in by_name.items():
        ws.require(job["run_id"] == run_id and job["head_sha"] == head and job["status"] == "completed"
                   and job["conclusion"] == ("skipped" if job_name == "full" else "success"),
                   "GitHub attempt job did not succeed")
    url = by_name[name]["check_run_url"]
    prefix = f"https://api.github.com/repos/{ws.REPOSITORY}/"
    ws.require(url.startswith(prefix) and url[len(prefix):].startswith("check-runs/"), "unexpected Actions check source")
    check = api.get(url[len(prefix):])
    ws.require(check["app"]["id"] == ACTIONS_APP and check["name"] == name and check["head_sha"] == head
               and check["details_url"] == by_name[name]["html_url"] and check["conclusion"] == "success",
               "required gate was not issued by the expected GitHub Actions job")
    return receipt


def parent(root, sha):
    values = ws.output(root, "show", "-s", "--format=%P", sha).split()
    ws.require(values, "main target has no parent")
    return values[0]


def classification(root, receipt, target, *, pr=False):
    ctx = receipt["context"]
    allowlist = decode(blob(root, target, ".github/ci/doc_paths.json"))
    ws.require(isinstance(allowlist, list) and all(isinstance(path, str) for path in allowlist)
               and not GOVERNANCE.intersection(allowlist), "invalid document classification allowlist")
    if pr:
        merge_bases = ws.output(root, "merge-base", "--all", ctx["base"], ctx["head"]).split()
        ws.require(merge_bases == [ctx["merge_base"]], "PR merge base differs")
        complete = changes(root, ctx["merge_base"], ctx["head"], "complete-pr")
        candidate = changes(root, ctx["base"], target, "candidate-tree")
        ws.require(complete and candidate, "empty PR change set")
        items = complete + candidate
    else:
        ws.require(ctx["base"] == parent(root, target), "unsupported multi-commit push or incorrect main base")
        items = changes(root, ctx["base"], target, "push-range")
        ws.require(items, "empty main change set")
    light = all(low_risk(item, set(allowlist)) for item in items)
    evidence = dict(context=ctx, risk="L1" if light else "L3", changes=items,
                    reasons=[LIGHT_REASON if light else FULL_REASON])
    computed = hashlib.sha256(json.dumps(evidence, sort_keys=True, ensure_ascii=True).encode()).hexdigest()
    ws.require(computed == receipt["binding"] and evidence["risk"] == receipt["risk"],
               "Git changes do not match classified receipt binding")
    return evidence["risk"]


def merged_evidence(root, api, target):
    sha = target["sha"]
    pulls = api.get(f"commits/{sha}/pulls")
    matches = [item for item in pulls if item["merge_commit_sha"] == sha]
    ws.require(len(matches) == 1, "target has no unique merged pull request")
    pr = api.get(f"pulls/{matches[0]['number']}")
    ws.require(pr["merged"] is True and pr["state"] == "closed" and pr["merge_commit_sha"] == sha
               and pr["base"]["ref"] == "main" and pr["base"]["repo"]["full_name"] == ws.REPOSITORY
               and pr["head"]["repo"]["full_name"] == ws.REPOSITORY, "target PR is not merged into trusted main")
    head = pr["head"]["sha"]
    pr_run = github_run(api, "pull_request", head, target["tree"], pr["head"]["ref"])
    pr_gate = gate(api, pr_run, "pull_request", head, target["tree"])
    context = pr_gate["context"]
    base = parent(root, sha)
    ws.require(context["pr"] == pr["number"] and context["base"] == base, "PR number or merge parent differs")
    candidate = api.get(f"git/commits/{context['candidate']}")
    ws.require(candidate["sha"] == context["candidate"] and candidate["tree"]["sha"] == target["tree"]
               and [p["sha"] for p in candidate["parents"]] == [base, head], "tested PR merge tree or parents differ")
    main_run = github_run(api, "push", sha, target["tree"], "main")
    main_gate = gate(api, main_run, "push", sha, target["tree"])
    ws.require(main_gate["candidate"] == sha, "main gate candidate is not the target")
    risks = classification(root, pr_gate, sha, pr=True), classification(root, main_gate, sha)
    ws.require(risks[0] == risks[1], "PR and main engineering levels differ")
    return {"risk": risks[0], "pr": pr["number"], "pr_gate": pr_gate, "main_gate": main_gate}


def admit(root, target, api=None):
    api = GitHub() if api is None else api
    remote = api.get("git/ref/heads/main")
    main = remote["object"]["sha"]
    ws.require(remote["ref"] == "refs/heads/main" and remote["object"]["type"] == "commit"
               and ws.hex_string(main, 40) and main == ws.remote_ref("refs/heads/main")
               and main == ws.output(root, "rev-parse", "refs/remotes/origin/main"),
               "trusted main evidence differs; fetch origin before planning")
    history = ws.output(root, "rev-list", "--first-parent", main).splitlines()
    ws.require(target["sha"] in history, "target is outside trusted main first-parent history")
    evidence = merged_evidence(root, api, target)
    if evidence["risk"] == "L3":
        return {"target": evidence, "inherited": None}
    from .contract import version

    allow = set(decode(blob(root, target["sha"], ".github/ci/doc_paths.json")))
    seen = [target["sha"]]
    for sha in history[history.index(target["sha"]) + 1:]:
        successor = seen[-1]
        ws.require(all(low_risk(item, allow) for item in changes(root, sha, successor, "inheritance")),
                   "intermediate change is outside the registered L1 document scope")
        earlier = merged_evidence(root, api, version(root, sha))
        if earlier["risk"] == "L3":
            ws.require(all(low_risk(item, allow) for item in changes(root, sha, target["sha"], "inheritance"))
                       and entries(root, sha, PROTOCOL) == entries(root, target["sha"], PROTOCOL),
                       "cumulative L1 range changed the engineering contract")
            return {"target": evidence, "inherited": {"sha": sha, "range": seen, "evidence": earlier}}
        seen.append(sha)
    raise ValueError("no verified preceding L3 baseline")
