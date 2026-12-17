"""Deployment barriers and stable release identity for both Swarm profiles."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import governance as gov


class GovernanceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = self.d = gov.Deployment.__new__(gov.Deployment)
        d.dir = Path(tmp.name)
        d.path = d.dir/'deployment.json'
        (d.dir/'genesis.json').write_bytes(b'genesis')
        d.state = {}
        d.chain = 414141
        d.l2, d.delay, d.notice, d.cancel, d.budget = gov.NETWORKS[d.chain]
        d.manager, d.admin, d.registry, d.rollup = 'manager','admin','registry',1
        self.manifest = dict(genesis_sha256=gov.sha(b'genesis'), composer_sha256='1'*64, signer_sha256='3'*64)
        self.args = (self.manifest, 'sender','authority',['a','b','c'])
        d.block = lambda tag='latest': {'timestamp': '0x1234'}
        d.cast = Mock(return_value='domain')
        d.owners = Mock(return_value=['sender','sender'])
        d.addr = Mock(side_effect=['sender','executor','sender','executor'])
        d.install = Mock(side_effect=lambda: d.state.update(schedule='schedule', executor='executor'))
        d.check_contracts = Mock(return_value={'schedule': 'schedule'})
        d.check_rollup = Mock()
        d.rehearse = Mock(side_effect=lambda: d.state.update(rehearsed=True))
        d.tx = Mock()
        d.check = Mock(return_value='ok')

    def test_exact_v0_encoding_and_field_order(self):
        manifest = dict(signer_sha256='3'*64, genesis_sha256='2'*64, composer_sha256='1'*64)
        result = gov.genesis_release(manifest)
        self.assertEqual(result['releaseHash'],'0x65dfafa257a6187bcc2b96a8dfccb40b4c70d14e12ef663748b38699514d3106')
        for field in manifest:
            changed = gov.genesis_release({**manifest, field:'4'*64})
            self.assertNotEqual(result['releaseHash'],changed['releaseHash'])
        with self.assertRaisesRegex(gov.GovernanceError,'manifest fields'):
            gov.genesis_release({**manifest,'extra':'0'})

    def test_staging_never_transfers_and_activation_reuses_deployment(self):
        self.assertTrue(self.d.run(*self.args,stage=True)['rehearsed'])
        self.d.tx.assert_not_called()
        self.assertFalse((self.d.dir/'pins.json').exists())
        self.d.run(*self.args)
        self.d.install.assert_called_once()
        self.d.rehearse.assert_called_once()
        self.assertEqual([x.args[0] for x in self.d.tx.call_args_list],['transfer-manager','transfer-admin'])
        self.assertTrue(json.loads(self.d.path.read_text())['active'])
        self.d.run(*self.args)
        self.assertEqual(self.d.tx.call_count,2)

    def test_handoff_requires_verified_roles_and_rehearsal(self):
        for method in ('check_contracts','rehearse','check_rollup'):
            with self.subTest(method=method), patch.object(self.d,method,side_effect=ValueError(method)):
                with self.assertRaisesRegex(ValueError,method):
                    self.d.run(*self.args)
                self.d.tx.assert_not_called()

    def test_staged_admin_drift_prevents_first_transfer(self):
        self.d.run(*self.args,stage=True)
        self.d.owners.return_value = ['sender','other']
        with self.assertRaisesRegex(gov.GovernanceError,'owner changed'):
            self.d.run(*self.args)
        self.d.tx.assert_not_called()

    def test_failed_second_transfer_publishes_no_pins(self):
        self.d.tx.side_effect = [None,ValueError('unknown receipt')]
        with self.assertRaisesRegex(ValueError,'unknown receipt'):
            self.d.run(*self.args)
        self.assertFalse((self.d.dir/'pins.json').exists())
        self.assertFalse(self.d.state.get('active'))

    def test_reject_stale_finality_and_duplicate_roles_before_installation(self):
        with self.assertRaisesRegex(gov.GovernanceError,'distinct'):
            self.d.run(*self.args[:3],['a','b','authority'])
        self.d.block = lambda tag='latest': {'timestamp': hex(0 if tag=='finalized' else self.d.budget)}
        with self.assertRaisesRegex(gov.GovernanceError,'finality'):
            self.d.run(*self.args)
        self.d.install.assert_not_called()

    def test_active_schedule_keeps_its_verified_hash_after_source_rename(self):
        self.d.state = {'active':True}
        self.d.remote = Mock(return_value='0xabcd')
        gov.write(self.d.dir/'pins.json',dict(schedule='schedule',schedule_code_hash='original'))
        self.d.cast.return_value = 'original'
        self.assertEqual(self.d.code('RuntimeUpgrades','schedule'),'original')
        self.d.cast.return_value = 'different'
        with self.assertRaisesRegex(gov.GovernanceError,'deployment changed'):
            self.d.code('RuntimeUpgrades','schedule')

    def test_new_runtime_requires_exact_metadata_and_size(self):
        artifact = dict(deployedBytecode='0x000102',slots={'slot':[dict(start=0,length=1)]})
        self.assertTrue(gov.runtime_matches(artifact,'0xff0102'))
        self.assertFalse(gov.runtime_matches(artifact,'0xff0103'))
        self.assertFalse(gov.runtime_matches(artifact,'0xff01'))
