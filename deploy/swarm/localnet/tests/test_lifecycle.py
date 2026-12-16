"""Exercise lifecycle admission without a Docker daemon or live state."""
import os
import sys
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[4] / "scripts/localnet.sh"


class LifecycleTest(unittest.TestCase):
    def run_command(self, action, state="", **extra):
        with tempfile.TemporaryDirectory(prefix="eez-lifecycle-") as directory:
            root = Path(directory)
            docker = root / "docker"
            docker.write_text('''#!/usr/bin/env bash
set -eu
printf '%s\\n' "$*" >> "$COMMAND_LOG"
if [[ "$*" == 'service inspect eez-localnet_execution' ]]; then
    [[ "${LEGACY:-0}" == 1 ]] || exit 1
fi
if [[ "$1 $2" == 'service inspect' ]]; then exit 0; fi
if [[ "$1 $2" == 'service ps' ]]; then printf '%s\\n' "$PREP_STATE"; exit 0; fi
''')
            docker.chmod(0o755)
            log = root / "commands"
            result = subprocess.run(["bash", str(SCRIPT), action], text=True,
                                    capture_output=True, env={**os.environ,
                                    "PATH": f"{root}:{os.environ['PATH']}",
                                    "COMMAND_LOG": str(log), "PREP_STATE": state, **extra})
            return result, log.read_text() if log.exists() else ""

    def test_existing_preparation_cannot_be_submitted_again(self):
        result, commands = self.run_command("prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Preparation already exists", result.stderr)
        self.assertEqual(commands.strip(), "service inspect eez-localnet-414141-prep_prepare")

    def test_incomplete_preparation_never_starts_clients(self):
        for state in ("", "Running 2 minutes ago", "Failed 1 minute ago"):
            result, commands = self.run_command("start", state)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("stack deploy", commands)

    def test_completed_preparation_selects_intended_stack(self):
        result, commands = self.run_command("start", "Complete 2 minutes ago")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("stack deploy --detach=true -c - eez-localnet-l1", commands)

    def test_legacy_execution_prevents_a_second_writer(self):
        result, commands = self.run_command("start", "Complete 1 minute ago", LEGACY="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Legacy localnet installed", result.stderr)
        self.assertNotIn("stack deploy", commands)

    def test_stop_targets_only_localnet_writers_and_keeps_storage(self):
        result, commands = WholeNetworkTest().run_action("stop")
        self.assertEqual(result.returncode, 0, result.stderr)
        scales=[line for line in commands.splitlines() if line.startswith('service scale')]
        self.assertEqual(len(scales),3)
        self.assertIn('eez-localnet-l1_validator=0',scales[0])
        self.assertIn('eez-localnet-l1_beacon=0',scales[1])
        self.assertIn('eez-localnet-l1_execution=0',scales[2])

    def test_existing_l2_deployment_cannot_be_submitted_again(self):
        result, commands = self.run_command("l2-deploy", EEZ_LOCALNET_DEPLOY_IMAGE="fixture:deploy")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("L2 deployment already submitted", result.stderr)
        self.assertNotIn("volume create", commands)
        self.assertNotIn("stack deploy", commands)

    def test_l2_start_requires_completed_deployment(self):
        for state in ("", "Failed 1 minute ago", "Running 1 minute ago", "Complete 1 minute ago"):
            result, commands = self.run_command("l2-start", state,
                EEZ_LOCALNET_NODE_IMAGE="fixture:node", EEZ_LOCALNET_SIGNER_IMAGE="fixture:signer")
            if state.startswith("Complete"):
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("stack deploy --detach=true --resolve-image never -c - eez-localnet-hydrationx", commands)
            else:
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("stack deploy", commands)

    def test_l2_stop_keeps_l1_pbs_and_all_volumes(self):
        result, commands = WholeNetworkTest().run_action("l2-stop")
        self.assertEqual(result.returncode, 0, result.stderr)
        scales=[line for line in commands.splitlines() if line.startswith('service scale')]
        self.assertEqual(len(scales),3)
        self.assertIn('eez-localnet-hydrationx_composer=0',scales[0])
        self.assertIn('eez-localnet-hydrationx_beacon=0',scales[1])
        self.assertIn('eez-localnet-hydrationx-signers_signer-1=0',scales[2])


