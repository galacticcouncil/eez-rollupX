"""Native launcher ownership, lifecycle and genesis behavior."""
import importlib.util
import io
from contextlib import redirect_stdout
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ASSETS=Path(__file__).resolve().parents[1]

def load(name,file):
    spec=importlib.util.spec_from_file_location(name,ASSETS/file)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module

dev=load('devnet','devnet.py')
render=load('render','render-genesis.py')


class NativeTest(unittest.TestCase):
    def test_existing_state_cannot_silently_change_identity_or_ports(self):
        with tempfile.TemporaryDirectory() as directory:
            state=Path(directory);config=dev.settings(state,19400)
            (state/'settings.json').write_text(json.dumps(config))
            self.assertEqual(dev.settings(state),config)
            with self.assertRaisesRegex(RuntimeError,'port selection'):dev.settings(state,19500)
            config['l1_chain_id']=1;(state/'settings.json').write_text(json.dumps(config))
            with self.assertRaisesRegex(RuntimeError,'identity'):dev.settings(state)
        for port in (-1,80,65521):
            with self.assertRaises(RuntimeError):dev.settings(Path('/no-existing-devnet'),port)

    def test_second_launcher_cannot_take_running_instance_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            state=Path(directory)
            with dev.lock(state):
                with self.assertRaisesRegex(RuntimeError,'already running'):
                    with dev.lock(state):pass
            with dev.lock(state):pass

    def test_port_preflight_rejects_an_existing_listener(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0));listener.listen()
            port=listener.getsockname()[1]
            with self.assertRaisesRegex(RuntimeError,'occupied'):dev.check_ports(port)

    def test_shutdown_only_signals_owned_children_and_reaps_them(self):
        with tempfile.TemporaryDirectory() as directory:
            processes=dev.Processes(Path(directory),dict(os.environ))
            child=processes.start('child',[sys.executable,'-c','import time; time.sleep(60)'])
            processes.healthy();processes.close()
            self.assertIsNotNone(child.poll())
            self.assertEqual(child.returncode,-signal.SIGTERM)

    def test_child_logs_stream_before_exit_and_are_retained_without_prefixes(self):
        with tempfile.TemporaryDirectory() as directory:
            state=Path(directory);release=state/'release';output=io.StringIO()
            script=('import pathlib,sys,time; print("live stdout",flush=True); '
                    'print("live stderr",file=sys.stderr,flush=True); '
                    'release=pathlib.Path('+repr(str(release))+'); '
                    'exec("while not release.exists(): time.sleep(.01)")')
            processes=dev.Processes(state,dict(os.environ))
            with redirect_stdout(output):
                try:
                    child=processes.start('worker',[sys.executable,'-c',script])
                    deadline=time.monotonic()+5
                    while '[worker] live stderr' not in output.getvalue() and time.monotonic()<deadline:time.sleep(.01)
                    self.assertIsNone(child.poll())
                    self.assertIn('[worker] live stdout',output.getvalue())
                    self.assertIn('[worker] live stderr',output.getvalue())
                    self.assertEqual((state/'logs/worker.log').read_text(),'live stdout\nlive stderr\n')
                finally:
                    release.touch();processes.close()

    def test_failed_child_is_reported_and_surviving_siblings_still_stop(self):
        with tempfile.TemporaryDirectory() as directory:
            processes=dev.Processes(Path(directory),dict(os.environ))
            sibling=processes.start('sibling',[sys.executable,'-c','import time; time.sleep(60)'])
            bad=processes.start('failed',[sys.executable,'-c','raise SystemExit(7)'])
            bad.wait(timeout=5)
            try:
                with self.assertRaisesRegex(RuntimeError,'failed exited with 7'):processes.healthy()
            finally:processes.close()
            self.assertIsNotNone(sibling.poll())

    def test_canceled_shell_cannot_leave_its_worker_running(self):
        with tempfile.TemporaryDirectory() as directory:
            state=Path(directory);marker=state/'worker'
            script='import os,signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); open('+repr(str(marker))+',"w").write(str(os.getpid())); time.sleep(60)'
            processes=dev.Processes(state,dict(os.environ))
            processes.start('shell',['bash','-c','"$@" & wait','bash',sys.executable,'-c',script])
            try:
                deadline=time.monotonic()+5
                while not marker.exists() and time.monotonic()<deadline:time.sleep(.01)
                self.assertTrue(marker.exists())
            finally:processes.close()
            pid=int(marker.read_text())
            # Linux can retain a short-lived orphan zombie until init reaps it.
            deadline=time.monotonic()+2
            alive=True
            while time.monotonic()<deadline:
                try:
                    if sys.platform.startswith('linux'):
                        if Path(f'/proc/{pid}/stat').read_text().split()[2] in ('Z','X'):
                            alive=False;break
                    else:os.kill(pid,0)
                except (FileNotFoundError,ProcessLookupError):
                    alive=False;break
                time.sleep(.01)
            self.assertFalse(alive,'owned worker survived process-group shutdown')

    def test_native_startup_blocks_parent_dotenv_inheritance(self):
        with tempfile.TemporaryDirectory() as directory:
            state=Path(directory)
            with patch.object(dev,'tool',side_effect=RuntimeError('stop before tools')):
                with self.assertRaisesRegex(RuntimeError,'stop before tools'):
                    dev.environment(state,dev.settings(state),state)
            for name in ('.env','deployments.env'):self.assertEqual((state/name).read_text(),'')
            (state/'.env').write_text('EEZ_PROVERS=another-network')
            with self.assertRaisesRegex(RuntimeError,'must stay empty'):
                dev.environment(state,dev.settings(state),state)

    def test_genesis_inherits_exact_reference_and_enables_hydration(self):
        fixture=json.loads((dev.ROOT/'crates/eez-node-e2e/tests/fixtures/genesis.json').read_text())
        reference={'number':'0x0','timestamp':'0x64','hash':'0x'+'11'*32,'mixHash':'0x'+'22'*32}
        args=type('Args',(),{'l1_chain_id':1337,'l2_chain_id':1338,'l1_block_ms':5000,'l2_block_ms':1000,
                           'oracle_updater':'0x'+'33'*20,'pepl_keeper':'0x'+'44'*20})()
        l1=render.render_l1(fixture,1337);l2=render.render_l2(fixture,reference,args)
        self.assertNotIn('rollupX',l1['config'])
        self.assertEqual(l2['config']['rollupX']['l1Reference']['hash'],reference['hash'])
        self.assertEqual(int(l2['timestamp'],16),105)
        self.assertEqual(l2['config']['hydration']['oracleUpdater'],args.oracle_updater)
        self.assertEqual(l2['alloc'][render.COUNTER_ADDRESS]['nonce'],'0x1')
        self.assertNotIn('hydration',fixture['config'])

    def test_render_rejects_nonpositive_timing_and_invalid_chain_ids(self):
        base=['render','--fixture','unused','--out-dir','unused','--l1-chain-id','1337','--l2-chain-id','1338',
              '--l1-block-ms','5000','--l2-block-ms','1000','--oracle-updater','0x1','--pepl-keeper','0x2']
        for name,value in [('--l2-block-ms','0'),('--l1-block-ms','-1'),('--l1-chain-id','0'),('--l2-chain-id',str(2**64))]:
            args=list(base);args[args.index(name)+1]=value
            with self.subTest(name=name),patch.object(sys,'argv',args),self.assertRaises(SystemExit):render.parse_args()


if __name__=='__main__':unittest.main()
