#!/usr/bin/env python3
"""Replace the single-node fixture localnet, retaining images and diagnostic volumes."""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import sys
import time

import yaml


LOCAL = Path(__file__).resolve().parents[1]
REPO = LOCAL.parents[2]
sys.path.insert(0,str(LOCAL.parent/"common"))
from stack_config import render as render_compose,merge
import prover_tls
from runtime_lifecycle import job_complete
sys.path.insert(0,str(LOCAL))
from runtime import operation_lock
from builder import start as start_builder
from quorum import enable as enable_quorum
from local_governance import run as governance
from governance import artifacts as governance_artifacts
from mesh import install as install_mesh
STACKS = (
    "eez-localnet-l1", "eez-localnet-414141-prep", "eez-localnet-pbs",
    "eez-localnet-pbs-bootstrap", "eez-localnet-builder", "eez-localnet-boost",
    "eez-localnet-hydrationx", "eez-localnet-hydrationx-deploy", "eez-localnet-explorers",
    "eez-localnet-builder-fund", "eez-localnet-pbs-canary", "eez-localnet-hydrationx-canary",
    "eez-localnet-hydrationx-signers", "eez-localnet-hydrationx-quorum", "eez-localnet-peers",
)
VOLUMES = tuple(f"eez-localnet-414141-{role}" for role in (
    "genesis", "execution", "beacon", "validators", "postgres", "redis", "pbs",
    "builder", "builder-beacon", "explorer-cache",
)) + tuple(f"eez-localnet-hydrationx-424242-{role}" for role in (
    "deployment", "broadcast", "node", "beacon", "explorer-cache",
)) + ("eez-localnet-explorers-postgres",)
SECRETS = (
    "eez-localnet-engine-jwt", "eez-localnet-relay-password", "eez-localnet-postgres-password",
    "eez-localnet-relay-signing-key", "eez-localnet-explorer-postgres-password",
    "eez-localnet-explorer-l1-password", "eez-localnet-explorer-hydrationx-password",
    "eez-localnet-explorer-l1-web-secret", "eez-localnet-explorer-hydrationx-web-secret",
)
TLS_PREFIX = 'eez-localnet-hydrationx-'
TLS_SECRETS = tuple(TLS_PREFIX + name for name in prover_tls.NAMES)
QUORUM_SECRETS = ('eez-localnet-hydrationx-quorum-signer-2', 'eez-localnet-hydrationx-quorum-signer-3')
IMAGE_INPUTS = {
    "EEZ_LOCALNET_NODE_IMAGE": "eez-localnet-hydrationx_composer",
    "EEZ_LOCALNET_SIGNER_IMAGE": "eez-localnet-hydrationx-signers_signer-1",
    "EEZ_LOCALNET_DEPLOY_IMAGE": "eez-localnet-hydrationx-deploy_deploy",
    "EEZ_LOCALNET_BLOCKSCOUT_IMAGE": "eez-localnet-explorers_hydrationx-blockscout",
    "EEZ_LOCALNET_EXPLORER_FRONTEND_IMAGE": "eez-localnet-explorers_hydrationx-web",
}
# Only a full reset can retire the previous layout. Never provision its names.
LEGACY_IMAGES = {
    "EEZ_LOCALNET_NODE_IMAGE": "eez-localnet-l2_eez-node",
    "EEZ_LOCALNET_SIGNER_IMAGE": "eez-localnet-l2_eez-proof-signer",
    "EEZ_LOCALNET_DEPLOY_IMAGE": "eez-localnet-l2-deploy_deploy",
    "EEZ_LOCALNET_BLOCKSCOUT_IMAGE": "eez-localnet-explorers_l2-blockscout",
    "EEZ_LOCALNET_EXPLORER_FRONTEND_IMAGE": "eez-localnet-explorers_l2-web",
}
LEGACY_STACKS = ("eez-localnet", "eez-localnet-l2", "eez-localnet-l2-deploy",
                 "eez-localnet-l2-canary", "eez-localnet-signers", "eez-localnet-quorum")
