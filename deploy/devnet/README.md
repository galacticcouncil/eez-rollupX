# Native devnet

Use devnet to test an app against a fixed Lark L2 block. One native process
loads contracts, balances and storage on demand. All writes stay in memory.
For cross-chain calls, governance or settlement, use [localnet or Lark](../swarm/README.md).

## Run the L2 fork

1. Install Rust 1.96.0 and the [native build dependencies](../../AGENTS.md#build-and-validate).
   Alternatively, point `EEZ_DEVNET_BIN_DIR` at a directory containing a matching
   `eez-devnet` binary. Rebuild that binary after source changes.
2. Get the [public L2 genesis](#lark-operator-setup) from the operator. Save it as
   `artifacts/devnet-fork/lark-genesis.json`. Replace it after a Lark reset.
3. Run from the repository root. The script builds the current checkout unless
   you selected a binary. Docker is unnecessary.

```sh
bash scripts/devnet.sh fork \
  --fork-url https://rpc.eez.lark.hydration.cloud \
  --l1-url https://rpc-l1.eez.lark.hydration.cloud \
  --chain-config artifacts/devnet-fork/lark-genesis.json
```

Connect to **`http://127.0.0.1:19400`** or choose a different port with `--port`.
The fork and Lark share chain ID `696969`. Check the RPC URL before signing.
No wallets are unlocked. Ctrl+C discards all local changes.

## Local operations

In a second terminal, check the selected block and the local head.

```sh
rpc=http://127.0.0.1:19400
cast rpc --rpc-url "$rpc" devnet_info
cast block-number --rpc-url "$rpc"
```

**Idle time produces no blocks.** Each accepted transaction mines one block.
To try a local balance change, set `ADDRESS` to a test address. This example
sets its balance to 1 ETH, mines an empty block and restores the snapshot.

```sh
snapshot=$(cast rpc --rpc-url "$rpc" evm_snapshot | tr -d '"')
cast rpc --rpc-url "$rpc" devnet_setBalance "${ADDRESS:?Set a test address}" 0xde0b6b3a7640000
cast balance --rpc-url "$rpc" "$ADDRESS"
cast rpc --rpc-url "$rpc" evm_mine
cast rpc --rpc-url "$rpc" evm_revert "$snapshot"
```

| Goal | Action |
| --- | --- |
| Discard changes and keep the original fork block | `cast rpc --rpc-url "$rpc" devnet_reset` |
| Pick up the latest safe Lark state | Stop and restart devnet |
| Reproduce a specific state | Start with `--fork-block` and a hex block number, hash, `safe`, `finalized` or `latest` |

## Limits

- The default block is `safe` at startup. Keep the L2 source reachable for
  uncached historical reads. The fork trusts those responses. Local block
  identifiers are for development and local state roots are zero placeholders.
- L1 supplies the recorded header at startup. L1 history and PREVRANDAO then
  stay fixed. There are no automatic oracle or keeper updates. Bridge calls fail.
- Legacy, EIP-2930 and EIP-1559 transactions are supported. Calls exclude state
  overrides, access lists and authorization lists. Unsupported RPCs fail locally.
- Limits are 1,024 local blocks, 16 live snapshots and historical queries for
  the last 32 local blocks plus the fork block.
- Linux has been tested. macOS still needs an end-to-end run.

## Lark operator setup

Export the public genesis to a new file from the [Lark operator checkout](../swarm/README.md#lark-operation).
The export job mounts deployment data read-only. Share only the JSON file with developers.

```sh
python3 scripts/lark-swarmpit.py export-fork-config \
  --url "$LARK_SWARMPIT_URL" \
  --output artifacts/devnet-fork/lark-genesis.json
```
