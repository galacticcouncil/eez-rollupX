# hydrationX

hydrationX is Hydration’s fork of [EEZ RollupX](https://github.com/eez-association/eez-rollupX).
It supports bidirectional L1/L2 calls and derives from
[eez-rollup0](https://github.com/eez-association/eez-rollup0).
Core contracts are pinned in `eez-core-protocol`;
[Hydration customizations](docs/hydration.md) are tracked separately.

**[L2 architecture](docs/hydration/l2-architecture.md)** — how the L2 works,
connects to L1, handles transactions, publishes blobs and verifies attestations,
including the contracts and infrastructure involved.

## Run devnet (native)

For application development, fork Lark's current L2 state in one native process.
Contracts, balances and storage are inherited; transactions stay local. It uses
EEZ/Hydration execution without Docker, a local L1 or settlement services.
Obtain the public deployed L2 genesis from the operator, then:

```sh
bash scripts/devnet.sh fork \
  --fork-url https://rpc.eez.lark.hydration.cloud \
  --l1-url https://rpc-l1.eez.lark.hydration.cloud \
  --chain-config artifacts/devnet-fork/lark-genesis.json
```

RPC: `http://127.0.0.1:19400`. Ctrl+C discards local changes. The source needs
historical state reads; bridge calls require localnet or Lark. See the
[native devnet guide](deploy/devnet/README.md) for setup, source requirements,
local funding, snapshots and reset. Use localnet or Lark for cross-chain and
settlement testing.

## Run localnet (Docker Swarm)

From the repository root, for an installed localnet:

```sh
sudo bash scripts/localnet.sh up
sudo bash scripts/localnet.sh status-all
sudo bash scripts/localnet.sh check-all
sudo bash scripts/localnet.sh check-explorers
sudo bash scripts/localnet.sh check-governance
sudo bash scripts/localnet.sh down
```

Localnet runs the full stack on L1 **414141** and L2 **424242**:

- L1 execution client, beacon node and validator.
- PBS relay API/housekeeper with stack-owned PostgreSQL and Redis.
- Builder execution client, builder beacon and MEV-Boost.
- Beacon peer manager.
- L2 Composer, three independent proof signers (2-of-3 settlement), and its L1 beacon.
- L1/L2 Blockscout backends, frontends and gateways, source verifier and explorer PostgreSQL.

There are **24 runtime services**, plus one-shot setup and validation jobs. Setup
deploys the rollup contracts, Hydration genesis profile and
[L1 governance with a 2-of-3 committee](deploy/swarm/README.md#l1-governance). `up`/`down` retain
images, keys and data. For job-based checks, require `Complete` with exit 0.
Unsettled request queues are in memory and may need resubmission after restart.

To erase and recreate the complete network:

```sh
bash scripts/prepare-swarm-governance.sh
sudo bash scripts/localnet.sh reset        # preview
sudo bash scripts/localnet.sh reset --yes  # destroy localnet state and provision
```

See the [Swarm guide](deploy/swarm/README.md) for first-time image selections,
explorer access, five-year funding reserves, logs and recovery.

## Lark and integration testing

| Use | Guide |
| --- | --- |
| Lark staging | [Swarm bootstrap and operations](deploy/swarm/README.md#lark-bootstrap) |
| Cross-chain tests on localnet | [Smoke and extended runs](deploy/swarm/README.md#cross-chain-validation) |
| Disposable protocol network and release CI | [Kurtosis guide](testing/kurtosis/README.md) |
| Chiado and Ethereum procedures | [Operator runbooks](docs/runbooks/README.md) |
| Deployment source layout | [Deployment index](deploy/README.md) |

## How it works

- The sequencer produces ordinary L2 blocks locally and Sync blocks carrying
  cross-chain work.
- Composer simulates cross-chain calls and submits their settlement through an
  L1 builder. Speculative L2 execution can be replaced during reconciliation.
- The proof signer independently re-executes batches and signs their recomputed
  public inputs. The current backend is ECDSA attestation, not a ZisK validity proof.
- A follower can reconstruct the L2 from canonical L1 commitments and blob data.

This profile requires fresh matching contracts, genesis and datadirs. See the
[history/offline-proving contract](docs/proposals/l1-origin-and-offline-proving.md);
there is no migration of an existing network into this profile.

## Interfaces

All `eez_*` methods and wallet discovery use Composer fronts. Standard
`debug_*` calls use the regular node RPC. Swarm RPCs stay on private overlays;
[local endpoints](deploy/swarm/README.md#services-and-interfaces) and
[Chiado endpoints](docs/runbooks/chiado-deployment.md) describe their respective access.

Front witnesses require Composer's HTTP `debug` namespace; restrict both fronts
when enabling it. See the [client upgrade/rollback contract](docs/proposals/composer-wallet-discovery.md#compatibility-and-recovery).

| Contract | Reference |
| --- | --- |
| Cross-chain admission, scheduling, fees and recovery | [Settlement policy](docs/configurable-settlement-policy.md) |
| Composer/prover validation and settlement ownership | [Prover RPC specification](crates/eez-control-rpc/SPEC.md) |
| Gas estimation | [Estimation contract](docs/proposals/composer-gas-estimation.md) |
| Wallet/Composer discovery and client upgrades | [Discovery contract](docs/proposals/composer-wallet-discovery.md) |

### L1/L2 settlement correlation RPC

Composer fronts expose `eez_getSettlementByL2Block` and
`eez_getSettledL2RangesByL1Block` to map canonical L2 blocks to their L1 posting
transaction and settled range. Selectors accept block numbers or hashes;
unknown L2 blocks return `null`, and L1 blocks without batches return `[]`.
Same-height replacements remain discoverable by hash and are marked noncanonical.

Set `EEZ_L2_DATADIR` to persist the correlation index. First startup backfills L1
history; without a datadir, observations last only for that process. See the
[settlement lookup example](docs/runbooks/chiado-deployment.md#settlement-diagnostic).

## Exercise it

Use the [local Swarm validation guide](deploy/swarm/README.md#cross-chain-validation) for
cross-chain/blob checks, or the [Kurtosis workloads](testing/kurtosis/README.md)
for disposable networks. [scripts/xchain-test.sh](scripts/xchain-test.sh) is the
existing mixed cross-chain driver.

For staged Chiado workloads, use
[scripts/run-chiado-staged-performance.sh](scripts/run-chiado-staged-performance.sh)
and the [performance procedure](docs/runbooks/chiado-deployment.md#optional-workloads).
Its default `--no-verify` workload measures throughput/receipts; use `--verify`
for semantic assertions.

## Development

Use Rust **1.96.0**, Foundry **1.7.1** and locked Cargo dependencies. Source builds
need LLVM 23, Polly, Clang 23 and `m4`; follow
[build and validation instructions](AGENTS.md#build-and-validate).
See [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md) and [LICENSE](LICENSE).