RESET_STACKS = STACKS + LEGACY_STACKS
RESET_VOLUMES = VOLUMES + tuple(v.replace("-hydrationx-", "-") for v in VOLUMES if "-hydrationx-" in v)
RESET_SECRETS = SECRETS + TLS_SECRETS + QUORUM_SECRETS + (
    "eez-localnet-explorer-l2-password", "eez-localnet-explorer-l2-web-secret",
    "eez-localnet-quorum-signer-2", "eez-localnet-quorum-signer-3",
)
FILES = (
    ("prepare.yml",), ("l1.yml",), ("relay.yml",), ("pbs-bootstrap.yml",),
    ("builder.yml",), ("boost.yml",), ("builder-fund.yml",), ("pbs-canary.yml",),
    ("l2-deploy.yml",), ("signers.yml",), ("l2.yml", "l2-fees.yml"), ("l2-canary.yml",),
    ("explorers.yml",),
)


def run(*args, env=None, input=None, merge_stderr=False):
    result = subprocess.run(args, input=input, text=True, capture_output=True,
                            env=env, timeout=120)
    if result.returncode:
        raise RuntimeError(f"{' '.join(args[:3])} failed: {result.stderr.strip()}")
    return (result.stdout + (result.stderr if merge_stderr else "")).strip()


def docker(*args, **kwargs):
    return run("docker", *args, **kwargs)


def objects(kind):
    ids = docker(kind, "ls", "-q").split()
    return json.loads(docker(kind, "inspect", *ids)) if ids else []


def namespace(obj):
    return obj.get("Spec", {}).get("Labels", {}).get("com.docker.stack.namespace")


def fixture_job(spec):
    return (spec["Name"].startswith(("eez-localnet-", "eez-l2-canary-", "eez-restart-"))
            and spec["TaskTemplate"].get("RestartPolicy", {}).get("Condition") == "none")


def references(spec, network_ids, secret_ids, config_ids=()):
    task = spec["TaskTemplate"]
    container = task["ContainerSpec"]
    return (any(m.get("Type") == "volume" and m.get("Source") in RESET_VOLUMES
                for m in container.get("Mounts", []))
            or any(s["SecretID"] in secret_ids for s in container.get("Secrets", []))
            or any(c["ConfigID"] in config_ids for c in container.get("Configs", []))
            or any(n["Target"] in network_ids for n in task.get("Networks", [])))


