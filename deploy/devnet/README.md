# Native devnet

## L2 fork: application development

One native `eez-devnet` process starts from an exact L2 block, inheriting its
contracts, balances and storage. It uses EEZ's EVM and block executor, including
Hydration's counter, fee collector and transaction ordering. Remote state is
loaded on demand; transactions and balance changes stay in local memory.
There is no Docker, local L1, Composer, signer, database or settlement process.

Requirements: Rust **1.96.0** and the native compiler dependencies in
[AGENTS.md](../../AGENTS.md#build-and-validate), or a matching native
`eez-devnet` binary. Linux is tested; macOS still needs an end-to-end run.

Obtain the source network's **public deployed L2 genesis** from its operator,
then run from the repository root:

```sh
bash scripts/devnet.sh fork \
  --fork-url https://rpc.eez.lark.hydration.cloud \
  --l1-url https://rpc-l1.eez.lark.hydration.cloud \
  --chain-config artifacts/devnet-fork/lark-genesis.json
```

Without `EEZ_DEVNET_BIN_DIR`, this builds the current checkout through locked
Cargo dependencies. With that variable set, it runs `$EEZ_DEVNET_BIN_DIR/eez-devnet`;
rebuild that binary explicitly after Rust changes. No images are built.
RPC listens at `http://127.0.0.1:19400`; change it with `--port`. Ctrl+C stops it
and discards local changes. No accounts are unlocked automatically.

The default anchor is `safe`. `--fork-block` accepts a hex block number, block
hash or `safe`/`finalized`/`latest`; it resolves once at startup. The source chain
ID is retained so existing contracts and signatures keep their expected domain.
Changing networks means supplying their supported RPCs and exact genesis.
The genesis hash and chain IDs must match; there is no profile guess from the ID.

The source must retain historical balances, nonces, code and storage and support
block-hash selectors. Reads stay pinned to the chosen block; unavailable state
fails explicitly. The devnet trusts these RPC responses and does not request
Merkle proofs. Keep the source reachable for uncached state. No Lark configuration
change or restart is required.

Local blocks use development block identifiers, not consensus commitments.
Their RPC `stateRoot` is a zero placeholder: the devnet does not download the full state or
compute authenticated local state roots. This mode is for application testing,
not block replay, proof generation or settlement validation.

L1 RPC is read only during startup: it supplies the exact header already recorded
in the fork's authenticated L2 history. History and PREVRANDAO then stay frozen.
There are no new imports or oracle/keeper updates. Direct and nested EEZ bridge
calls are rejected, including caught probes. Use
[localnet/Lark](../swarm/README.md) for cross-chain and settlement tests.

### Local operations

Use a normal Ethereum wallet or `cast` to sign/send transactions to the local RPC.
Ordinary legacy, EIP-2930 and EIP-1559 transactions mine immediately, one per block,
on the source's genesis-derived timestamp schedule. Idle time produces no blocks.
Receipts, transaction/block queries, local logs, state reads, `eth_call` and gas
estimation are supported. Calls do not accept state overrides, access lists or
authorization lists. Unsupported RPCs fail explicitly; requests are never
forwarded to the source for execution or submission.

```sh
cast rpc --rpc-url http://127.0.0.1:19400 devnet_info
cast rpc --rpc-url http://127.0.0.1:19400 evm_snapshot
cast rpc --rpc-url http://127.0.0.1:19400 evm_revert 0x1
cast rpc --rpc-url http://127.0.0.1:19400 devnet_setBalance 0xYOUR_ADDRESS 0x3635c9adc5dea00000
cast rpc --rpc-url http://127.0.0.1:19400 devnet_reset
```

`devnet_setBalance` is an explicit local testing override, not a replayable
consensus transition. `devnet_reset` returns to the **same pinned anchor**;
restart to select a newer source block. At most 1,024 local blocks and 16 live
snapshots are retained, with historical state queries for the last 32 local
blocks and the anchor. There is no queue recovery, persistence or L1 finality.

### Lark operator setup

Export only the public genesis; developers do not need signing keys or a
Swarmpit token to run their forks. The export job mounts deployment data read only
and mounts no secrets:

```sh
python3 scripts/lark-swarmpit.py export-fork-config \
  --url https://swarmpit.lark.hydration.cloud \
  --output artifacts/devnet-fork/lark-genesis.json
```

## Fresh network: protocol fixtures

The existing fixture mode creates a fresh network with public test accounts.
It does not inherit Lark state. Requirements: Python 3.10+, Node.js 22+, Bash,
`jq`, Foundry **1.7.1**, initialized Core submodule and matching native EEZ binaries.

```sh
bash scripts/devnet.sh build
bash scripts/devnet.sh up
# In another terminal:
bash scripts/devnet.sh status
bash scripts/devnet.sh test
```

`build` compiles Composer, one signer and the genesis helper. `up` reuses them,
compiles contracts, starts four processes and deploys/registers the rollup:
Composer with its auto-mining L1, one signer, a bundle fixture and a beacon fixture.
Logs stream to the terminal and `artifacts/devnet/logs/`. Ctrl+C stops owned
processes; `up` resumes recognized state. Interrupted deployment reconciles exact
canonical transactions using its retained journal.

| Endpoint | Default URL | Chain ID |
| --- | --- | --- |
| L1 RPC / bundle fixture | `http://127.0.0.1:19403` | 1337 |
| L2 RPC / debug | `http://127.0.0.1:19405` | 1338 |
| L1 Composer front | `http://127.0.0.1:19408` | 1337 |
| L2 Composer front | `http://127.0.0.1:19409` | 1338 |

Use fronts for cross-chain transactions and `eez_*` RPCs. The public Hardhat
mnemonic is `test` repeated 11 times, then `junk`, derivation `m/44'/60'/0'/0/i`.
Both chains fund these accounts; never use their keys for real funds.

```sh
bash scripts/devnet.sh reset        # preview; refuses a running instance
bash scripts/devnet.sh reset --yes  # erase only this recognized fixture directory
bash scripts/devnet.sh up --state-dir artifacts/devnet-b --base-port 19500
```

Concurrent fixture instances need separate directories and disjoint 14-port ranges.
The smoke test checks L2-to-L1 execution, the returned L2 counter value, canonical
settlement and a threshold-one attestation. Bundles are non-atomic, blob files
provide simulated DA, and cross-chain application fees are disabled. Use the full
Swarm networks for PBS, refunds, quorum and long-running recovery tests.
