"""Resolve explicitly supported V1 Compose identities."""

import re


DEMO_PROJECT = "haxpower-v1-demo"
DEMO_SITE = f"{DEMO_PROJECT}.localhost"
DEMO_DATABASE = "hpv1_demo"
DEMO_PORTS = ("8102", "9102")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def identity(project, *, demo=False):
    if demo:
        require(project == DEMO_PROJECT, "unexpected DEMO Compose project")
        return DEMO_SITE, DEMO_DATABASE
    if project == "haxpower-v1-dev":
        return f"{project}.localhost", "hpv1_dev"
    match = re.fullmatch(r"haxpower-v1-ci-([1-9][0-9]{0,19})-([1-9][0-9]{0,5})", project)
    require(match is not None, "unknown Compose project")
    run, attempt = match.groups()
    return f"{project}.localhost", f"hpv1_ci_{run}_{attempt}"
