#!/usr/bin/env python3
"""Validate required results and receipts from this run only; never query old checks."""
import argparse
import json
import os
import sys
from classify_changes import current, require


def check(evidence, needs, kind):
    expected_event = {"pr": "pull_request", "baseline": "push", "manual": "workflow_dispatch"}[kind]
    require(evidence["context"]["event"] == expected_event, "gate event mismatch")
    risk = evidence["risk"]
    require(risk in {"L1", "L3"}, "invalid or disabled risk tier")
    require(kind != "manual" or risk == "L3", "manual validation must run full engineering")
    expected = {"risk": risk, "candidate": evidence["context"]["candidate"], "binding": evidence["binding"]}
    for job in ("classify", "lightweight"):
        require(needs.get(job, {}).get("result") == "success", f"{job} did not succeed")
        outputs = needs[job].get("outputs", {})
        require(all(outputs.get(key) == value for key, value in expected.items()), f"{job} evidence mismatch")
    full = needs.get("full", {})
    if risk == "L1":
        require(full.get("result") == "skipped", "L1 full-suite state is unexpected")
    else:
        require(full.get("result") == "success", "required full engineering did not succeed")
        for suite in ("install", "scale", "demo"):
            require(full.get("outputs", {}).get(suite + "_candidate") == expected["candidate"] and
                    full.get("outputs", {}).get(suite + "_binding") == expected["binding"],
                    f"missing or mismatched {suite} receipt")
    return dict(kind=kind, risk=risk, candidate=expected["candidate"], binding=expected["binding"],
                context=evidence["context"], result="success", needs=needs)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--kind", required=True, choices=("pr", "baseline", "manual"))
    parser.add_argument("--evidence", required=True)
    args = parser.parse_args()
    result = check(current(), json.loads(os.environ["NEEDS_JSON"]), args.kind)
    with open(args.evidence, "w", encoding="utf-8") as output:
        json.dump(result, output, indent=2, sort_keys=True)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError) as exc:
        sys.exit(f"gate blocked: {exc}")