def preflight():
    swarm = json.loads(docker("info", "--format", "{{json .Swarm}}"))
    nodes = objects("node")
    if (not swarm.get("ControlAvailable") or len(nodes) != 1
            or nodes[0]["ID"] != swarm["NodeID"]
            or nodes[0]["Spec"].get("Labels", {}).get("platform.data") != "true"):
        raise RuntimeError("Reset requires the single-node manager labelled platform.data=true.")
    services = objects("service")
    by_name = {s["Spec"]["Name"]: s for s in services}
    env = os.environ.copy()
    legacy = any(namespace(s) in LEGACY_STACKS for s in services)
    if legacy and any(namespace(s) == "eez-localnet-l1" or namespace(s).startswith("eez-localnet-hydrationx")
                      for s in services if namespace(s)):
        raise RuntimeError("Mixed localnet layouts; reconcile before reset.")
    for key, service in (LEGACY_IMAGES if legacy else IMAGE_INPUTS).items():
        if key in env:
            if not env[key]:
                raise RuntimeError(f"{key} cannot be empty.")
        elif service in by_name and namespace(by_name[service]) == service.split("_", 1)[0]:
            env[key] = by_name[service]["Spec"]["TaskTemplate"]["ContainerSpec"]["Image"]
        else:
            raise RuntimeError(f"Set {key}; no installed service supplies it.")
    # Full reset installs the fee-enabled fixture profile and both explorers.
    gateways = [by_name.get(f"eez-localnet-explorers_{chain}-gateway") for chain in ("l1", "l2" if legacy else "hydrationx")]
    private = any(s and s.get("Endpoint", {}).get("Spec", {}).get("Ports") for s in gateways)
    env["EEZ_LOCALNET_EXPLORER_ACCESS"] = env.get(
        "EEZ_LOCALNET_EXPLORER_ACCESS", "private-host" if private else "overlay")
    if env["EEZ_LOCALNET_EXPLORER_ACCESS"] not in ("overlay", "private-host"):
        raise RuntimeError("EEZ_LOCALNET_EXPLORER_ACCESS must be overlay or private-host.")
    if env["EEZ_LOCALNET_EXPLORER_ACCESS"] == "private-host":
        run("systemctl", "is-active", "--quiet", "eez-explorer-private-ports.service")
    env["EEZ_LOCALNET_RELAY_PUBLIC_KEY"] = "0x" + "0" * 96  # Render only; replaced after startup.
    files = list(FILES)
    if env["EEZ_LOCALNET_EXPLORER_ACCESS"] == "private-host":
        files[-1] = ("explorers.yml", "explorers-access.yml")
    images = set()
    for group in files:
        args = ["-c","-"]
        composed={}
        for name in group:composed=merge(composed,render_compose(LOCAL/'network.yml',Path(name).stem))
        document=json.dumps(composed)
        # These public inputs are for image/config preflight only. A fresh chain
        # has no peers yet; never return preview values as deployment inputs.
        preview = {**env,
            'EEZ_BUILDER_EXECUTION_PEER':'enode://'+'0'*128+'@127.0.0.1:30303',
            'EEZ_BUILDER_BEACON_PEER':'/dns4/l1-beacon/tcp/9000/p2p/16Uiu2fixture',
            'EEZ_BUILDER_BEACON_BOOTSTRAP':'/dns4/l1-beacon/tcp/9000/p2p/16Uiu2fixture',
            'EEZ_BUILDER_FEE_RECIPIENT':'0x'+'1'*40,
            'EEZ_BUILDER_CONFIG_PATH':'/pbs/builder.toml'}
        rendered = yaml.safe_load(docker("stack", "config", *args, env=preview,input=document))
        images.update(s["image"] for s in rendered["services"].values())
    for image in sorted(images):
        docker("image", "inspect", image)  # Fail before deletion; never build/pull during reset.
    networks = [n for n in objects("network")
                if n.get("Labels", {}).get("com.docker.stack.namespace") in RESET_STACKS]
    secret_ids = {s["ID"] for s in objects("secret") if s["Spec"]["Name"] in RESET_SECRETS}
    configs = [c["ID"] for c in objects("config") if namespace(c) in RESET_STACKS]
    network_ids = {n["Id"] for n in networks}
    owned = []
    for service in services:
        spec = service["Spec"]
        attached = references(spec, network_ids, secret_ids, configs)
        if namespace(service) in RESET_STACKS or (attached and fixture_job(spec)):
            owned.append(service)
        elif attached:
            raise RuntimeError(f"Foreign service uses localnet resources: {spec['Name']}")
    owned_ids = {s["ID"] for s in owned}
    container_ids = docker("container", "ls", "-aq").split()
    containers = json.loads(docker("container", "inspect", *container_ids)) if container_ids else []
    attached_containers = []
    for container in containers:
        if not any(m.get("Name") in RESET_VOLUMES for m in container.get("Mounts", [])):
            continue
        labels = container["Config"].get("Labels") or {}
        if labels.get("com.docker.swarm.service.id") not in owned_ids:
            raise RuntimeError(f"Foreign or orphan container uses a localnet volume: {container['Id']}")
        attached_containers.append(container["Id"])
    return env, owned, networks, configs, attached_containers


def wait_for(description, predicate, seconds):
    print(description, flush=True)
    deadline = time.monotonic() + seconds
    while not predicate():
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Timed out: {description}. Inspect Swarm tasks/logs; no automatic retry.")
        time.sleep(3)


def wait_job(name, seconds):
    def complete():
        ids = docker("service", "ps", "--no-trunc", "-q", name).split()
        if not ids:
            return False
        tasks = json.loads(docker("inspect", *ids))
        if job_complete([{'state':t['Status']['State']} for t in tasks]):
            if tasks[0]['Status'].get('ContainerStatus',{}).get('ExitCode') != 0:
                raise RuntimeError('one-shot job has no successful exit proof')
            return True
        return False
    wait_for(f"Waiting for job {name}", complete, seconds)


def deploy(stack, *files, env):
    composed={}
    for name in files:composed=merge(composed,render_compose(LOCAL/'network.yml',Path(name).stem))
    docker("stack", "deploy", "--detach=true", "--resolve-image", "never", "-c","-",stack,env=env,input=json.dumps(composed))


def helper(action, env):
    return run("bash", str(REPO / "scripts/localnet.sh"), action, env=env)


def check(action, env, seconds):
    output = helper(action, env)
    print(output, flush=True)
    name = re.search(r"Check task exit: docker service ps (\S+)", output)
    if not name:
        raise RuntimeError("Readiness helper did not return a job name.")
    wait_job(name[1], seconds)


