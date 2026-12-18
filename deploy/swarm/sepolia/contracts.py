#!/usr/bin/env python3
"""Prepare the Sepolia registry implementation and three ECDSA verifiers before genesis."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "deploy/swarm/common"))
from recorded import receipt, send_recorded  # noqa: E402

HOME = Path.home() / ".config/eez-sepolia"
RPC = "https://ethereum-sepolia-rpc.publicnode.com"
CHAIN = 11155111
MAX_PRICE = 60_000_000
# Preserve the pre-release implementation journal. The three verifier
# deployments are reusable only if their full creation bytes still match.
REGISTRY = "registry-implementation-v0.1.0"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def run(*args):
    result = subprocess.run(args, cwd=ROOT / "contracts", capture_output=True, text=True)
    require(result.returncode == 0, f"{args[0]} {args[1]} failed")
    return result.stdout.strip()


def rpc(layer, method, params):
    require(layer == "l1", "expected L1")
    return json.loads(run("cast", "rpc", "--rpc-url", RPC, "--raw", method, json.dumps(params)))


def private(path):
    require(not path.is_symlink() and path.stat().st_uid == os.getuid()
            and path.stat().st_mode & 0o077 == 0, f"expected private {path.name}")


def save(path, text):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write(text)
        stream.flush()
        os.fsync(stream.fileno())


def address(path):
    private(path)
    result = run("cast", "wallet", "address", "--mnemonic", path).lower()
    require(re.fullmatch(r"0x[0-9a-f]{40}", result), "invalid signer address")
    return result


def creation(name, sender, *args):
    # Use the same Foundry scripts as scripts/deploy.sh. Only the first
    # top-level CREATE from DeployEEZ is wanted here. Its proxy waits for genesis.
    sig = "run(" + ",".join(["address"] * len(args)) + ")"
    result = json.loads(run("forge", "script", f"script/{name}.s.sol:{name}",
                            "--offline", "--sender", sender, "--sig", sig, *args, "--json"))
    require(result["success"], "Foundry simulation failed")
    creates = [entry["trace"] for _, trace in result["traces"] for entry in trace["arena"]
               if entry["trace"]["kind"] == "CREATE" and entry["trace"]["depth"] == 1]
    require(len(creates) == (2 if name == "DeployEEZ" else 1) and creates[0]["success"],
            "unexpected deployment script actions")
    data = creates[0]["data"]
    require(data.endswith(args[0][2:].lower().zfill(64)), "constructor argument mismatch")
    return data


def prepare(sender):
    pin = run("git", "-C", ROOT, "ls-tree", "HEAD", "eez-core-protocol").split()
    require(len(pin) == 4 and pin[:2] == ["160000", "commit"] and
            run("git", "-C", ROOT / "eez-core-protocol", "rev-parse", "HEAD") == pin[2],
            "initialize the pinned Core submodule")
    require(int(rpc("l1", "eth_chainId", []), 16) == CHAIN, "wrong execution network")
    require(address(HOME / "mnemonic") == sender, "wrong deployment account")
    for tool in ("forge", "cast"):
        require("Version: 1.7.1" in run(tool, "--version").splitlines()[0], "use Foundry 1.7.1")
    roles = [HOME / f"attester-{i}-mnemonic" for i in range(1, 4)]
    for path in roles:
        if not path.exists():
            require(not any(HOME.glob("contract-*.json")), "missing attester, restore the backup")
            save(path, json.loads(run("cast", "wallet", "new-mnemonic", "--words", "24", "--json"))["mnemonic"])
    attesters = [address(path) for path in roles]
    require(len(set([sender, address(HOME / "poster-mnemonic"), *attesters])) == 5,
            "deployer, poster and attesters must be distinct")
    return [(REGISTRY, sender, creation("DeployEEZ", sender, sender, sender))] + [
        (f"verifier-{i}", signer, creation("DeployECDSAProofSystem", sender, signer))
        for i, signer in enumerate(attesters, 1)]


def deploy(sender, name, binding, data, broadcast):
    path = HOME / f"contract-{name}.json"
    if path.exists():
        private(path)
        tx = json.loads(path.read_text())
        require(tx["data"] == data and tx["sender"] == sender and tx["target"] == "l1"
                and run("cast", "keccak", tx["raw"]) == tx["hash"], "deployment journal mismatch")
    else:
        nonce = rpc("l1", "eth_getTransactionCount", [sender, "latest"])
        require(nonce == rpc("l1", "eth_getTransactionCount", [sender, "pending"]),
                "deployer has pending transactions")
        msg = {"from": sender, "data": data, "value": "0x0"}
        estimate = int(rpc("l1", "eth_estimateGas", [msg]), 16)
        gas = estimate * 12 // 10
        cap = 50_000_000 if name == REGISTRY else 2_000_000
        require(0 < estimate <= gas <= cap, "deployment gas exceeds budget")
        print(name, "estimated gas", estimate, flush=True)
        if not broadcast:
            return
        require(int(rpc("l1", "eth_getBalance", [sender, "latest"]), 16) >= gas * MAX_PRICE,
                "insufficient test balance")
        require(int(rpc("l1", "eth_getBlockByNumber", ["latest", False])["baseFeePerGas"], 16)
                < MAX_PRICE // 2, "base fee exceeds budget")
        predicted = run("cast", "compute-address", sender, "--nonce", str(int(nonce, 16))).split()[-1].lower()
        runtime = rpc("l1", "eth_call", [dict(msg, gas=hex(gas)), "latest"])
        require(len(runtime) > 2, "empty simulated runtime")
        raw = run("cast", "mktx", "--rpc-url", RPC, "--chain", str(CHAIN),
                  "--mnemonic", HOME / "mnemonic", "--nonce", str(int(nonce, 16)),
                  "--gas-limit", str(gas), "--gas-price", str(MAX_PRICE),
                  "--priority-gas-price", str(MAX_PRICE // 2), "--create", data)
        tx = dict(target="l1", sender=sender, nonce=nonce, recipient=None, created_address=predicted,
                  data=data, value="0x0", raw=raw, hash=run("cast", "keccak", raw),
                  runtime_hash=run("cast", "keccak", runtime))
        save(path, json.dumps(tx))
    mined = (send_recorded if broadcast else receipt)(rpc, tx, require)
    require(mined is not None, "pending saved transaction, verify its receipt before continuing")
    contract = tx["created_address"]
    # Load-balanced RPCs can serve a latest head older than the receipt.
    block = mined["block_number"]
    runtime = rpc("l1", "eth_getCode", [contract, block])
    require(run("cast", "keccak", runtime) == tx["runtime_hash"], "unexpected deployed runtime")
    getter = "RECOVERY_ADDRESS" if name == REGISTRY else "signer"
    require(run("cast", "call", contract, getter + "()(address)", "--block", str(int(block, 16)),
                "--rpc-url", RPC).lower() == binding,
            "incorrect immutable address")
    print(name, contract, mined["hash"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployer", required=True, type=str.lower)
    parser.add_argument("--broadcast", action="store_true")
    args = parser.parse_args()
    private(HOME)
    with (HOME / "contracts.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for spec in prepare(args.deployer):
            deploy(args.deployer, *spec, args.broadcast)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (OSError, KeyError, ValueError, TypeError) as error:
        sys.exit(f"Sepolia preparation stopped: {error}")
