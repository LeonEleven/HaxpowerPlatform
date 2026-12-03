"""Exercise workspace isolation using disposable Git repositories and mocked Docker."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import patch

import v1
import workspace as ws


class Workspaces(unittest.TestCase):
    def setUp(self):
        files = ExitStack()
        self.addCleanup(files.close)
        root = Path(files.enter_context(TemporaryDirectory()))
        self.demo = root / "uat"
        self.tasks = root / "tasks"
        self.state = root / "state"
        self.tasks.mkdir()
        self.demo.mkdir()
        for key, value in dict(DEMO=self.demo, TASK_ROOT=self.tasks, STATE=self.state).items():
            files.enter_context(patch.object(ws, key, value))
        self.git(self.demo, "init", "-q", "-b", "main")
        self.git(self.demo, "config", "user.name", "Test")
        self.git(self.demo, "config", "user.email", "test@example.invalid")
        self.git(self.demo, "remote", "add", "origin", ws.ORIGIN)
        (self.demo / "tracked").write_text("tracked\n")
        (self.demo / ".gitignore").write_text(".runtime/\n")
        (self.demo / "apps/haxpower_v1").mkdir(parents=True)
        (self.demo / "dev/v1/container").mkdir(parents=True)
        (self.demo / "apps/haxpower_v1/app.py").write_text("value = 1\n")
        for name in ("versions.lock.json", "demo.py", "v1.py", "compose.yaml"):
            (self.demo / "dev/v1" / name).touch()
        self.git(self.demo, "add", ".")
        self.git(self.demo, "commit", "-qm", "Initial")
        self.base = self.git(self.demo, "rev-parse", "HEAD")
        self.git(self.demo, "update-ref", "refs/remotes/origin/main", self.base)
        self.git(self.demo, "switch", "-q", "--detach", self.base)
        self.source = ws.host_source()
        location = self.demo / "dev/v1/.runtime" / ws.PROJECT
        location.mkdir(mode=0o700, parents=True)
        journal = location / "demo.json"
        journal.write_text(json.dumps({"source": self.source, "owner": {
            "checkout": ws.owner(self.demo), "site": f"{ws.PROJECT}.localhost",
            "project": ws.PROJECT, "database": "hpv1_demo"}}))
        journal.chmod(0o600)
        self.remote = {"refs/heads/main": self.base}
        files.enter_context(patch.object(ws, "remote_ref", side_effect=self.remote.get))
        self.data = ws.initial_registry(self.base, self.source)
        self.branch = "codex/task"
        self.path = self.tasks / "first"

    def git(self, path, *args):
        return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()

    def create(self, task="first", branch=None, *, adopt=False, base=None):
        return ws.create(self.data, task, branch or self.branch, base or self.base, adopt=adopt)

    def retire(self, **overrides):
        return ws.retire(self.data, "first", **({"confirm": "first", "abandon": False, "merged_pr": None} | overrides))

    def test_create_checks_base_and_isolates_sources(self):
        before = ws.host_source()
        result = self.create()
        self.assertEqual(result["head"], self.base)
        self.assertEqual(ws.check_task(self.data["tasks"]["first"]), self.base)
        (self.path / "apps/haxpower_v1/app.py").write_text("value = 2\n")
        self.assertEqual(ws.host_source(), before)
        self.assertFalse((self.path / "dev/v1/.runtime").exists())
        self.assertEqual(self.git(self.demo, "rev-parse", "HEAD"), self.base)

    def test_duplicate_task_directory_and_branches(self):
        self.path.mkdir()
        with self.assertRaisesRegex(ValueError, "target exists"):
            self.create()
        self.path.rmdir()
        self.git(self.demo, "branch", self.branch, self.base)
        with self.assertRaisesRegex(ValueError, "branch already exists"):
            self.create()
        self.git(self.demo, "branch", "-d", self.branch)
        self.remote[f"refs/heads/{self.branch}"] = self.base
        with self.assertRaisesRegex(ValueError, "branch already exists"):
            self.create()
        del self.remote[f"refs/heads/{self.branch}"]
        self.create()
        with self.assertRaisesRegex(ValueError, "already registered"):
            self.create(branch="codex/alternative")
        with self.assertRaisesRegex(ValueError, "already registered"):
            self.create(task="second")

    def test_wrong_root_common_directory_and_origin(self):
        with self.assertRaisesRegex(ValueError, "checkout root differs"):
            ws.identify(self.demo / "dev")
        foreign = self.tasks / "foreign"
        subprocess.check_call(["git", "clone", "-q", str(self.demo), str(foreign)])
        self.git(foreign, "remote", "set-url", "origin", ws.ORIGIN)
        with self.assertRaisesRegex(ValueError, "common Git directory differs"):
            ws.identify(foreign)
        self.git(self.demo, "remote", "set-url", "--push", "origin", "https://example.invalid/other.git")
        with self.assertRaisesRegex(ValueError, "origin differs"):
            ws.identify(self.demo)

    def test_path_escape_and_symlink(self):
        for name in ("../uat", "first/another", "-arg", "FIRST", "foo..bar"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "task identifier"):
                self.create(task=name)
        self.path.symlink_to(self.demo, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "unsafe or symbolic path"):
            self.create()

    def test_changed_remote_main_requires_explicit_recheck(self):
        self.remote["refs/heads/main"] = "a" * 40
        with self.assertRaisesRegex(ValueError, "remote main changed"):
            self.create()
        self.remote["refs/heads/main"] = self.base
        with self.assertRaisesRegex(ValueError, "selected base differs"):
            self.create(base="a" * 40)

    def test_partial_create_requires_explicit_pristine_adoption(self):
        with patch.object(ws, "clean", side_effect=OSError("injected after creation")):
            with self.assertRaisesRegex(OSError, "injected"):
                self.create()
        self.assertTrue(self.path.is_dir())
        self.assertNotIn("first", self.data["tasks"])
        with self.assertRaisesRegex(ValueError, "target exists"):
            self.create()
        self.create(adopt=True)
        self.assertIn("first", self.data["tasks"])

    def test_registry_schema_mode_and_symlinks(self):
        with ws.locked(initialize=True) as state:
            ws.save(state, self.data)
            self.assertEqual(ws.registry(state), self.data)
            for invalid in (dict(self.data, schema=8), dict(self.data, schema=True), dict(self.data, origin="wrong")):
                ws.save(state, invalid)
                with self.assertRaises(ValueError):
                    ws.registry(state)
            state.write_text("{")
            with self.assertRaises(json.JSONDecodeError):
                ws.registry(state)
            state.chmod(0o644)
            with self.assertRaisesRegex(ValueError, "ownership, type or mode"):
                ws.registry(state)
            state.rename(self.state / "old")
            state.symlink_to(self.state / "old")
            with self.assertRaisesRegex(ValueError, "unsafe or symbolic"):
                ws.registry(state)
        self.state.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "ownership, type or mode"), ws.locked():
            self.fail("insecure state directory was accepted")

    def test_concurrent_registry_lock_serializes_updates(self):
        waiting = Event()
        acquired = Event()
        def competing():
            waiting.set()
            with ws.locked(read_only=True) as state:
                self.observed = ws.registry(state)
                acquired.set()
        with ws.locked(initialize=True) as path:
            worker = Thread(target=competing, daemon=True)
            worker.start()
            self.assertTrue(waiting.wait(2))
            self.assertFalse(acquired.wait(0.1))
            ws.save(path, self.data)
        worker.join(2)
        self.assertTrue(acquired.is_set())
        self.assertEqual(self.observed, self.data)

    def test_retire_refuses_local_content_and_resources(self):
        self.create()
        with self.assertRaisesRegex(ValueError, "explicit retirement"):
            ws.retire(self.data, "first", confirm="", abandon=False, merged_pr=None)
        for name in ("tracked", "unknown", ".runtime/secret"):
            target = self.path / name
            existed = target.exists()
            if not target.parent.exists():
                target.parent.mkdir()
            target.write_text("changed\n")
            with self.assertRaisesRegex(ValueError, "untracked/ignored content"):
                self.retire()
            if existed:
                self.git(self.path, "restore", name)
            else:
                target.unlink()
                if target.parent != self.path:
                    target.parent.rmdir()
        (self.path / "unknown").mkdir()
        with self.assertRaisesRegex(ValueError, "untracked directory"):
            self.retire()
        (self.path / "unknown").rmdir()
        with patch.object(ws, "docker_clear", side_effect=ValueError("task still owns Docker resources")):
            with self.assertRaisesRegex(ValueError, "Docker resources"):
                self.retire()
        with patch.object(ws, "docker_clear"):
            self.retire()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.git(self.demo, "rev-parse", self.branch), self.base)

    def test_retire_rejects_unmerged_and_unpushed_head(self):
        self.create()
        self.git(self.path, "commit", "--allow-empty", "-qm", "Task")
        with self.assertRaisesRegex(ValueError, "head is unmerged"):
            self.retire()
        with self.assertRaisesRegex(ValueError, "preserved on origin"):
            ws.retire(self.data, "first", confirm="first", abandon=True, merged_pr=None)
        self.remote[f"refs/heads/{self.branch}"] = self.git(self.path, "rev-parse", "HEAD")
        with patch.object(ws, "docker_clear"):
            ws.retire(self.data, "first", confirm="first", abandon=True, merged_pr=None)
        self.assertFalse(self.path.exists())

    def test_retirement_can_reconcile_after_git_removes_worktree(self):
        self.create()
        self.git(self.demo, "worktree", "remove", str(self.path))
        with patch.object(ws, "docker_clear"):
            self.retire()
        self.assertNotIn("first", self.data["tasks"])

    def test_docker_label_and_path_refuse_retirement(self):
        endpoint = "unix:///var/run/docker.sock\n"
        result = lambda stdout: subprocess.CompletedProcess([], 0, stdout, "")
        with patch.dict(os.environ, {}, clear=True):
            with patch.object(ws.subprocess, "run", side_effect=[result(endpoint), result("owned\n")]):
                with self.assertRaisesRegex(ValueError, "still owns Docker resources"):
                    ws.docker_clear(self.path)
            item = json.dumps([{"Type": "bind", "Source": str(self.path / "source")}]) + " null\n"
            with patch.object(ws.subprocess, "run", side_effect=[
                    result(endpoint), result(""), result(""), result(""), result("id\n"), result(item)]):
                with self.assertRaisesRegex(ValueError, "still references the task path"):
                    ws.docker_clear(self.path)

    def test_demo_guard_requires_pinned_root_and_current_source(self):
        self.create()
        with ws.locked(initialize=True) as state:
            ws.save(state, self.data)
        ws.allow_local_demo(self.demo)
        with self.assertRaisesRegex(ValueError, "original Local UAT"):
            ws.allow_local_demo(self.path)
        (self.demo / "apps/haxpower_v1/local.py").touch()
        with self.assertRaisesRegex(ValueError, "host source fingerprint"):
            ws.allow_local_demo(self.demo)

    def test_cli_rejects_demo_init_without_consulting_docker(self):
        self.create()
        with (patch.object(v1, "ROOT", self.path), patch.object(sys, "argv", ["v1.py", "demo", "init"]),
              patch.dict(os.environ, {}, clear=True), patch.object(v1.Project, "run") as run):
            self.assertEqual(v1.main(), 1)
            run.assert_not_called()

    def test_preview_target_requires_owned_loopback_and_running_web(self):
        self.create()
        with ws.locked(initialize=True) as state:
            ws.save(state, self.data)
        settings = dict(HP_V1_PROJECT="haxpower-v1-ci-123-1", HP_V1_WEB_PORT="8123", HP_V1_SOCKET_PORT="9123")
        with (patch.object(v1, "ROOT", self.path), patch.object(v1, "options", return_value=settings),
              patch.object(v1.Project, "config"), patch.object(v1.Project, "resources") as resources):
            for target in ("http://127.0.0.1:8102", "http://haxpower-v1-demo.localhost:8102",
                           "http://localhost:8123", "http://127.0.0.1:8123/"):
                with self.subTest(target=target), self.assertRaisesRegex(ValueError, "preview target"):
                    v1.preview_target(target)
            resources.assert_not_called()
            settings["HP_V1_SOCKET_PORT"] = "9102"
            with self.assertRaisesRegex(ValueError, "non-UAT ports"):
                v1.preview_target("http://127.0.0.1:8123")
            settings["HP_V1_SOCKET_PORT"] = "9123"
            resources.return_value = {}
            with self.assertRaisesRegex(ValueError, "running Web"):
                v1.preview_target("http://127.0.0.1:8123")
            resources.return_value = {"id": {
                "State": {"Running": True}, "Config": {"Labels": {"com.docker.compose.service": "web"}},
                "NetworkSettings": {"Ports": {"8123/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8123"}]}}}}
            self.assertEqual(v1.preview_target("http://127.0.0.1:8123")["host"],
                             "haxpower-v1-ci-123-1.localhost")
