"""Public-only export rejects incomplete chunked logs and never overwrites files."""
import base64
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lifecycle import DeploymentError
from rollup_lifecycle import RollupLifecycle


class ForkConfigTest(unittest.TestCase):
    def operator(self, records):
        operator = RollupLifecycle(None, SimpleNamespace(data={'rollup': {'phase': 'ready'}}, save=Mock()), None)
        operator.job_rollup = Mock(return_value=records)
        return operator

    def records(self):
        genesis = {'config': {'chainId': 696969, 'rollupX': {}, 'hydration': {}}, 'alloc': {}}
        encoded = base64.b64encode(json.dumps(genesis).encode()).decode()
        return [{'line': f'EEZ_FORK_CONFIG {i} {encoded[i*16:(i+1)*16]}'}
                for i in range((len(encoded)+15)//16)]

    def test_complete_export_uses_readonly_volume_and_no_secret(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)/'genesis.json'
            operator = self.operator(self.records())
            result = operator.export_fork_config(output)
            self.assertEqual(json.loads(output.read_text())['config']['chainId'], 696969)
            self.assertEqual(result['public_genesis'], str(output))
            operator.job_rollup.assert_called_once_with('fork-config-1', '../common/rollup/fork-config.sh', deployment=True)
            operator.state.save.assert_called_once()
            with self.assertRaisesRegex(DeploymentError, 'overwrite'):
                operator.export_fork_config(output)
            self.assertEqual(operator.job_rollup.call_count, 1)

    def test_incomplete_or_duplicate_records_cannot_produce_a_file(self):
        records = self.records()
        for invalid in ([], records[1:], records[:-1], records+records[:1]):
            with self.subTest(records=len(invalid)), tempfile.TemporaryDirectory() as directory:
                output = Path(directory)/'genesis.json'
                with self.assertRaises((DeploymentError, ValueError)):
                    self.operator(invalid).export_fork_config(output)
                self.assertFalse(output.exists())