def reset(env, owned, networks, configs, containers, seconds):
    tls = prover_tls.issue()
    # Scale every selected task to zero, including standalone checks, before deletion.
    names = [s["Spec"]["Name"] for s in owned]
    if names:
        docker("service", "scale", "--detach=true", *(f"{n}=0" for n in names))
        def stopped():
            for name in names:
                states = docker("service", "ps", "--format", "{{.CurrentState}}", name).splitlines()
                if any(s.split()[0] in ("New", "Pending", "Assigned", "Accepted", "Preparing",
                                       "Ready", "Starting", "Running") for s in states):
                    return False
            return True
        wait_for("Waiting for all localnet tasks to stop", stopped, seconds)
        docker("service", "rm", *names)
    # Swarm can leave completed task containers holding volume references.
    existing = set(docker("container", "ls", "-aq", "--no-trunc").split())
    for container in containers:
        if container in existing:
            # No force: a live task prevents deletion. Swarm may concurrently collect it.
            result = subprocess.run(["docker", "container", "rm", container],
                                    capture_output=True, timeout=30)
            if result.returncode and container in docker("container", "ls", "-aq", "--no-trunc").split():
                raise RuntimeError(f"Container still holds localnet state: {container}")
    if configs:
        docker("config", "rm", *configs)
    for network in networks:
        wait_for(f"Removing network {network['Name']}",
                 lambda n=network: remove_network(n["Id"]), seconds)
    existing_volumes = set(docker("volume", "ls", "-q").split())
    for volume in RESET_VOLUMES:
        if volume in existing_volumes:
            docker("volume", "rm", volume)
    existing_secrets = {s["Spec"]["Name"] for s in objects("secret")}
    for name in RESET_SECRETS:
        if name in existing_secrets:
            docker("secret", "rm", name)
    for name, value in tls.items():
        docker("secret", "create", TLS_PREFIX + name, "-", input=value)
    for name in SECRETS:
        value = "00" + secrets.token_hex(31) if name.endswith("signing-key") else secrets.token_hex(32)
        if name.endswith("web-secret"):
            value = base64.b64encode(secrets.token_bytes(64)).decode()
        docker("secret", "create", name, "-", input=value + "\n")
    for volume in VOLUMES:
        docker("volume", "create", volume)
    helper("prepare", env)
    wait_job("eez-localnet-414141-prep_prepare", seconds)
    helper("start", env)
    check("check", env, seconds)
    finish_setup(env, seconds)


def finish_setup(env, seconds, *, existing=None):
    existing = existing or {}
    def installed(stack, roles):
        names={name for name in existing if name.startswith(stack+"_")}
        if not names:return False
        expected={stack+"_"+role for role in roles}
        if names!=expected:raise RuntimeError("Partial/unrecognized localnet stack: "+stack)
        for name in names:
            if namespace(existing[name])!=stack:raise RuntimeError("Unexpected stack ownership: "+name)
        return True
    def install(stack, *files, env):
        roles=render_compose(LOCAL/"network.yml",Path(files[0]).stem)["services"]
        if not installed(stack,roles):deploy(stack,*files,env=env)
    install("eez-localnet-pbs", "relay.yml", env=env)
    def relay_ready():
        logs = docker("service", "logs", "--raw", "eez-localnet-pbs_relay-api", merge_stderr=True)
        keys = re.findall(r"Using BLS key[^\n]*(0x[0-9a-f]{96})", logs)
        if keys:
            env["EEZ_LOCALNET_RELAY_PUBLIC_KEY"] = keys[-1]
        return bool(keys)
    wait_for("Waiting for relay migrations and public BLS identity", relay_ready, seconds)
    install("eez-localnet-pbs-bootstrap", "pbs-bootstrap.yml", env=env)
    wait_job("eez-localnet-pbs-bootstrap_bootstrap", seconds)
    install("eez-localnet-builder-fund", "builder-fund.yml", env=env)
    wait_job("eez-localnet-builder-fund_fund", seconds)
    if not installed("eez-localnet-builder", ("builder", "builder-beacon")):
        start_builder(env=env,timeout=seconds)
    install("eez-localnet-boost", "boost.yml", env=env)
    # A quiet fresh chain may produce no bids until the builder receives work.
    install("eez-localnet-pbs-canary", "pbs-canary.yml", env=env)
    wait_job("eez-localnet-pbs-canary_canary", seconds)
    check("check-pbs", env, seconds)
    if not installed("eez-localnet-hydrationx-deploy", ("deploy",)):
        helper("l2-deploy", env)
    wait_job("eez-localnet-hydrationx-deploy_deploy", seconds)
    signers = "eez-localnet-hydrationx-signers"
    if any(name in existing for name in (signers+"_signer-2", signers+"_signer-3")):
        installed(signers, ("signer-1", "signer-2", "signer-3"))
    else:
        install(signers, "signers.yml", env=env)
    install("eez-localnet-hydrationx", "l2.yml", "l2-fees.yml", env=env)
    # Empty-block policy may retain a genesis safe head until there is actual work.
    install("eez-localnet-hydrationx-canary", "l2-canary.yml", env=env)
    wait_job("eez-localnet-hydrationx-canary_canary", seconds)
    enable_quorum(env, seconds)
    governance("enable-governance")
    install_mesh(seconds, wait_job)
    if not installed("eez-localnet-explorers", render_compose(LOCAL/"network.yml", "explorers")["services"]):
        helper("explorer-prepare", env)
        helper("explorer-start", env)
    check("check-all", env, seconds)
    check("check-explorers", env, seconds)
    print("Localnet ready: L1 414141 / L2 424242, both explorers installed.", flush=True)