class WholeNetworkTest(unittest.TestCase):
    def run_action(self, action, **extra):
        with tempfile.TemporaryDirectory(prefix="eez-network-lifecycle-") as directory:
            root = Path(directory)
            docker = root / "docker"
            docker.write_text('''#!/usr/bin/env python3
import json,os,sys
from pathlib import Path
args=sys.argv[1:]; root=Path(os.environ['STATE_DIR'])
with Path(os.environ['COMMAND_LOG']).open('a') as stream:stream.write(' '.join(args)+'\\n')
def wanted(name):
 p=root/name
 return int(p.read_text()) if p.exists() else int(os.environ['INITIAL_REPLICAS'])
if args[:2]==['service','inspect']:
 if os.environ.get('MISSING_SERVICE')=='1':sys.exit(1)
 print(json.dumps([{'ID':'id-'+name,'Spec':{'Name':name,'Labels':{
  'com.docker.stack.namespace':name.split('_',1)[0]},'Mode':{'Replicated':{'Replicas':wanted(name)}}}} for name in args[2:]]))
elif args[:2]==['service','ls']:
 if os.environ.get('EXPLORERS_INSTALLED')=='1' and 'label=com.docker.stack.namespace=eez-localnet-explorers' in args:
  print('\\n'.join('eez-localnet-explorers_'+r for r in ('postgres','l1-blockscout','hydrationx-blockscout','l1-web','hydrationx-web','l1-gateway','hydrationx-gateway','verifier')))
 if os.environ.get('SIGNERS_INSTALLED')=='1' and 'label=com.docker.stack.namespace=eez-localnet-hydrationx-signers' in args:
  print('eez-localnet-hydrationx-signers_signer-1\\neez-localnet-hydrationx-signers_signer-2\\neez-localnet-hydrationx-signers_signer-3')
 if os.environ.get('PEERS_INSTALLED')=='1' and 'label=com.docker.stack.namespace=eez-localnet-peers' in args:
  print('eez-localnet-peers_beacon-peers')
elif args[:2]==['service','scale']:
 for value in args[3:]:
  name,count=value.rsplit('=',1);(root/name).write_text(count)
elif args[:2]==['service','ps']:
 print('task-'+args[-1])
elif args[:3]==['inspect','--type','task']:
 tasks=[]
 for identity in args[3:]:
  name=identity.removeprefix('task-'); active=wanted(name)==1 or name==os.environ.get('FAULT_SERVICE')
  tasks.append({'Status':{'State':'running' if active else 'shutdown'},'DesiredState':'running' if wanted(name) else 'shutdown'})
 print(json.dumps(tasks))
else:sys.exit(91)
''')
            launcher = root/'python3'
            launcher.write_text('''#!/bin/sh
if [ "$1" = "$RUNTIME_SCRIPT" ]; then
    exec "$REAL_PYTHON" -c 'import sys,os;from pathlib import Path;sys.path.insert(0,str(Path(sys.argv[1]).parent));import runtime;runtime.LOCK_DIR=Path(os.environ["STATE_DIR"])/"guard";sys.argv=sys.argv[1:];runtime.main()' "$@"
fi
exec "$REAL_PYTHON" "$@"
''')
            launcher.chmod(0o755)
            docker.chmod(0o755)
            log = root / "commands"
            result = subprocess.run(["bash", str(SCRIPT), action], text=True,
                capture_output=True, timeout=15, env={**os.environ,
                "PATH": f"{root}:{os.environ['PATH']}", "COMMAND_LOG": str(log),
                "STATE_DIR": str(root), "REAL_PYTHON":sys.executable,"RUNTIME_SCRIPT":str(SCRIPT.parents[1]/"deploy/swarm/localnet/runtime.py"), "INITIAL_REPLICAS":"0" if action=="up" else "1", **extra})
            return result, log.read_text() if log.exists() else ""

    def test_down_waits_for_writers_then_stops_only_thirteen_owned_services(self):
        result, log = self.run_action("down")
        self.assertEqual(result.returncode, 0, result.stderr)
        scales = [line for line in log.splitlines() if line.startswith('service scale')]
        self.assertIn('eez-localnet-hydrationx_composer=0', scales[0])
        self.assertLess(next(i for i,s in enumerate(scales) if 'eez-localnet-l1_validator=0' in s),next(i for i,s in enumerate(scales) if 'eez-localnet-l1_beacon=0' in s))
        self.assertIn('eez-localnet-l1_execution=0', scales[-1])
        assignments = [word for line in scales for word in line.split() if word.endswith('=0')]
        self.assertEqual(len(set(assignments)), 13)
        self.assertNotIn('stack deploy', log)
        self.assertNotIn('volume', log)
        self.assertNotIn('platform_', log)

    def test_up_reuses_services_and_starts_node_after_database_and_signer(self):
        result, log = self.run_action("up")
        self.assertEqual(result.returncode, 0, result.stderr)
        scales = [line for line in log.splitlines() if line.startswith('service scale')]
        self.assertIn('eez-localnet-pbs_postgres=1', scales[0])
        self.assertLess(next(i for i,s in enumerate(scales) if 'eez-localnet-hydrationx-signers_signer-1=1' in s),next(i for i,s in enumerate(scales) if 'eez-localnet-hydrationx_composer=1' in s))
        self.assertIn('eez-localnet-hydrationx_composer=1', scales[-1])
        assignments = [word for line in scales for word in line.split() if word.endswith('=1')]
        self.assertEqual(len(set(assignments)), 13)
        self.assertNotIn('stack deploy', log)
        self.assertNotIn('volume', log)
        self.assertNotIn('prepare', '\n'.join(scales))

    def test_down_includes_installed_optional_explorers_before_chain_services(self):
        result, log = self.run_action("down", EXPLORERS_INSTALLED="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        scales = [line for line in log.splitlines() if line.startswith('service scale')]
        self.assertIn('eez-localnet-explorers_hydrationx-blockscout=0', scales[0])
        self.assertIn('eez-localnet-explorers_postgres=0', scales[-1])
        assignments = [word for line in scales for word in line.split() if word.endswith('=0')]
        self.assertEqual(len(set(assignments)), 21)

    def test_whole_network_and_l2_stop_include_both_extra_signers(self):
        for action, count in (('down', 15), ('l2-stop', 5)):
            result, log = self.run_action(action, SIGNERS_INSTALLED='1')
            self.assertEqual(result.returncode, 0, result.stderr)
            assignments = [word for line in log.splitlines() if line.startswith('service scale') for word in line.split() if word.endswith('=0')]
            self.assertEqual(len(set(assignments)), count)
            for index in (2, 3):
                self.assertIn('eez-localnet-hydrationx-signers_signer-'+str(index)+'=0', assignments)

    def test_peer_service_follows_the_beacons_during_full_start_and_stop(self):
        for action in ('up','down'):
            result, log = self.run_action(action, SIGNERS_INSTALLED='1', PEERS_INSTALLED='1', EXPLORERS_INSTALLED='1')
            self.assertEqual(result.returncode, 0, result.stderr)
            scales=[line for line in log.splitlines() if line.startswith('service scale')]
            peer=next(i for i,line in enumerate(scales) if 'eez-localnet-peers_beacon-peers=' in line)
            beacon=next(i for i,line in enumerate(scales) if 'eez-localnet-hydrationx_beacon=' in line)
            node=next(i for i,line in enumerate(scales) if 'eez-localnet-hydrationx_composer=' in line)
            self.assertTrue(beacon < peer < node if action=='up' else node < peer < beacon)
            assignments=[word for line in scales for word in line.split() if word.endswith('=1' if action=='up' else '=0')]
            self.assertEqual(len(set(assignments)),24)

    def test_missing_installation_is_rejected_before_any_scaling(self):
        result, log = self.run_action("up", MISSING_SERVICE="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('service scale', log)

    def test_shutdown_timeout_does_not_stop_downstream_dependencies(self):
        result, log = self.run_action("down", EEZ_LOCALNET_WAIT_SECONDS="1",
                                     FAULT_SERVICE="eez-localnet-hydrationx_composer")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Timed out waiting', result.stderr)
        self.assertNotIn('eez-localnet-l1_validator=0', log)

    def test_invalid_wait_limits_never_mutate_resources(self):
        for value in ("0", "-1", "10000", "invalid"):
            result, log = self.run_action("down", EEZ_LOCALNET_WAIT_SECONDS=value)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(log, "")


class OperationLockTest(unittest.TestCase):
    def test_local_operations_reuse_the_reset_lock_without_reentrancy(self):
        import tempfile
        from unittest.mock import patch
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        import runtime
        with tempfile.TemporaryDirectory() as directory, patch.object(runtime,'LOCK_DIR',Path(directory)/'lock-dir'):
            with runtime.operation_lock():
                with self.assertRaisesRegex(RuntimeError,'operation is running'):
                    with runtime.operation_lock():pass
            with runtime.operation_lock():pass
