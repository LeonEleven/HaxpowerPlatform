import copy
import fcntl
import json
import os
import signal
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from classify_changes import changes, classify, low_risk
from check_gate import check
from check_docs import anchors, exceptions, links, prose, scan, state_checks
from demo_suite import hosted, verify_cli_owner

CI = Path(__file__).resolve().parents[1]
ROOT = CI.parents[1]


class Repository(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.email', 'ci@example.invalid')
        self.git('config', 'user.name', 'CI test')
        self.write('README.md', '# Root\n')
        self.write('docs/a.md', '# 文档\n')
        self.write('apps/core.py', 'value = 1\n')
        self.base = self.save('base')
        self.git('switch', '-q', '-c', 'feature')
        self.allow = {'README.md', 'docs/a.md', 'docs/b.md'}

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.root, stderr=subprocess.DEVNULL).decode().strip()

    def write(self, path, text):
        destination = self.root / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(text, encoding='utf-8')

    def save(self, message):
        self.git('add', '.')
        self.git('commit', '-qm', message)
        return self.git('rev-parse', 'HEAD')

    def candidate(self):
        head = self.git('rev-parse', 'HEAD')
        self.git('switch', '-q', 'main')
        self.git('merge', '-q', '--no-ff', 'feature', '-m', 'candidate')
        candidate = self.git('rev-parse', 'HEAD')
        event = dict(number=7, repository={'full_name': 'owner/repo'}, pull_request=dict(
            number=7, base={'ref': 'main', 'sha': self.base}, head={'sha': head}, merge_commit_sha=candidate))
        env = dict(GITHUB_SHA=candidate, GITHUB_REPOSITORY='owner/repo', GITHUB_REF='refs/pull/7/merge',
                   GITHUB_RUN_ID='100', GITHUB_RUN_ATTEMPT='1')
        return event, env

    def result(self):
        event, env = self.candidate()
        return classify(self.root, 'pull_request', event, env, self.allow)

    def test_docs_l1_and_deleted_docs(self):
        self.write('README.md', '# Root\nupdate\n')
        (self.root / 'docs/a.md').unlink()
        self.save('docs')
        self.assertEqual(self.result()['risk'], 'L1')

    def test_full_pr_even_when_last_commit_is_docs(self):
        self.write('apps/core.py', 'value = 2\n')
        self.save('business')
        self.write('README.md', '# Final docs\n')
        self.save('docs last')
        evidence = self.result()
        self.assertEqual(evidence['risk'], 'L3')
        self.assertTrue(any('apps/core.py' in item['paths'] for item in evidence['changes']))

    def test_new_unregistered_markdown_is_high(self):
        self.write('docs/new-governance.md', '# Rules\n')
        self.save('new')
        self.assertEqual(self.result()['risk'], 'L3')

    def test_python_inside_docs_is_high(self):
        self.write('docs/run.py', 'print(1)\n')
        self.save('new')
        self.assertEqual(self.result()['risk'], 'L3')

    def test_symlink_replacement_is_high(self):
        (self.root / 'README.md').unlink()
        (self.root / 'README.md').symlink_to('apps/core.py')
        self.save('type change')
        self.assertEqual(self.result()['risk'], 'L3')

    def test_executable_markdown_is_high(self):
        (self.root / 'README.md').chmod(0o755)
        self.save('chmod')
        self.assertEqual(self.result()['risk'], 'L3')

    def test_core_renamed_to_docs_checks_old_path(self):
        self.git('mv', 'apps/core.py', 'docs/b.md')
        self.save('move')
        result = self.result()
        self.assertEqual(result['risk'], 'L3')
        self.assertTrue(any(i['status'].startswith('R') and i['paths'] == ['apps/core.py', 'docs/b.md']
                            for i in result['changes']))

    def test_core_delete_high(self):
        (self.root / 'apps/core.py').unlink()
        self.save('delete')
        self.assertEqual(self.result()['risk'], 'L3')

    def test_copy_checks_source(self):
        self.write('docs/b.md', (self.root / 'apps/core.py').read_text())
        self.save('copy')
        evidence = self.result()
        self.assertEqual(evidence['risk'], 'L3')
        self.assertTrue(any(i['status'].startswith('C') for i in evidence['changes']))

    def test_nul_parsing_handles_newline_tab_unicode_paths(self):
        self.write('docs/中文\n\tname.md', '# doc\n')
        self.save('strange filename')
        result = self.result()
        self.assertEqual(result['risk'], 'L3')
        self.assertTrue(any('docs/中文\n\tname.md' in i['paths'] for i in result['changes']))

    def test_submodule_mode_high(self):
        self.git('update-index', '--add', '--cacheinfo', '160000,' + self.base + ',docs/b.md')
        self.git('commit', '-qm', 'gitlink')
        self.assertEqual(self.result()['risk'], 'L3')

    def test_governance_paths_high(self):
        for path in ['AGENTS.md', 'docs/CI-STRATEGY.md', 'docs/ARCHITECTURE-DECISION-RECORD.md', 'docs/DECISIONS.md', '.github/ci/classify_changes.py',
                     '.github/workflows/v1-engineering.yml', 'manifest.json', '.gitignore',
                     'apps/haxpower_v1/page.tsx', 'frontend/index.html', 'dev/v1/test_x.py']:
            with self.subTest(path=path):
                self.assertFalse(low_risk(dict(status='A', paths=[path], old_mode='000000', new_mode='100644'), self.allow))

    def test_allowlist_cannot_expand_beyond_documentation_locations(self):
        for path in [".github/policy.md", "apps/haxpower_v1/notes.md", "dev/v1/tool.md",
                     "frontend/notes.md", "docs/../.github/policy.md", "docs/CI-STRATEGY.md"]:
            change = dict(status="A", paths=[path], old_mode="000000", new_mode="100644")
            with self.subTest(path=path):
                self.assertFalse(low_risk(change, {path}))

    def test_mismatched_sha_and_parents_fail(self):
        self.write('README.md', '# New\n')
        self.save('docs')
        event, env = self.candidate()
        for field in ['base', 'head']:
            bad = copy.deepcopy(event)
            bad['pull_request'][field]['sha'] = self.base
            if field == 'base':
                bad['pull_request'][field]['sha'] = env['GITHUB_SHA']
            with self.subTest(field=field), self.assertRaises(ValueError):
                classify(self.root, 'pull_request', bad, env, self.allow)
        bad_env = dict(env, GITHUB_SHA=self.base)
        with self.assertRaises(ValueError):
            classify(self.root, 'pull_request', event, bad_env, self.allow)
        event['pull_request']['merge_commit_sha'] = 'invalid'
        with self.assertRaises(ValueError):
            classify(self.root, 'pull_request', event, env, self.allow)

    def test_async_merge_metadata_does_not_override_pinned_candidate(self):
        self.write("README.md", "# New\n")
        self.save("docs")
        event, env = self.candidate()
        for metadata in [None, self.base]:
            event["pull_request"]["merge_commit_sha"] = metadata
            evidence = classify(self.root, "pull_request", event, env, self.allow)
            self.assertEqual(evidence["risk"], "L1")
            self.assertEqual(evidence["context"]["candidate"], env["GITHUB_SHA"])
            self.assertEqual(evidence["context"]["advisory_merge_commit_sha"], metadata)
            with self.assertRaises(ValueError):
                classify(self.root, "pull_request", event, dict(env, GITHUB_SHA=self.base), self.allow)

    def test_candidate_tree_separately_checked(self):
        self.write('README.md', '# New\n')
        head = self.save('docs')
        # A fabricated merge tree includes an additional core change; union must be L3.
        self.write('apps/core.py', 'value = 99\n')
        self.git('add', '.')
        tree = self.git('write-tree')
        candidate = self.git('commit-tree', tree, '-p', self.base, '-p', head, '-m', 'different tree')
        self.git('checkout', '-q', candidate)
        event = dict(number=7, repository={'full_name':'owner/repo'}, pull_request=dict(
            number=7, base={'ref':'main','sha':self.base}, head={'sha':head}, merge_commit_sha=candidate))
        env = dict(GITHUB_SHA=candidate,GITHUB_REPOSITORY='owner/repo',GITHUB_REF='refs/pull/7/merge',
                   GITHUB_RUN_ID='100',GITHUB_RUN_ATTEMPT='1')
        result = classify(self.root,'pull_request',event,env,self.allow)
        self.assertEqual(result['risk'],'L3')
        self.assertTrue(any(i['source']=='candidate-tree' and i['paths']==['apps/core.py'] for i in result['changes']))

    def test_run_attempt_and_pr_identity_change_binding(self):
        self.write("README.md", "# New\n")
        self.save("docs")
        event, env = self.candidate()
        original = classify(self.root, "pull_request", event, env, self.allow)
        for key in ["GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"]:
            changed = classify(self.root, "pull_request", event, dict(env, **{key: "2"}), self.allow)
            self.assertNotEqual(original["binding"], changed["binding"])
        for key, value in [("GITHUB_REPOSITORY", "other/repo"), ("GITHUB_REF", "refs/pull/8/merge")]:
            with self.assertRaises(ValueError):
                classify(self.root, "pull_request", event, dict(env, **{key: value}), self.allow)

    def test_empty_pr_fails(self):
        self.git('commit', '--allow-empty', '-qm', 'empty')
        with self.assertRaises(ValueError):
            self.result()

    def test_missing_and_shallow_history_fails(self):
        self.write('README.md', '# New\n')
        self.save('docs')
        event, env = self.candidate()
        bad = copy.deepcopy(event)
        bad['pull_request']['head']['sha'] = '1' * 40
        with self.assertRaises(subprocess.CalledProcessError):
            classify(self.root,'pull_request',bad,env,self.allow)
        self.git('clone', '-q', '--depth=1', self.root.as_uri(), str(self.root / 'shallow'))
        with self.assertRaises(ValueError):
            classify(self.root / 'shallow','pull_request',event,env,self.allow)

    def test_push_multiple_commits_and_bad_before(self):
        self.write('apps/core.py','value = 2\n')
        self.save('business')
        self.write('README.md','# New\n')
        after = self.save('docs')
        event = dict(repository={'full_name':'owner/repo'},ref='refs/heads/main',before=self.base,after=after)
        env = dict(GITHUB_SHA=after,GITHUB_REPOSITORY='owner/repo',GITHUB_REF='refs/heads/main',
                   GITHUB_RUN_ID='100',GITHUB_RUN_ATTEMPT='1')
        self.assertEqual(classify(self.root,'push',event,env,self.allow)['risk'],'L3')
        event['before']='0'*40
        self.assertEqual(classify(self.root,'push',event,env,self.allow)['risk'],'L3')
        event['before']='f'*40
        with self.assertRaises(subprocess.CalledProcessError):
            classify(self.root,'push',event,env,self.allow)
        event['before']=after
        with self.assertRaises(ValueError):
            classify(self.root,'push',event,env,self.allow)

    def test_manual_forces_full_despite_inputs(self):
        event = dict(repository={'full_name':'owner/repo'},inputs={'risk':'L1'})
        env = dict(GITHUB_SHA=self.base,GITHUB_REPOSITORY='owner/repo',GITHUB_REF='refs/heads/main',
                   GITHUB_RUN_ID='100',GITHUB_RUN_ATTEMPT='1')
        self.assertEqual(classify(self.root,'workflow_dispatch',event,env,self.allow)['risk'],'L3')
        with self.assertRaises(ValueError):
            classify(self.root,'pull_request_target',event,env,self.allow)


