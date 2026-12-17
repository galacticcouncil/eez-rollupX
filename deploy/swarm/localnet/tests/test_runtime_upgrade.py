"""Guards for the trusted, localnet-only activation procedure."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import runtime_upgrade as upgrade
from governance import GovernanceError
from local_governance import ExecutionReverted


class RuntimeUpgradeTest(unittest.TestCase):
    def setUp(self):
        self.genesis = {'config': {'hydration': {'rulesVersion': 1}, 'chainId': 424242,
                                  'rollupX': {'l1Reference': {'chainId': 414141}}}}
        self.d = d = Mock()
        d.state = dict(schedule='schedule', executor='executor', release={'runtimeVersion':0})
        d.cancel = 1800
        d.number.return_value = 2
        d.cast.return_value = d.call.return_value = 'entry'
        d.dir = Path('/fixtures')
        self.plan = dict(height=100, activation=5000, upgrade='id', release={'runtimeVersion':1})

    def test_only_activation_overlay_changes(self):
        doc = upgrade.document(json.dumps(self.genesis), 101)
        parsed = json.loads(doc)
        self.assertEqual(parsed['config']['hydration'].pop('runtimeV1Block'), 101)
        self.assertEqual(parsed,self.genesis)
        with self.assertRaisesRegex(GovernanceError, 'already configured'):
            upgrade.document(doc, 102)
        for bad in (None, False, 0, '10', -1, 2**64):
            with self.assertRaisesRegex(GovernanceError,'activation block'):
                upgrade.document(json.dumps(self.genesis),bad)
        self.genesis['config']['chainId'] = 696969
        with self.assertRaisesRegex(GovernanceError,'only localnet'):
            upgrade.document(json.dumps(self.genesis), 101)

    def test_release_binds_exact_files_and_height(self):
        m = dict(binaries={'composer':'1'*64, 'proof-signer':'2'*64},height=100,chain_sha256='3'*64)
        release = upgrade.release(m)
        self.assertEqual(release, upgrade.release(dict(reversed(list(m.items())))))
        for change in (dict(height=101),dict(chain_sha256='4'*64),
                       dict(binaries={**m['binaries'], 'proof-signer':'5'*64})):
            self.assertNotEqual(upgrade.release({**m,**change})['releaseHash'],release['releaseHash'])

    @patch('runtime_upgrade.subprocess.check_output')
    def test_cancelled_replaced_and_unfinalized_never_install(self, reader):
        self.d.number.return_value = 1
        with self.assertRaisesRegex(GovernanceError,'cancelled'):
            upgrade.finalized(self.d,self.plan,'rpc')
        self.d.number.return_value = 2
        self.d.call.return_value = 'different'
        with self.assertRaisesRegex(GovernanceError,'schedule changed'):
            upgrade.finalized(self.d,self.plan,'rpc')
        self.d.call.return_value = 'entry'
        self.d.block.return_value = {'timestamp':hex(3199)}
        with self.assertRaisesRegex(GovernanceError,'not finalized'):
            upgrade.finalized(self.d,self.plan,'rpc')
        reader.assert_not_called()
        self.d.block.return_value = {'timestamp':hex(3200)}
        reader.side_effect = ['header\n{"runtimeVersion":0}', 'header\n{"runtimeVersion":1}']
        upgrade.finalized(self.d,self.plan,'rpc')
        self.assertEqual([call.args[0][-1] for call in reader.call_args_list], ['99','100'])

    def test_veto_stops_execution(self):
        self.plan.update(operation='op',payload='data')
        self.d.call.side_effect=['oid','0x'+format(2,'064x')+'00','0x'+format(2,'064x')+'00']
        with self.assertRaisesRegex(GovernanceError, 'cancelled'):
            upgrade.schedule(self.d,self.plan)
        self.d.tx.assert_not_called()

    def test_marker_and_settlement_are_both_required(self):
        def simulate(layer,method,params):
            if method == 'eth_blockNumber':
                return '0x66'
            if params[1] == '0x63':
                raise ExecutionReverted('0x'+b'counter: unknown selector'.hex())
            return '0x'+format(1,'064x')
        self.d.rpc.side_effect = simulate
        self.d.settlement.return_value = {'committed_l2':99}
        with self.assertRaisesRegex(GovernanceError,'settlement'):
            upgrade.verify(self.d,self.plan)
        self.d.settlement.return_value = {'committed_l2':101}
        self.assertEqual(upgrade.verify(self.d,self.plan)['head'],102)
        self.d.rpc.side_effect = ExecutionReverted('0x1234')
        with self.assertRaisesRegex(GovernanceError,'unexpected counter revert'):
            upgrade.marker(self.d,'0x63',False)

    @patch('runtime_upgrade.time.sleep')
    @patch('runtime_upgrade.time.time',return_value=3000)
    def test_cancellation_during_finality_wait(self, clock, sleep):
        self.d.number.side_effect = [2,1]
        self.d.block.return_value = {'timestamp':hex(3199)}
        with self.assertRaisesRegex(GovernanceError,'cancelled'):
            upgrade.wait_for_finality(self.d,self.plan)
        sleep.assert_called_once()
        self.d.block.assert_called_once_with('finalized')

    def test_original_and_upgraded_role_files(self):
        for role in upgrade.ROLES_V1:
            original = upgrade.command(role)
            upgraded = upgrade.command(role, '1'*64)
            self.assertEqual(original[2:4], upgraded[2:4])
            expected = '/run/secrets/signer-env' if role in upgrade.SIGNERS else '/l2-fixtures.env'
            self.assertEqual(upgraded[3],expected)
            self.assertEqual(upgraded[-1],'1'*64)

    def test_signer_service_lookup(self):
        from local_governance import task
        with patch('local_governance.docker', return_value='task-id\n') as lookup:
            for i,role in enumerate(upgrade.SIGNER_ROLES,1):
                self.assertEqual(task(role),'task-id')
                self.assertEqual(lookup.call_args.args[-1],
                    'label=com.docker.swarm.service.name=eez-localnet-hydrationx-signers_signer-'+str(i))

    @patch('runtime_upgrade.roles')
    @patch('runtime_upgrade.installed',side_effect=GovernanceError('signer mismatch'))
    @patch('runtime_upgrade.config',return_value='immutable')
    @patch('runtime_upgrade.docker',return_value='verified')
    def test_stops_composer_until_all_signers_verified(self, docker, config, installed, roles):
        group = Mock()
        group.roles = dict(upgrade.ROLES,**upgrade.SIGNERS)
        image = dict(id='verified',tag='test-image')
        plan = dict(activation=2**40,manifest=dict(
            chain_sha256=upgrade.sha(b'chain'),launcher=upgrade.sha(upgrade.LAUNCHER.read_bytes()),
            images={'node':image,'proof-signer':image}))
        with self.assertRaisesRegex(GovernanceError,'signer mismatch'):
            upgrade.install(group,plan,b'chain')
        self.assertEqual(group.apply.call_args_list[0].args, (['l2-node'],0))
        self.assertEqual(group.apply.call_args_list[1].args, (upgrade.SIGNER_ROLES,0))
        roles.return_value.apply.assert_called_once_with(upgrade.SIGNER_ROLES,1)
        self.assertEqual(installed.call_args.args[-1],upgrade.SIGNER_ROLES)

    @patch('runtime_upgrade.sign_transaction')
    @patch('runtime_upgrade.send_recorded')
    @patch('runtime_upgrade.receipt')
    def test_repeated_probe_reuses_recorded_call(self, receipt, send, sign):
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            self.d.dir = Path(root)
            (self.d.dir/'runtime-v1').mkdir()
            self.d.state['deployer'] = 'wallet'
            self.d.wallet = {'wallet':[]}
            self.d.rpc.side_effect = ['0x0','0x0',{'baseFeePerGas':'0x10'}]
            sign.side_effect = lambda tx,*args: dict(**tx,hash='0x01')
            self.d.settlement.return_value = {'committed_l2':102}
            receipt.return_value = send.return_value = {'block_number':'0x65'}
            for _ in range(2):
                self.assertEqual(upgrade.probe(self.d,self.plan),send.return_value)
            sign.assert_called_once()
            self.assertEqual(send.call_args_list[0].args[1],send.call_args_list[1].args[1])
            receipt.return_value = None
            with self.assertRaisesRegex(GovernanceError,'receipt changed'):
                upgrade.probe(self.d,self.plan)
