#!/usr/bin/env python3
"""Manage the registered Local UAT version from an installed controller."""

import argparse
import json
from pathlib import Path
import sys


VERSION = "1"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=f"uat {VERSION}")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("status")
    plan = commands.add_parser("plan")
    plan.add_argument("--target", required=True)
    apply = commands.add_parser("apply")
    apply.add_argument("--plan", required=True)
    apply.add_argument("--confirm", required=True)
    for action in ("recover-plan", "recover"):
        recovery = commands.add_parser(action)
        recovery.add_argument("--transition", required=True)
        if action == "recover":
            recovery.add_argument("--rollback", action="store_true", required=True)
            recovery.add_argument("--confirm", required=True)
            recovery.add_argument("--save-current", action="store_true")
    args = parser.parse_args()

    import workspace as ws
    from uat_upgrade.controller import Controller
    from uat_upgrade.state import identifier

    script = Path(sys.argv[0]).absolute()
    name = script.name
    ws.require(sys.flags.isolated and script.parent == ws.STATE and name.startswith("uat-")
               and name.endswith(".pyz") and ws.hex_string(name[4:-4], 40), "use the versioned installed UAT controller")
    ws.private(ws.canonical(script).lstat(), 0o700)
    controller = Controller(start=args.action == "plan")
    if args.action == "status":
        result = controller.status()
    elif args.action == "plan":
        ws.require(ws.hex_string(args.target, 40), "target must be a full Git commit SHA")
        result = controller.plan(args.target)
    elif args.action == "apply":
        result = controller.apply(identifier(args.plan), args.confirm)
    elif args.action == "recover-plan":
        result = controller.recover_plan(identifier(args.transition))
    else:
        result = controller.recover(identifier(args.transition), args.confirm, save_current=args.save_current)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except ValueError as error:
        sys.exit(f"UAT blocked: {error}")
    except (OSError, KeyError, TypeError, ImportError):
        sys.exit("UAT blocked: missing or invalid local state, dependency or connection")
