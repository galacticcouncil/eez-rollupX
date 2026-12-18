#!/usr/bin/env python3
"""Prepare Lark rollup bundles and operate its dedicated L1/PBS through Swarmpit."""

import argparse
import json
from pathlib import Path
import re
import sys
import urllib.request

import yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/swarm/common"))
from stack_config import load as load_compose
from governance import GovernanceError
from swarmpit import NoRedirects, PreflightError, SwarmpitClient


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "deploy/swarm/lark"))
from lifecycle import CONFIG_NAME, RESOURCE_NAME, DeploymentError, Lifecycle, State  # noqa: E402
from pbs import PbsLifecycle  # noqa: E402
from rollup_lifecycle import RollupLifecycle  # noqa: E402
from images import verify as verify_rollup_images  # noqa: E402
from rollup import prepare as prepare_rollup, read_inputs  # noqa: E402


class Swarmpit(SwarmpitClient):
    stack_pattern = RESOURCE_NAME

    def post(self, resource, body):
        fields = {"volumes": "volumeName", "secrets": "secretName", "configs": "configName"}
        if resource in fields:
            name = body.get(fields[resource], "")
            # File-derived config names can retain an extension (nginx.conf).
            pattern = CONFIG_NAME if resource == "configs" else RESOURCE_NAME
            if resource == "volumes":
                pattern = r"eez-lark-(?:686868-|[a-z])[a-z0-9-]*"
            allowed = bool(re.fullmatch(pattern, name))
        elif resource == "stacks" or re.fullmatch(rf"stacks/{RESOURCE_NAME}", resource):
            name = body.get("name", "")
            allowed = bool(re.fullmatch(RESOURCE_NAME, name))
            allowed = allowed and (resource == "stacks" or resource == "stacks/" + name)
        else:
            allowed = False
        if not allowed:
            raise PreflightError("writes are restricted to dedicated eez-lark resources")
        return self.request("POST", resource, body)

    def delete(self, resource):
        if re.fullmatch(rf"stacks/{RESOURCE_NAME}(?:/file)?", resource):
            return self.request("DELETE", resource)
        if re.fullmatch(r"configs/[a-z0-9]{25}", resource):
            identity = resource.split('/')[1]
            if any(item.get('id') == identity and re.fullmatch(CONFIG_NAME, item.get('configName', ''))
                   for item in self.get('configs')):
                return self.request("DELETE", resource)
        raise PreflightError("cleanup deletes only dedicated EEZ job stacks and configs")


def inventory(api):
    nodes, services, stacks, networks = (api.get(name) for name in
                                        ("nodes", "services", "stacks", "networks"))
    if not all(isinstance(value, list) and all(isinstance(item, dict) for item in value)
               for value in (nodes, services, stacks, networks)):
        raise PreflightError("unexpected Swarmpit inventory format")
    def node_summary(node):
        result = {key: node[key] for key in (
            "id", "nodeName", "role", "state", "availability", "labels",
            "arch", "os", "resources") if key in node}
        stats = node.get("stats") or {}
        result["stats"] = {group: {key: values[key] for key in fields if key in values}
            for group, fields in (
                ("cpu", ("cores", "usedPercentage")),
                ("memory", ("total", "free", "used", "usedPercentage")),
                ("disk", ("total", "free", "used", "usedPercentage")))
            if isinstance(values := stats.get(group), dict)}
        return result
    def service_summary(service):
        result = {key: service[key] for key in (
            "id", "serviceName", "stack", "state", "replicas") if key in service}
        status = service.get("status") or {}
        result["status"] = {key: status[key] for key in ("tasks", "update") if key in status}
        return result
    # Select fields explicitly. Never persist raw services, configs or secrets.
    return {"operation": "read-only", "l1_chain_id": 686868, "l2_chain_id": 696969,
        "nodes": [node_summary(node) for node in nodes],
        "services": [service_summary(service) for service in services],
        "stacks": [{key: stack[key] for key in ("stackName", "state") if key in stack}
                   for stack in stacks],
        "networks": [{key: network[key] for key in ("id", "networkName", "driver", "scope")
                      if key in network} for network in networks]}


