"""Mocked governance wrapper checks: never contacts a chain or signs a transaction."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[3]


@unittest.skipUnless(shutil.which("jq"), "jq is required")
class GovernanceDeployTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="eez-governance-port-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for directory in ("scripts/governance", "contracts", "bin"):
            (self.root / directory).mkdir(parents=True)
        self.script = self.root / "scripts/governance/deploy-runtime-governance.sh"
        shutil.copy2(REPO / "scripts/governance/deploy-runtime-governance.sh", self.script)
        self.config = {
            "l1_chain_id": 31337,
            "manager": "0x" + "11" * 20,
            "eez_registry": "0x" + "22" * 20,
            "rollup_id": 1,
            "authority": "0x" + "33" * 20,
            "technical_committee": "0x" + "66" * 20,
            "manager_proxy_admin": "0x" + "77" * 20,
            "finality_budget": 100,
            "source_domain": "0x" + "44" * 32,
            "min_delay": 100,
            "min_notice": 1000,
            "cancel_notice": 200,
            "genesis_release": {
                "runtimeVersion": 0,
                "releaseHash": "0x" + "55" * 32,
                "nodeArtifactHash": "0x" + "66" * 32,
                "guestArtifactHash": "0x" + "77" * 32,
                "programVKey": "0x" + "00" * 32,
            },
        }
        self.config_path = self.root / "config.json"
        self.genesis = self.root / "genesis.json"
        shutil.copyfile(REPO / "genesis.dev.json", self.genesis)
        self.pins = self.root / "pins.json"
        self.log = self.root / "forge.log"
        self.env = {**os.environ, "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}",
                    "EEZ_L1_RPC_URL": "http://example.invalid",
                    "FORGE_LOG": str(self.log)}
        self.env.pop("EEZ_L2_BLOCK_TIME_MS", None)
        self.tool("cargo", '''
[[ "$*" == *"-p hydration-governance --example genesis_identity --"* ]] || exit 90
[[ "${TEST_POLICY_FAIL:-0}" == 0 ]] || { echo "invalid reader policy" >&2; exit 1; }
jq -n --slurpfile genesis "${@: -2:1}" --slurpfile config "${!#}" '
  {chain_id:"31338", genesis_hash:("0x" + ("8" * 64)), genesis_timestamp:1000,
   l2_block_seconds:$genesis[0].config.rollupX.blockIntervalSeconds,
   reader_policy:($config[0] | {l1_chain_id, eez_registry, rollup_id,
                  max_entries:(.max_entries // 100), supported_releases:(.supported_releases // [.genesis_release])})}'
''')
        self.tool("cast", '''
case "$1" in
    chain-id) echo "${TEST_L1_CHAIN_ID:-31337}" ;;
    call)
        case "$3" in
            'EEZContract()(address)') echo 0x2222222222222222222222222222222222222222 ;;
            'rollupId()(uint64)') echo 1 ;;
            'CONTROLLER()(address)') echo "${TEST_CONTROLLER:-0x4444444444444444444444444444444444444444}" ;;
            'owner()(address)')
                if [[ "$2" == 0x77* && "${TEST_ADMIN_FAIL:-0}" == 1 ]]; then echo 0x1111111111111111111111111111111111111111
                else echo 0x4444444444444444444444444444444444444444; fi ;;
            *) exit 91 ;;
        esac ;;
    code) echo "${TEST_CODE:-0x6000}" ;;
    keccak) echo 0x9999999999999999999999999999999999999999999999999999999999999999 ;;
    *) exit 92 ;;
esac
''')
        self.tool("forge", '''
printf '%s\\n' "$@" >> "$FORGE_LOG"
[[ "${TEST_FORGE_FAIL:-0}" == 0 ]] || { echo 'fixture simulation failed'; exit 93; }
echo GOVERNANCE_EXECUTOR=0x4444444444444444444444444444444444444444
echo EXECUTION_SCHEDULE=0x5555555555555555555555555555555555555555
''')

    def tool(self, name, body):
        path = self.root / "bin" / name
        path.write_text("#!/usr/bin/env bash\nset -euo pipefail\n" + body)
        path.chmod(0o755)

    def run_script(self, *args):
        self.config_path.write_text(json.dumps(self.config))
        return subprocess.run(["bash", str(self.script), str(self.config_path), str(self.genesis),
                               str(self.pins), *args], env=self.env, text=True,
                              capture_output=True, check=False)

    def test_simulation_is_default_and_does_not_write_pins(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.pins.exists())
        self.assertIn("Simulation only", result.stdout)
        self.assertIn("DeployRuntimeGovernance", self.log.read_text())

    def test_explicit_mock_broadcast_writes_local_allowlist_and_proxy_getter_pins(self):
        result = self.run_script("--broadcast")
        self.assertEqual(result.returncode, 0, result.stderr)
        pins = json.loads(self.pins.read_text())
        self.assertEqual(pins["supported_releases"], [self.config["genesis_release"]])
        self.assertEqual(pins["l2_chain_id"], "31338")
        self.assertEqual(pins["l2_genesis_timestamp"], 1000)
        self.assertEqual(pins["l2_block_seconds"], 1)
        log = self.log.read_text()
        self.assertIn(",1000,1,1000,200,100,", log)
        self.assertEqual(log.count("--slow"), 2)
        self.assertLess(log.index("DeployRuntimeGovernance"),log.index("handoff("))
        self.assertEqual(log.count(self.config["technical_committee"] + ","), 2)
        self.assertEqual(log.count(self.config["manager_proxy_admin"] + ","), 2)
        self.assertEqual(pins["max_entries"], 100)
        self.assertEqual(pins["controller"], "0x" + "44" * 20)
        self.assertEqual(pins["controller_code_hash"], "0x" + "99" * 32)
        self.assertEqual(pins["schedule_code_hash"], "0x" + "99" * 32)

    def test_defaults_to_one_day_and_only_simulates_deployment(self):
        del self.config["min_delay"]
        self.config["min_notice"] = 3 * 86400
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(",86400),", self.log.read_text())
        self.assertNotIn("handoff(", self.log.read_text())

    def test_invalid_roles_and_timing_stop_before_forge(self):
        original = self.config.copy()
        for field, value in (("technical_committee", original["authority"]),
                             ("manager_proxy_admin", None), ("technical_committee", ""),
                             ("min_delay", 400), ("min_delay", 0), ("min_delay", None),
                             ("finality_budget", 200), ("finality_budget", 0)):
            with self.subTest(field=field, value=value):
                self.config = dict(original)
                if value is None:
                    del self.config[field]
                else:
                    self.config[field] = value
                result = self.run_script("--broadcast")
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.log.exists())
                self.assertFalse(self.pins.exists())

    def test_deployment_checks_precede_handoff(self):
        for name, value in (("TEST_CODE", "0x"), ("TEST_CONTROLLER", "0x" + "88" * 20)):
            with self.subTest(name=name):
                self.env[name] = value
                result = self.run_script("--broadcast")
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("handoff(", self.log.read_text())
                self.assertFalse(self.pins.exists())
                del self.env[name]

    def test_partial_handoff_never_writes_pins(self):
        self.env["TEST_ADMIN_FAIL"] = "1"
        result = self.run_script("--broadcast")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("handoff incomplete", result.stderr)
        self.assertIn("handoff(", self.log.read_text())
        self.assertFalse(self.pins.exists())

    def test_wrong_chain_or_timing_never_reaches_forge(self):
        for changes in ({"TEST_L1_CHAIN_ID": "31339"}, {"EEZ_L2_BLOCK_TIME_MS": "2000"}):
            with self.subTest(changes=changes):
                saved = self.env.copy()
                self.env.update(changes)
                result = self.run_script("--broadcast")
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.log.exists())
                self.assertFalse(self.pins.exists())
                self.env = saved

    def test_refuses_existing_pins_without_overwriting(self):
        self.pins.write_text("preserve")
        result = self.run_script("--broadcast")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.pins.read_text(), "preserve")
        self.assertFalse(self.log.exists())

    def test_rejects_raw_key_or_rpc_override_flags(self):
        for flag in ("--private-key", "--mnemonic", "--rpc-url=http://example.invalid"):
            with self.subTest(flag=flag):
                self.assertNotEqual(self.run_script(flag).returncode, 0)
                self.assertFalse(self.log.exists())

    def test_matching_operator_settings_cannot_override_rendered_genesis(self):
        self.config["l2_block_seconds"] = 2
        self.env["EEZ_L2_BLOCK_TIME_MS"] = "2000"
        result = self.run_script("--broadcast")
        self.assertIn("configured L2 cadence disagrees with genesis", result.stderr)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.log.exists())
        self.assertFalse(self.pins.exists())

    def test_accepts_matching_legacy_cadence_assertions(self):
        self.config["l2_block_seconds"] = 1
        self.env["EEZ_L2_BLOCK_TIME_MS"] = "1000"
        result = self.run_script("--broadcast")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(self.pins.read_text())["l2_block_seconds"], 1)

    def test_policy_preflight_failure_stops_before_forge(self):
        self.env["TEST_POLICY_FAIL"] = "1"
        result = self.run_script("--broadcast")
        self.assertIn("invalid reader policy", result.stderr)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.log.exists())
        self.assertFalse(self.pins.exists())

    def test_failed_simulation_is_visible_and_never_writes_pins(self):
        self.env["TEST_FORGE_FAIL"] = "1"
        result = self.run_script("--broadcast")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("fixture simulation failed", result.stderr)
        self.assertFalse(self.pins.exists())
