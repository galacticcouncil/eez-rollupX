# Native devnet

A small EEZ network for application development, without Docker. Runs in the
foreground on Linux or macOS with platform-native binaries. Linux is exercised
by the live smoke test; macOS still needs an end-to-end run.

## Start and test

Requirements: Python 3.10+, Node.js 22+, Bash, `jq`, and Foundry **1.7.1** (`forge`
and `cast`) on `PATH`. Source builds also require Rust **1.96.0** and the native
compiler dependencies in [AGENTS.md](../../AGENTS.md#build-and-validate).
Initialize the pinned `eez-core-protocol` submodule before building.

From the repository root:

```sh
bash scripts/devnet.sh build
bash scripts/devnet.sh up
```

`build` uses locked Cargo dependencies and produces Composer, one signer and the
genesis helper under `target/debug`. Subsequent starts reuse those binaries;
rebuild explicitly after Rust changes. Set `EEZ_DEVNET_BIN_DIR` to use another
matching build directory containing `eez-composer`, `eez-proof-signer` and
`eez-genesis-block-hash` (or Cargo's `examples/genesis_block_hash`). Do not mix
incompatible runtime/genesis versions.

Startup compiles the contracts, renders matching genesis files, starts four
processes and deploys/registers the rollup. First compilation can take several
minutes. Startup progress and prefixed process logs stream to the terminal;
full output is also retained in the state directory's `logs/`.
Wait for `"status": "ready"`.
In another terminal:

```sh
bash scripts/devnet.sh status
bash scripts/devnet.sh test
```

Ctrl+C in the startup terminal stops every child process. A failed child also
stops the network. The launcher signals only process groups it created; it does
not use saved PIDs to kill processes. Start the same state again with `up`.

## Endpoints and accounts

| Endpoint | Default URL | Chain ID |
| --- | --- | --- |
| L1 RPC / bundle fixture | `http://127.0.0.1:19403` | 1337 |
| L2 RPC / debug | `http://127.0.0.1:19405` | 1338 |
| L1 Composer front | `http://127.0.0.1:19408` | 1337 |
| L2 Composer front | `http://127.0.0.1:19409` | 1338 |

Use Composer fronts for cross-chain transactions and `eez_*` methods. Ordinary
contracts can use the regular RPCs. Native startup sets `EEZ_XCHAIN_BIND_ADDR` to
`127.0.0.1`; other deployments keep their existing all-IPv4-interface default.
An explicit empty or invalid bind address is rejected. Changing it needs a
Composer restart, without a genesis or database migration.

Both chains fund the public Anvil/Hardhat accounts (mnemonic `test` repeated
11 times, then `junk`, Ethereum derivation `m/44'/60'/0'/0/i`). Accounts 0/1 are
poster/deployer, 3/9 application deployer/user, 5 the signer, and 7/8 Hydration's
oracle updater/PEPL keeper. These keys are public fixtures, never real funds.

## State and reset

State defaults to ignored `artifacts/devnet/`: genesis, contract addresses,
L1/L2 databases, witness data, blob captures and logs. Existing state must retain
its chain IDs and port selection. Reset is explicit and refuses a running instance:

```sh
bash scripts/devnet.sh reset        # preview
bash scripts/devnet.sh reset --yes  # erase only this recognized devnet directory
```

For concurrent instances, use separate directories and non-overlapping ranges:

```sh
bash scripts/devnet.sh up --state-dir artifacts/devnet-b --base-port 19500
bash scripts/devnet.sh test --state-dir artifacts/devnet-b
```

Each instance reserves 14 ports starting at its base. The saved base applies to
later commands. Logs retain the current and previous launch; they are development
logs, not a long-running archive. Interrupted contract deployment resumes by
verifying exact canonical transactions for completed steps and retaining signed
bytes in `deployment-journal.json` before new broadcasts. Older partial setups
are recovered from canonical deployer history. Unknown transactions, changed
deployment inputs or noncanonical receipts stop recovery for inspection; do not
delete the journal to force a retry. Pending cross-chain requests are in memory. Long-outage resume,
crash recovery and durable queues are not qualified by the smoke test.

## What runs and what the test proves

- **Composer:** the real L2 plus its built-in, five-second auto-mining L1. L2
  blocks target one second; ordinary history settles on a 30-second interval.
- **One signer:** independently validates execution and produces an ECDSA
  attestation. The actual L1 registry, manager and verifier enforce threshold one.
- **Bundle fixture:** forwards development bundles and captures pooled blob bytes.
- **Beacon fixture:** serves captured blobs belonging to canonical L1 blocks.

The smoke test deploys L1 `Value`, an L2 proxy and `CounterRelay`, then increments
Hydration's counter through an L2-to-L1 call. It checks the L1 effect, returned L2
values, the canonical L1 commitment covering the receipt block, counter state at
the safe hash, and a successful post with exactly the registered signer's proof.
It spends only fixture funds and can run repeatedly.

This tests real EEZ execution and settlement with simulated infrastructure.
Bundles are non-atomic and local blob files provide no real DA guarantee.
Cross-chain application fee collection is disabled; ordinary transaction gas
still applies. Use a fee-enabled full testnet to test pricing and refunds.
[Localnet/Lark](../swarm/README.md) cover real PoS/PBS integration, multiple-signer
behavior and long-running operations; use them for refunds, ordering and failure
tests. This devnet adds no ZisK proving or production security claim.