def render_l1(node_id, fee_recipient):
    if not re.fullmatch(r"[a-z0-9]{25}", node_id):
        raise PreflightError("select a Swarm node ID from inspect")
    if (not re.fullmatch(r"0x[0-9a-fA-F]{40}", fee_recipient)
            or int(fee_recipient, 16) == 0):
        raise PreflightError("fee recipient must be a nonzero Ethereum address")
    fixtures = json.loads((REPO / "genesis.dev.json").read_text())["alloc"]
    funded = {address.lower() for address, value in fixtures.items()
              if int(value.get("balance", "0"), 0) > 0}
    if fee_recipient.lower().removeprefix("0x") in {a.removeprefix("0x") for a in funded}:
        raise PreflightError("Lark requires its own accounts, not funded local fixtures")
    source = json.dumps(load_compose(REPO / "deploy/swarm/lark/network.yml","l1"))
    for name, value in (("EEZ_LARK_DATA_NODE", node_id),
                        ("EEZ_LARK_FEE_RECIPIENT", fee_recipient.lower())):
        source = re.sub(r"\$\{" + name + r":\?[^}]+\}", value, source)
    if "${" in source:
        raise PreflightError("unresolved Lark stack input")
    return yaml.safe_load(source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("inspect", help="read-only cluster inventory")
    inspect.add_argument("--url", required=True, help="direct Swarmpit HTTPS origin")
    inspect.add_argument("--token-file", type=Path,
                         default=Path.home() / ".config/lark-swarmpit-token")
    render = commands.add_parser("render-l1", help="render a public L1 stack to stdout, offline")
    render.add_argument("--node-id", required=True)
    render.add_argument("--fee-recipient", required=True)
    bundle = commands.add_parser("prepare-rollup", help="prepare public L2/deploy/explorer stacks offline; no keys or deployment")
    bundle.add_argument("--inputs", type=Path, required=True, help="public role, genesis receipt and image inputs")
    verify = commands.add_parser("verify-rollup-images", help="verify anonymous GHCR access and runtime manifest identities")
    verify.add_argument("--images", type=Path, required=True)
    verify.add_argument("--runtime-manifest", type=Path, required=True)
    governance = ("stage-governance", "enable-governance", "check-governance")
    for command in (*governance, "bootstrap-l1", "l1-start", "l1-stop", "l1-status", "l1-check",
                    "bootstrap-pbs", "bootstrap-rollup", "enable-quorum", "fund-test-wallets", "fund-reserves", "upgrade-node", "export-fork-config", "cleanup", "repair-l1-sync", "expose", "up", "down", "status", "check", "diagnose", "retry-canary", "probe-pbs", "restart-builder"):
        operation = commands.add_parser(command)
        operation.add_argument("--url", required=True)
        operation.add_argument("--token-file", type=Path,
                               default=Path.home() / ".config/lark-swarmpit-token")
        operation.add_argument("--state-dir", type=Path, default=Path.home() / ".config/eez-lark")
        operation.add_argument("--timeout", type=int, default=3600)
        if command == "cleanup":
            operation.add_argument("--apply", action="store_true", help="remove completed jobs and unused configs; default previews")
        if command == "export-fork-config":
            operation.add_argument("--output", type=Path, required=True, help="new local file for the public deployed L2 genesis")
        if command == "bootstrap-l1":
            operation.add_argument("--node-id", required=True)
            operation.add_argument("--validator-tool", type=Path, required=True,
                                   help="eth2-val-tools extracted by deploy/swarm/lark/scripts/tools.sh")
        if command in (*governance, "bootstrap-pbs", "probe-pbs", "bootstrap-rollup", "enable-quorum", "fund-test-wallets", "fund-reserves"):
            operation.add_argument("--cast", type=Path, required=True, help="pinned Foundry 1.7.1 cast binary")
        if command == "bootstrap-rollup":
            operation.add_argument("--images", type=Path, required=True, help="JSON object with five GHCR digest references")
            operation.add_argument("--runtime-manifest", type=Path, required=True, help="schema-2 runtime manifest (CI release or manual staging build)")
        if command == "upgrade-node":
            operation.add_argument("--image", required=True, help="published GHCR node digest for a compatible RPC-only update")
            operation.add_argument("--runtime-manifest", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "inspect":
            result = inventory(Swarmpit(args.url, args.token_file))
        elif args.command == "verify-rollup-images":
            result = verify_rollup_images(read_inputs(args.images), read_inputs(args.runtime_manifest))
        elif args.command == "prepare-rollup":
            result = prepare_rollup(read_inputs(args.inputs))
        elif args.command == "render-l1":
            result = render_l1(args.node_id, args.fee_recipient)
        else:
            if not 30 <= args.timeout <= 7200:
                raise PreflightError("timeout must be between 30 and 7200 seconds")
            api = Swarmpit(args.url, args.token_file)
            with State(args.state_dir, api.base, readonly=args.command in ("l1-status", "status") or (args.command == "cleanup" and not args.apply)) as state:
                lifecycle = RollupLifecycle(api, state, render_l1, args.timeout)
                if args.command == "bootstrap-l1":
                    result = lifecycle.bootstrap(args.node_id, args.validator_tool)
                elif args.command == "l1-start":
                    result = lifecycle.scale(1)
                elif args.command == "l1-stop":
                    result = lifecycle.scale(0)
                elif args.command == "l1-check":
                    result = lifecycle.check()
                elif args.command == "bootstrap-pbs":
                    result = lifecycle.bootstrap_pbs(args.cast)
                elif args.command == "bootstrap-rollup":
                    result = lifecycle.bootstrap_rollup(read_inputs(args.images), read_inputs(args.runtime_manifest), args.cast)
                elif args.command == "expose":
                    result = lifecycle.expose()
                elif args.command == "fund-test-wallets":
                    result = lifecycle.fund_test_wallets(args.cast)
                elif args.command == "fund-reserves":
                    result = lifecycle.fund_reserves(args.cast)
                elif args.command == "upgrade-node":
                    result = lifecycle.upgrade_node(args.image,read_inputs(args.runtime_manifest))
                elif args.command == "export-fork-config":
                    result = lifecycle.export_fork_config(args.output)
                elif args.command == "cleanup":
                    from cleanup import cleanup
                    result = cleanup(lifecycle, apply=args.apply)
                elif args.command in governance:
                    from lark_governance import run
                    result = run(lifecycle, args.cast, args.command)
                elif args.command == "enable-quorum":
                    result = lifecycle.enable_quorum(args.cast)
                elif args.command == "repair-l1-sync":
                    result = lifecycle.repair_l1_sync()
                elif args.command in ("up", "down"):
                    result = lifecycle.all_scale(int(args.command == "up"))
                elif args.command == "check":
                    result = lifecycle.rollup_check() if state.data.get('rollup') else lifecycle.pbs_check() if state.data.get('pbs') else lifecycle.check()
                elif args.command == "diagnose":
                    result = lifecycle.diagnose()
                elif args.command == "retry-canary":
                    result = lifecycle.retry_canary()
                elif args.command == "probe-pbs":
                    result = lifecycle.probe(args.cast)
                elif args.command == "restart-builder":
                    result = lifecycle.restart_builder()
                else:
                    result = lifecycle.status()
        # JSON is valid YAML and is accepted as a Compose document by Swarm.
        print(json.dumps(result, indent=2))
    except (PreflightError, DeploymentError, GovernanceError) as error:
        print(f"lark-swarmpit: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("lark-swarmpit: interrupted; submitted EEZ jobs remain running and retained", file=sys.stderr)
        return 130
    except (OSError, ValueError, TypeError):
        print("lark-swarmpit: invalid input or unreadable private configuration/state", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