class Gate(unittest.TestCase):
    def evidence(self, risk='L3'):
        return dict(risk=risk,binding='binding',context=dict(event='pull_request',candidate='a'*40,run_id='100'))

    def needs(self, risk='L3'):
        outputs=dict(risk=risk,candidate='a'*40,binding='binding')
        return dict(classify=dict(result='success',outputs=outputs.copy()),
                    lightweight=dict(result='success',outputs=outputs.copy()),
                    full=dict(result='success' if risk=='L3' else 'skipped', outputs=dict(
                        install_candidate='a'*40,scale_candidate='a'*40,demo_candidate='a'*40,
                        install_binding='binding',scale_binding='binding',demo_binding='binding')))

    def test_success_l3_and_legal_l1_skips(self):
        for risk in ['L1','L3']:
            self.assertEqual(check(self.evidence(risk),self.needs(risk),'pr')['result'],'success')

    def test_every_required_job_fails_closed(self):
        for job in ['classify','lightweight','full']:
            for outcome in ['failure','skipped','cancelled','timed_out',None,'']:
                needs=self.needs()
                needs[job]['result']=outcome
                with self.subTest(job=job,outcome=outcome),self.assertRaises(ValueError):
                    check(self.evidence(),needs,'pr')
            needs=self.needs()
            del needs[job]
            with self.assertRaises(ValueError):
                check(self.evidence(),needs,'pr')

    def test_invalid_missing_disabled_tiers(self):
        for risk in ['L2','L4','',None]:
            with self.subTest(risk=risk),self.assertRaises(ValueError):
                check(self.evidence(risk),self.needs(),'pr')

    def test_demo_acceptance_requires_an_isolated_hosted_workspace(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            temp = work / "_temp"
            temp.mkdir()
            root = work / "HaxpowerPlatform/HaxpowerPlatform"
            (root / ".git").mkdir(parents=True)
            correct = dict(GITHUB_ACTIONS="true", RUNNER_ENVIRONMENT="github-hosted", RUNNER_OS="Linux",
                           GITHUB_WORKSPACE=str(root), RUNNER_TEMP=str(temp),
                           GITHUB_REPOSITORY="LeonEleven/HaxpowerPlatform")
            with patch("demo_suite.DEMO", work / "uat"), patch("demo_suite.STATE", work / "state"):
                self.assertEqual(hosted(correct, root), temp)
                for key, value in (("GITHUB_ACTIONS", "false"), ("RUNNER_ENVIRONMENT", "self-hosted"),
                                   ("RUNNER_OS", "Windows"), ("GITHUB_WORKSPACE", "/"),
                                   ("GITHUB_REPOSITORY", "foreign/repository"),
                                   ("HP_V1_PROJECT", "haxpower-v1-ci-123-1")):
                    with self.subTest(key=key), self.assertRaisesRegex(ValueError, "disposable GitHub-hosted"):
                        hosted(dict(correct, **{key: value}), root)
                with self.assertRaisesRegex(ValueError, "dedicated runner checkout"):
                    hosted(dict(correct, RUNNER_TEMP=str(root)), root)
                (work / "uat").mkdir()
                with self.assertRaisesRegex(ValueError, "dedicated runner checkout"):
                    hosted(correct, root)

    def test_demo_cli_requires_candidate_bound_owner_marker(self):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            marker = temp / "hp-v1-demo-ownership.json"
            owner = {"checkout": "runner-checkout"}
            with patch("demo_suite.context", return_value=(temp, {"binding": "candidate-attempt"})):
                with self.assertRaises(OSError):
                    verify_cli_owner(ROOT, owner)
                marker.write_text(json.dumps(dict(owner=owner, binding="candidate-attempt")))
                marker.chmod(0o600)
                verify_cli_owner(ROOT, owner)
                with self.assertRaisesRegex(ValueError, "ownership marker mismatch"):
                    verify_cli_owner(ROOT, {"checkout": "foreign-checkout"})
                marker.write_text(json.dumps(dict(owner=owner, binding="other-attempt")))
                with self.assertRaisesRegex(ValueError, "ownership marker mismatch"):
                    verify_cli_owner(ROOT, owner)

    def test_missing_and_wrong_receipts(self):
        for job in ['classify','lightweight','full']:
            for key in self.needs()[job]['outputs']:
                for value in ['', 'different']:
                    needs=self.needs()
                    needs[job]['outputs'][key]=value
                    with self.subTest(job=job,key=key,value=value),self.assertRaises(ValueError):
                        check(self.evidence(),needs,'pr')

    def test_other_events_cannot_satisfy_pr_gate(self):
        for event in ['workflow_dispatch','push']:
            evidence=self.evidence()
            evidence['context']['event']=event
            with self.assertRaises(ValueError):
                check(evidence,self.needs(),'pr')

    def test_manual_cannot_accept_low_tier(self):
        evidence = self.evidence("L1")
        evidence["context"]["event"] = "workflow_dispatch"
        with self.assertRaises(ValueError):
            check(evidence, self.needs("L1"), "manual")

    def test_baseline_manual_use_separate_result(self):
        for kind,event in [('baseline','push'),('manual','workflow_dispatch')]:
            evidence=self.evidence()
            evidence['context']['event']=event
            self.assertEqual(check(evidence,self.needs(),kind)['kind'],kind)


class Docs(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)

    def write(self, name, content):
        path=self.root / name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(content,encoding='utf-8')

    def test_chinese_duplicate_headings_inline_and_setext(self):
        lines,_=prose('# 中文标题（测试）\n# 中文标题（测试）\n# `Code` & **bold**\nSetext\n---\n')
        self.assertEqual(anchors(lines),{'中文标题测试','中文标题测试-1','code--bold','setext'})

    def test_valid_paths_directories_unicode_escapes_and_anchors(self):
        self.write('README.md','# 首页\n[文档](docs/a.md#中文标题-1)\n[dir](docs/)\n[space](<docs/a b.md>)\n[paren](docs/a\\(b\\).md)\n[lines](docs/a.md#L1-L2)\n[ref][one]\n[one]: docs/a.md\n')
        self.write('docs/a.md','# 中文标题\n# 中文标题\n')
        self.write('docs/a b.md','# A\n')
        self.write('docs/a(b).md','# B\n')
        self.assertEqual(scan(self.root,['README.md','docs/a.md','docs/a b.md','docs/a(b).md']),[])

    def test_missing_deleted_and_renamed_targets_anchor_lines(self):
        self.write('README.md','[gone](deleted.md)\n[bad](a.md#不存在)\n[bad line](a.md#L90)\n[bad range](a.md#L2-L1)\n[bad colon](a.md:100)\n')
        self.write('a.md','# A\n')
        issues=scan(self.root,['README.md','a.md'])
        self.assertEqual(len(issues),5)
        self.assertIn('missing Markdown anchor',{e['error'] for e in issues})

    def test_zero_line_numbers_rejected(self):
        self.write("README.md", "[zero](a.py#L0)\n[zero](a.py:0)\n")
        self.write("a.py", "value = 1\n")
        issues = scan(self.root, ["README.md"])
        self.assertEqual([issue["error"] for issue in issues], ["line numbers must be positive"] * 2)

    def test_fences_examples_comments_external_and_inline_code(self):
        self.write('README.md','# A\n```md\n[example](missing.md)\n```\n`[example](missing.md)`\n<!--\n[example](missing.md)\n-->\n[external](https://invalid.example/a)\n')
        self.assertEqual(scan(self.root,['README.md']),[])

    def test_setext_equals_is_not_conflict_and_images_checked(self):
        self.write("README.md", "Title\n=======\n![missing](gone.png)\n")
        issues = scan(self.root, ["README.md"])
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0]["error"], "missing relative path")

    def test_utf8_conflict_fence_structure_and_refs(self):
        for content,error in [('# A\n<<<<<<< ours\n','merge conflict marker'),
                              ('```py\nprint(1)\n','unclosed fenced code block'),
                              ('[bad](broken\n','unclosed inline link'),
                              ('[bad][unknown]\n','undefined reference: unknown')]:
            self.write('README.md',content)
            with self.subTest(error=error):
                self.assertIn(error,{e['error'] for e in scan(self.root,['README.md'])})
        (self.root/'README.md').write_bytes(b'\xff')
        self.assertEqual(scan(self.root,['README.md'])[0]['error'],'invalid UTF-8')

    def test_symlink_and_outside_destination(self):
        self.write('README.md','[outside](../../outside.md)\n[link](a.md)\n')
        (self.root/'a.md').symlink_to('/etc/hosts')
        self.assertEqual(len(scan(self.root,['README.md','a.md'])),3)

    def test_exact_exception_and_stale_or_unreasoned_rejection(self):
        error=dict(file='a.md',line=3,target='old.md',error='missing relative path')
        entry=dict(error,reason='Historical removed file; retained exact archival quote')
        self.assertEqual(exceptions([error],[entry]),[])
        with self.assertRaises(ValueError):
            exceptions([],[entry])
        with self.assertRaises(ValueError):
            exceptions([error],[dict(entry,reason='')])

    def test_registered_current_state_not_historical_versions(self):
        self.write('app.toml','[project]\nversion = "0.22.0"\n')
        self.write('README.md','Current: 0.22.0\nHistorical: 0.1.0\n')
        rules=[dict(file='app.toml',references=[dict(file='README.md',pattern=r'Current: (\S+)')])]
        self.assertEqual(state_checks(self.root,rules),[])
        self.write('README.md','Current: 0.21.0\n')
        self.assertEqual(len(state_checks(self.root,rules)),1)


