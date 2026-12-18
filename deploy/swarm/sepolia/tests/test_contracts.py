import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("sepolia_contracts", Path(__file__).resolve().parents[1] / "contracts.py")
sep = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sep)


class PreparationTests(unittest.TestCase):
    def setUp(self):
        state = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(sep, "HOME", Path(state)))
        self.run_tool = self.enterContext(patch.object(sep, "run"))
        self.rpc = self.enterContext(patch.object(sep, "rpc"))
        self.submit = self.enterContext(patch.object(sep, "send_recorded"))
        self.sender = "0x" + "11" * 20
        self.data = "0x6000" + self.sender[2:].zfill(64)
        self.args = (self.sender, sep.REGISTRY, self.sender, self.data)

    def test_wrong_core_checkout_stops_before_rpc(self):
        self.run_tool.side_effect = ["160000 commit abc\teez-core-protocol", "def"]
        with self.assertRaisesRegex(ValueError, "pinned Core"):
            sep.prepare(self.sender)
        self.rpc.assert_not_called()
        self.submit.assert_not_called()

    def test_selects_only_implementation_and_checks_constructor(self):
        trace = dict(kind="CREATE", depth=1, success=True, data=self.data)
        actions = [{"trace": trace}, {"trace": dict(trace, data="0xdead")},
                   {"trace": dict(trace, depth=2)}]
        self.run_tool.return_value = json.dumps(dict(success=True, traces=[["Execution", {"arena": actions}]]))
        self.assertEqual(sep.creation("DeployEEZ", self.sender, self.sender, self.sender), self.data)
        with self.assertRaisesRegex(ValueError, "constructor argument"):
            sep.creation("DeployEEZ", self.sender, "0x" + "22" * 20, self.sender)

    def test_no_signing_on_dry_run_or_unsafe_estimate(self):
        self.rpc.side_effect = ["0x2", "0x2", hex(37554501)]
        sep.deploy(*self.args, False)
        self.rpc.side_effect = ["0x2", "0x3"]
        with self.assertRaisesRegex(ValueError, "pending"):
            sep.deploy(*self.args, True)
        self.rpc.side_effect = ["0x2", "0x2", hex(50_000_000)]
        with self.assertRaisesRegex(ValueError, "gas exceeds"):
            sep.deploy(*self.args, True)
        self.run_tool.assert_not_called()
        self.submit.assert_not_called()

    def test_resume_uses_saved_bytes_and_verifies_runtime(self):
        legacy = sep.HOME / "contract-registry-implementation.json"
        legacy.write_text("previous deployment")
        self.rpc.side_effect = ["0x2", "0x2", hex(37554501), hex(10**18),
                                {"baseFeePerGas": "0x10"}, "0xabcd"]
        self.run_tool.side_effect = ["Computed Address: 0x1234", "0x02ab", "0xhash", "0xcode"]
        self.submit.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            sep.deploy(*self.args, True)
        self.assertEqual(legacy.read_text(), "previous deployment")
        self.assertTrue((sep.HOME / "contract-registry-implementation-v0.1.0.json").is_file())
        tx = self.submit.call_args.args[1]
        self.assertEqual(tx["raw"], "0x02ab")
        with self.assertRaisesRegex(ValueError, "journal mismatch"):
            sep.deploy(*self.args[:3], "changed", True)
        self.submit.side_effect = None
        self.submit.return_value = {"hash": tx["hash"], "block_number": "0x45"}
        self.run_tool.side_effect = ["0xhash", "0xwrong"]
        self.rpc.side_effect = ["0xabcdef"]
        with self.assertRaisesRegex(ValueError, "deployed runtime"):
            sep.deploy(*self.args, True)
        self.assertEqual(self.submit.call_args.args[1], tx)
        self.rpc.assert_called_with("l1", "eth_getCode", ["0x1234", "0x45"])
