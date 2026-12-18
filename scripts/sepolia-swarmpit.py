#!/usr/bin/env python3
"""Stage public Sepolia L1 sync before handing the execution database to Composer."""
import argparse
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys
import time

import yaml

SWARM = Path(__file__).resolve().parents[1] / "deploy/swarm"
sys.path.insert(0, str(SWARM / "common"))
from swarmpit import PreflightError, SwarmpitClient  # noqa: E402

ROOT = SWARM / "sepolia"
STACK = "eez-sepolia-sync"
HOME = Path.home() / ".config"


class Sepolia(SwarmpitClient):
    stack_pattern = STACK + r"(?:-check-[0-9a-f]{12})?"


def require(ok, message):
    if not ok:
        raise PreflightError(message)


def render(node):
    require(re.fullmatch(r"[a-z0-9]{25}", node), "invalid Swarm node ID")
    spec = yaml.safe_load((ROOT / "sync.yml").read_text().replace("__NODE_ID__", node))
    # Compose aliases must not link the replica counts during the later handoff.
    return json.loads(json.dumps(spec))


def save(path, state):
    tmp = path.with_suffix(".tmp")
    with tmp.open("x") as stream:
        json.dump(state, stream, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)


def bootstrap(api, node, directory):
    spec = render(node)
    nodes = api.get("nodes")
    require(any(n.get("id") == node and n.get("state") == "ready" and
                n.get("availability") == "active" and n.get("arch") == "x86_64" and
                n.get("os") == "linux" for n in nodes), "expected an active amd64 Linux node")
    directory.mkdir(mode=0o700, exist_ok=True)
    require(directory.is_dir() and not directory.is_symlink() and
            directory.stat().st_uid == os.getuid() and directory.stat().st_mode & 0o077 == 0,
            "private operator directory required")
    with (directory / "sync.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        provision(api, node, directory, spec)


def provision(api, node, directory, spec):
    journal = directory / "sync.json"
    guard = (ROOT / "sync.sh").read_bytes()
    plan = dict(target=api.base, node=node, compose=spec,
                guard_sha256=hashlib.sha256(guard).hexdigest())
    if journal.exists():
        state = json.loads(journal.read_text())
        require(state["plan"] == plan, "saved target or stack changed, inspect before continuing")
        require(not state.get("pending"), "inconclusive write, reconcile in Swarmpit before retrying")
    else:
        for kind, field, names in [
            ("stacks", "stackName", {STACK}),
            ("services", "serviceName", {STACK + "_" + role for role in spec["services"]}),
            ("networks", "networkName", {STACK + "_default"}),
            *[(k, k[:-1] + "Name", {v["name"] for v in spec[k].values()})
              for k in ("volumes", "secrets", "configs")],
        ]:
            require(not any(x.get(field) in names for x in api.get(kind)),
                    f"existing Sepolia {kind} without matching state")
        state = dict(plan=plan, created={})
        with journal.open("x") as stream:
            json.dump(state, stream)
    key = directory / "engine-jwt"
    if not key.exists() and not state["created"]:
        with open(key, "x", opener=lambda name, flags: os.open(name, flags, 0o600)) as stream:
            stream.write(secrets.token_hex(32))
    require(key.is_file() and not key.is_symlink() and key.stat().st_uid == os.getuid()
            and key.stat().st_mode & 0o077 == 0 and re.fullmatch(rb"[0-9a-f]{64}", key.read_bytes()),
            "expected the private Sepolia engine JWT")

    def create(kind, field, name, **values):
        require(name.startswith("eez-sepolia-"), "invalid Sepolia resource name")
        if name in state["created"]:
            require(any(item.get("stackName" if kind == "stacks" else field) == name and (kind == "stacks" or
                        item.get("id") == state["created"][name]) for item in api.get(kind)),
                    f"saved {kind} identity missing or changed")
            return
        state["pending"] = name
        save(journal, state)
        result = api.request("POST", kind, {field: name, **values})
        state["created"][name] = name if kind == "stacks" else result["id"]
        del state["pending"]
        save(journal, state)

    for volume in spec["volumes"].values():
        create("volumes", "volumeName", volume["name"], driver="local", options=[])
    create("secrets", "secretName", spec["secrets"]["jwt"]["name"],
           data=base64.b64encode(key.read_bytes()).decode())
    create("configs", "configName", spec["configs"]["guard"]["name"],
           data=base64.b64encode(guard).decode())
    create("stacks", "name", STACK, spec={"compose": json.dumps(spec)})


def status(api):
    services = api.get("stacks/" + STACK + "/services")
    result = {}
    for service in services:
        name = service["serviceName"]
        require(service["stack"] == STACK and name in (STACK + "_execution", STACK + "_beacon"),
                "unexpected Sepolia service")
        tasks = api.get(f"services/{service['id']}/tasks")
        result[name] = [t["state"] for t in tasks]
    return result


def check(api):
    """Run on the stack's private network without exposing either API."""
    services = status(api)
    require(len(services) == 2 and all(tasks.count("running") == 1 for tasks in services.values()),
            "both Sepolia clients must be running")
    name = STACK + "-check-" + secrets.token_hex(6)
    spec = {"version": "3.8", "networks": {"sync": {"external": True, "name": STACK + "_default"}},
            "services": {"probe": {
                "image": "python@sha256:8f4d8ec8d5b2dfa4e337d6d8daf296a1f71203635ba2a1986873e3f617ec8391",
                "networks": ["sync"], "entrypoint": ["python3", "-c", (ROOT / "check.py").read_text()],
                "logging": {"driver": "json-file", "options": {"max-size": "1m", "max-file": "1"}},
                "deploy": {"replicas": 1, "restart_policy": {"condition": "none"},
                           "resources": {"limits": {"cpus": "0.5", "memory": "128M"}}}}}}
    require(not any(s.get("stackName") == name for s in api.get("stacks")), "probe already exists")
    print("Checking Sepolia through", name, flush=True)
    api.request("POST", "stacks", {"name": name, "spec": {"compose": json.dumps(spec)}})
    deadline = time.monotonic() + 180
    path = "stacks/" + name
    while time.monotonic() < deadline:
        time.sleep(3)
        jobs = api.get(path + "/services")
        if not jobs:
            continue
        require(len(jobs) == 1 and jobs[0]["serviceName"] == name + "_probe"
                and jobs[0]["stack"] == name, "unexpected probe services")
        tasks = api.get("services/" + jobs[0]["id"] + "/tasks")
        if not tasks or tasks[0]["state"] not in ("complete", "failed", "rejected"):
            continue
        require(len(tasks) == 1, "multiple probe attempts")
        task = tasks[0]
        if task["state"] == "complete":
            code = 0
        else:
            match = re.fullmatch(r"task: non-zero exit \(([0-9]+)\)", task["status"].get("error") or "")
            require(match is not None, "probe failed to start, inspect retained task")
            code = int(match[1])
            require(code in (13, 14, 15, 16, 20, 21, 22) or 32 <= code <= 121,
                    f"probe failed with exit {code}, inspect retained task")
        saved = api.get(path + "/file")
        require(yaml.safe_load(saved["spec"]["compose"]) == spec, "probe specification changed")
        api.request("DELETE", path)
        for _ in range(15):
            if not api.get(path + "/services"):
                api.request("DELETE", path + "/file")
                return code
            time.sleep(1)
        raise PreflightError("probe cleanup pending")
    raise PreflightError("probe timed out, inspect retained task")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["render", "bootstrap", "status", "check"])
    parser.add_argument("--node-id")
    parser.add_argument("--url", default=os.environ.get("X_SWARMPIT_URL"))
    args = parser.parse_args()
    if args.command in ("render", "bootstrap") and not args.node_id:
        parser.error("--node-id required for bootstrap or render")
    if args.command == "render":
        print(json.dumps(render(args.node_id), indent=2))
        return
    if not args.url:
        parser.error("set X_SWARMPIT_URL or pass --url")
    api = Sepolia(args.url, HOME / "x-swarmpit-token")
    if args.command == "bootstrap":
        bootstrap(api, args.node_id, HOME / "eez-sepolia")
    if args.command == "check":
        code = check(api)
        if 32 <= code <= 121:
            stage, band = divmod(code - 32, 30)
            label = ("headers", "bodies", "execution")[stage]
            print(f"Syncing, {label} checkpoint at least {band * 500_000:,}")
            sys.exit(20)
        print({0: "Sepolia synced", 13: "No execution peers", 14: "No beacon peers",
               15: "Beacon cannot reach execution client", 16: "No beacon head",
               20: "Both clients have peers, sync in progress", 21: "Execution head stale or missing",
               22: "Waiting for finality or beacon catch-up"}[code])
        sys.exit(code)
    print(json.dumps(status(api), indent=2))


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except PreflightError as error:
        sys.exit(f"sepolia: {error}")
    except (OSError, KeyError, ValueError, TypeError):
        sys.exit("sepolia: invalid configuration, operator state or API response")
