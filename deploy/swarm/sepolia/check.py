"""One-shot probe on the private Sepolia overlay. Exit codes also work without logs."""
import json
import sys
import time
import urllib.request


def get(path):
    with urllib.request.urlopen("http://beacon:5052/eth/v1/" + path, timeout=10) as r:
        return json.load(r)["data"]


def rpc(method, params=None):
    data = json.dumps(dict(jsonrpc="2.0", method=method, params=params or [], id=1)).encode()
    req = urllib.request.Request("http://execution:8545", data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)["result"]


def check():
    if int(rpc("eth_chainId"), 16) != 11155111:
        return 11
    if int(get("config/spec")["DEPOSIT_CHAIN_ID"]) != 11155111:
        return 12
    peers = int(rpc("net_peerCount"), 16)
    consensus = int(get("node/peer_count")["connected"])
    beacon = get("node/syncing")
    progress = rpc("eth_syncing")
    print("peers", peers, consensus, "beacon", beacon, "execution", progress, flush=True)
    if not peers:
        return 13
    if not consensus:
        return 14
    if beacon.get("el_offline"):
        return 15
    if int(beacon["head_slot"]) == 0:
        return 16
    if progress is not False or beacon["is_syncing"] or beacon["is_optimistic"]:
        return 20
    head = rpc("eth_getBlockByNumber", ["latest", False])
    final = rpc("eth_getBlockByNumber", ["finalized", False])
    if not head or not final or time.time() - int(head["timestamp"], 16) > 120:
        return 21
    if int(final["number"], 16) < 12300000 or int(beacon["sync_distance"]) > 3:
        return 22
    print("Sepolia finalized", final["number"], final["hash"])
    return 0


if __name__ == "__main__":
    sys.exit(check())
