"""Localnet job admission, workload selection and retained evidence."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

LOCAL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LOCAL))
import validate


class ValidationTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.env = dict(os.environ, PATH=f'{self.root}:' + os.environ['PATH'])

    def tool(self, name, body):
        path = self.root / name
        path.write_text('#!/bin/sh\n' + body + '\n')
        path.chmod(0o755)

    def exercise(self, *args, real_git=False, **env):
        for name in ('out', 'events', 'evidence', 'testing/network/scripts',
                     'eez-core-protocol/script/e2e/scenarios/group/one'):
            (self.root / name).mkdir(parents=True, exist_ok=True)
        for name in ('out/deployment-complete', 'events/eez-node.log', 'events/eez-proof-signer.log',
                     'eez-core-protocol/script/e2e/scenarios/group/one/E2E.s.sol',
                     'e2e-causal-verify', 'verify_blob_evidence'):
            (self.root / name).touch()
        (self.root / 'l2-fixtures.env').write_text('EEZ_L1_POSTER_KEY=fixture\n')
        (self.root / 'out/deployments.env').write_text('EEZ_ROLLUP_ID=1\n')
        checksum = subprocess.check_output(['sha256sum', 'out/deployments.env'], cwd=self.root)
        (self.root / 'out/deployment.sha256').write_bytes(checksum)
        self.tool('forge', 'echo fixture')
        if not real_git:
            self.tool('git', """case "$1" in
            ls-tree) echo "160000 commit pin eez-core-protocol";;
            -C) if [ "$3" = diff ]; then exit "${DRIFT-0}"; else echo "${PIN-pin}"; fi;;
            *) echo revision;;
        esac""")
        self.tool('cast', """echo "$1" >> calls
        case "$1 $3" in
            "chain-id http://execution:8545") echo 414141;;
            "chain-id http://composer:18688") echo 424242;;
            "wallet "*) echo fixture;;
            "balance "*) echo "${BALANCE-200000000000000000000}";;
            "send "*) echo "$4" > funded; echo tx;;
            "receipt "*) echo '{"status":"0x1"}';;
            *) exit 77;;
        esac""")
        scripts = self.root / 'testing/network/scripts'
        (scripts / 'verify-cross-chain-waves.sh').write_text(
            'echo "$EEZ_FEES_L1_TO_L2_ENABLED $EEZ_FEES_L2_TO_L1_ENABLED" >> calls\nexit "${WAVES_EXIT-0}"')
        (scripts / 'run-protocol-e2e.sh').write_text("""
            echo "$EEZ_PROTOCOL_SCENARIOS" >> calls
            mkdir evidence/protocol-e2e
            jq -n --argjson count "${COUNT-1}" '{suite:{complete:true,selected:$count,
                discovered:1,excluded_from_all:[]},passed:["one"],failed:[],skipped:[]}' \
                > evidence/protocol-e2e/summary.json
        """)
        script = (LOCAL.parent / 'common/checks/cross-chain.sh').read_text()
        for path in ('/out/', '/events', '/evidence', '/l2-fixtures.env'):
            script = script.replace(path, str(self.root) + path)
        script = script.replace('/usr/local/bin/', './')
        return subprocess.run(['bash', '-c', script, 'check', *args], cwd=self.root,
                              env={**self.env, **env}, capture_output=True, text=True)

    def test_archived_core_uses_mounted_submodule_metadata(self):
        def git(*args):
            return subprocess.check_output(
                ['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
                 '-c', 'commit.gpgsign=false', *args], cwd=self.root, text=True).strip()

        git('init', '-q')
        core = self.root / 'eez-core-protocol'
        (self.root / '.git/modules').mkdir()
        git('init', '-q', '--separate-git-dir=' + str(self.root / '.git/modules/eez-core-protocol'), str(core))
        git('-C', str(core), 'commit', '-qm', 'Core', '--allow-empty')
        pin = git('-C', str(core), 'rev-parse', 'HEAD')
        git('update-index', '--add', '--cacheinfo', '160000', pin, core.name)
        git('commit', '-qm', 'Parent')
        (core / '.git').unlink()
        self.assertNotEqual(git('-C', str(core), 'rev-parse', 'HEAD'), pin)
        result = self.exercise(real_git=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / 'evidence/protocol-revision').read_text().strip(), pin)
        self.assertEqual(git('-C', str(core), 'rev-parse', 'HEAD'), pin)

    def test_default_smoke(self):
        result = self.exercise()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / 'calls').read_text().splitlines()[-1], 'counter counterL2 nestedCounter')

    def test_extended_waves_before_complete_suite(self):
        result = self.exercise('extended')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / 'calls').read_text().splitlines()[-2:], ['true true', 'all'])
        self.assertEqual((self.root / 'evidence/exit-code').read_text(), '0\n')

    def test_invalid_mode_before_rpc(self):
        result = self.exercise('full')
        self.assertEqual(result.returncode, 2)
        self.assertFalse((self.root / 'calls').exists())

    def test_wrong_protocol_before_funding(self):
        result = self.exercise('extended', PIN='other')
        self.assertIn('same Core pin', result.stderr)
        self.assertNotIn('wallet', (self.root / 'calls').read_text())

    def test_changed_contract_before_funding(self):
        result = self.exercise('extended', DRIFT='1')
        self.assertIn('same Core pin', result.stderr)
        self.assertNotIn('wallet', (self.root / 'calls').read_text())

    def test_only_top_up_missing_balance(self):
        result = self.exercise('smoke', BALANCE='4000000000000000000')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / 'funded').read_text().strip(), '1000000000000000000')

    def test_wave_failure_keeps_logs_and_stops(self):
        result = self.exercise('extended', WAVES_EXIT='23')
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertTrue((self.root / 'evidence/eez-node.log').exists())
        self.assertFalse((self.root / 'evidence/protocol-e2e').exists())

    def test_partial_selection_fails(self):
        result = self.exercise('extended', COUNT='0')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertTrue((self.root / 'evidence/protocol-e2e/summary.json').exists())

    def test_log_filter(self):
        self.tool('docker', """echo unrelated
            echo '{"event_name":"eez.proof_signer.window_signed"}' >&2""")
        path = self.root / 'events'
        with patch.dict(os.environ, self.env), ExitStack() as stack:
            for process in validate.follow(stack, 'service', path, 'now'):
                self.assertEqual(process.wait(timeout=5), 0)
        self.assertEqual(json.loads(path.read_text())['event_name'], 'eez.proof_signer.window_signed')

    @patch.dict(os.environ, EEZ_LOCALNET_VALIDATION_IMAGE='fixture:1')
    def test_busy_job_blocks_new_work(self):
        with patch.object(validate, 'docker', side_effect=['old_check', 'Running 1 minute ago']):
            with self.assertRaisesRegex(ValueError, 'fixture accounts'):
                validate.validate('extended')

    @patch.dict(os.environ, EEZ_LOCALNET_VALIDATION_IMAGE='fixture:1')
    @patch.object(validate, 'wait_job')
    @patch.object(validate, 'follow')
    @patch.object(validate, 'DockerRuntime')
    @patch.object(validate, 'docker')
    def test_isolated_stack(self, docker, runtime, follow, wait):
        docker.return_value = ''
        instance = runtime.return_value
        instance.roles = {r: r for r in ('execution', 'beacon', 'l2-node', 'proof-signer', *validate.SIGNERS)}
        follow.return_value = (Mock(poll=lambda: None),)
        for mode in ('smoke', 'extended'):
            validate.validate(mode)
            args, kwargs = docker.call_args
            self.assertEqual(args[:2], ('stack', 'deploy'))
            self.assertEqual(args[-1], kwargs['env']['EEZ_LOCALNET_VALIDATION_VOLUME'])
            self.assertEqual(wait.call_args.args[0], args[-1] + '_check')
            check = json.loads(kwargs['input'])['services']['check']
            self.assertEqual(check['command'], [mode])
            self.assertNotIn('docker.sock', str(check))
            self.assertNotIn('secrets', check)
            events = [v for v in check['volumes'] if isinstance(v, dict) and v['target'] == '/events']
            self.assertEqual([v['read_only'] for v in events], [True] if mode == 'extended' else [])
        self.assertEqual(follow.call_count, 4)