class Shell(unittest.TestCase):
    def test_logged_failure_propagates_and_stops_inner_script(self):
        with tempfile.TemporaryDirectory() as directory:
            log=str(Path(directory)/'failure.log')
            result=subprocess.run(['bash',str(CI/'run_logged.sh'),log,'bash','-euo','pipefail','-c',
                                   'echo visible; false; echo SHOULD_NOT_RUN'],capture_output=True,text=True)
            self.assertNotEqual(result.returncode,0)
            self.assertIn('visible',Path(log).read_text())
            self.assertNotIn('SHOULD_NOT_RUN',Path(log).read_text())

    def test_cancellation_releases_child_operation_lock(self):
        for ignore_term in (False, True):
            with self.subTest(ignore_term=ignore_term), tempfile.TemporaryDirectory() as directory:
                lock = str(Path(directory) / "operation.lock")
                code = ("import fcntl, signal, sys, time; "
                        + ("signal.signal(signal.SIGTERM, signal.SIG_IGN); " if ignore_term else "")
                        + "guard = open(sys.argv[1], 'w'); fcntl.flock(guard, fcntl.LOCK_EX); "
                        "print('LOCKED', flush=True); time.sleep(60)")
                proc = subprocess.Popen(["bash", "--noprofile", "--norc", "-e", "-o", "pipefail",
                                         "-c", 'exec bash "$@"', "action-step",
                                         str(CI / "run_logged.sh"), str(Path(directory) / "cancel.log"),
                                         "bash", "-euo", "pipefail", "-c", '"$@"; echo UNEXPECTED', "test",
                                         sys.executable, "-u", "-c", code, lock], stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, text=True)
                try:
                    self.assertEqual(proc.stdout.readline().strip(), "LOCKED")
                    proc.send_signal(signal.SIGTERM)
                    output, _ = proc.communicate(timeout=10)
                    self.assertEqual(proc.returncode, 143)
                    self.assertNotIn("UNEXPECTED", output)
                    with open(lock) as guard:
                        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()

    def test_original_suite_commands_and_isolation_are_retained(self):
        full=(CI/'full_suite.sh').read_text()
        workflow=(ROOT/'.github/workflows/v1-full-suite.yml').read_text()
        for command in ['python3 -m compileall -q apps/haxpower_v1 dev/v1',
                        'python3 -m unittest discover -s dev/v1 -v',
                        'python3 -O -m unittest discover -s dev/v1 -v',
                        'python3 dev/v1/v1.py preflight','python3 dev/v1/v1.py up',
                        'python3 dev/v1/v1.py prepare','python3 dev/v1/v1.py start',
                        'python3 dev/v1/v1.py smoke','python3 dev/v1/v1.py ci-clean']:
            self.assertIn(command,full)
        for suite in ['integration-regression','opening-scale']:
            self.assertIn('V1_SUITE: '+suite,workflow)
        self.assertEqual(workflow.count('timeout-minutes: 90'),2)
        self.assertIn('persistent-demo-lifecycle:\n    runs-on: ubuntu-24.04\n    timeout-minutes: 150',workflow)
        self.assertEqual(workflow.count('persist-credentials: false'),3)


if __name__=='__main__':
    unittest.main()