def remove_network(identifier):
    current = {n["Id"] for n in objects("network")}
    if identifier not in current:
        return True
    result = subprocess.run(["docker", "network", "rm", identifier], capture_output=True, timeout=30)
    return result.returncode == 0


def resume(env, services, seconds):
    existing={service["Spec"]["Name"]:service for service in services}
    for name,service in existing.items():
        stack=name.split("_",1)[0]
        if stack in STACKS and namespace(service)!=stack:
            raise RuntimeError("Unexpected stack ownership: "+name)
    required={"eez-localnet-l1_"+role for role in ("execution","beacon","validator")}
    if not required.issubset(existing):raise RuntimeError("Resume requires the installed L1; use reset for a fresh network.")
    if not set(SECRETS + TLS_SECRETS).issubset({secret["Spec"]["Name"] for secret in objects("secret")}):
        raise RuntimeError("Missing localnet secrets; recover existing credentials before resuming.")
    if not set(VOLUMES).issubset(set(docker("volume","ls","-q").split())):
        raise RuntimeError("Missing localnet volumes; recover existing state before resuming.")
    wait_job("eez-localnet-414141-prep_prepare",seconds)
    check("check",env,seconds)
    finish_setup(env,seconds,existing=existing)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--resume", action="store_true", help="complete existing setup without deleting state or repeating submitted jobs")
    mode.add_argument("--yes", action="store_true", help="delete all current localnet state and recreate it")
    mode.add_argument("--repair-peers", action="store_true", help="bind persistent beacon peers on an installed full localnet")
    args = parser.parse_args()
    seconds = os.environ.get("EEZ_LOCALNET_SETUP_WAIT_SECONDS", "3600")
    if not re.fullmatch(r"[1-9][0-9]{0,3}", seconds):
        parser.error("EEZ_LOCALNET_SETUP_WAIT_SECONDS must be 1..9999.")
    # Builder startup is called in-process while this same lock is held.
    with operation_lock():
        plan = preflight()
        env, owned, _, _, _ = plan
        if (args.resume or args.repair_peers) and any(namespace(s) in LEGACY_STACKS for s in owned):
            raise RuntimeError("Legacy localnet requires its original checkout or a full reset.")
        if args.repair_peers:
            install_mesh(int(seconds), wait_job)
            return
        if args.resume:
            print("Resuming existing localnet; submitted jobs are inspected, never rebroadcast.",flush=True)
            resume(env,objects("service"),int(seconds))
            return
        print("Reset deletes current L1/L2 chains, validators, relay databases, explorer indexes and localnet secrets.")
        print("Services: " + " ".join(s["Spec"]["Name"] for s in owned))
        print("Volumes: " + " ".join(RESET_VOLUMES))
        print(f"Swarm secrets eligible for removal: {len(RESET_SECRETS)}")
        print("Images retained; unrelated services, old-network archives, evidence and compiler caches retained.")
        for key in (*IMAGE_INPUTS, "EEZ_LOCALNET_EXPLORER_ACCESS"):
            print(f"{key}={shlex.quote(env[key])}")
        if not args.yes:
            print("Plan only. To destroy and recreate this localnet: bash scripts/localnet.sh reset --yes")
            return
        print("Recreating from the current checkout; no image builds or pulls.", flush=True)
        if not hasattr(os, 'setns'):
            raise RuntimeError("Localnet governance requires Linux and Python 3.12+.")
        governance_artifacts()  # Fail before removing any resource if preparation is incomplete.
        reset(*plan, int(seconds))


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.TimeoutExpired, OSError, ValueError) as error:
        print(f"Reset stopped: {error}", file=sys.stderr)
        sys.exit(1)
