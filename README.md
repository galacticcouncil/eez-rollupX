# hydrationX

hydrationX is Hydration’s fork of [EEZ RollupX](https://github.com/eez-association/eez-rollupX).
It runs an Ethereum L2 where contracts on L1 and L2 can call each other.
[Follow a transaction from execution to settlement](docs/hydration/l2-architecture.md).

## Choose an environment

| Environment | Use it for | What runs |
| --- | --- | --- |
| [devnet](#run-devnet-native) | Test an app against a local copy of Lark state | One native L2 process, no settlement |
| [localnet](#run-localnet-docker-swarm) | Test contracts, cross-chain calls, governance and settlement from genesis | Full L1 and L2 on your Docker Swarm |
| [Lark](#connect-to-lark) | Test with teammates on persistent shared chains | Hosted L1 and L2 with Blockscout |

## Connect to Lark

Use **L2** for apps. Add L1 for cross-chain tests or to inspect settlement.
Both networks use test ETH.

| Network | Chain ID | HTTPS RPC | Explorer |
| --- | ---: | --- | --- |
| hydrationX L2 | `696969` | `https://rpc.eez.lark.hydration.cloud` | [L2 Blockscout](https://explorer.eez.lark.hydration.cloud) |
| Lark L1 | `686868` | `https://rpc-l1.eez.lark.hydration.cloud` | [L1 Blockscout](https://explorer-l1.eez.lark.hydration.cloud) |

Team members can find their [test wallet in Garden](https://github.com/galacticcouncil/garden/tree/main/eez/tesnet/accounts)
(private). The same address has separate balances on L1 and L2.

Use Foundry’s `cast` to check the connection.

```sh
rpc=https://rpc.eez.lark.hydration.cloud
cast chain-id --rpc-url "$rpc"       # 696969
cast block-number --rpc-url "$rpc"
```

[Check L1 settlement](#l1l2-settlement-correlation-rpc) · [Operate Lark](deploy/swarm/README.md#lark-operation)

## Run devnet (native)

Get Lark’s current public L2 genesis from the operator. Save it as
`artifacts/devnet-fork/lark-genesis.json` and run from the repository root.

```sh
bash scripts/devnet.sh fork \
  --fork-url https://rpc.eez.lark.hydration.cloud \
  --l1-url https://rpc-l1.eez.lark.hydration.cloud \
  --chain-config artifacts/devnet-fork/lark-genesis.json
```

Point your app at **`http://127.0.0.1:19400`**. The fork keeps Lark's chain ID.
It mines one block per transaction and stays idle otherwise. Ctrl+C discards
local changes. See the [devnet guide](deploy/devnet/README.md) for prerequisites,
funding and snapshots.

## Run localnet (Docker Swarm)

[First-time setup](deploy/swarm/README.md#reset-the-whole-localnet) requires
five local images. For an existing installation, run from the repository root.

```sh
sudo bash scripts/localnet.sh up
sudo bash scripts/localnet.sh status-all
sudo bash scripts/localnet.sh check-all
sudo bash scripts/localnet.sh check-explorers
sudo bash scripts/localnet.sh check-governance
```

Stop with `sudo bash scripts/localnet.sh down`. This preserves chain data and
keys. A [reset](deploy/swarm/README.md#reset-the-whole-localnet) erases them.

The full stack has 24 runtime services across L1 **414141** and L2 **424242**.

- L1 execution client, beacon node, validator and beacon peer manager
- Relay API and housekeeper with their own PostgreSQL and Redis
- Builder execution client, builder beacon and MEV-Boost
- L2 Composer, its L1 beacon and three proof signers (2-of-3 settlement)
- Two Blockscout backends, frontends and gateways, a verifier and explorer PostgreSQL

[Explorer access](deploy/swarm/README.md#explorers) · [Cross-chain tests](deploy/swarm/README.md#cross-chain-validation) · [L1 governance](deploy/swarm/README.md#l1-governance)

## How it works

The sequencer produces ordinary L2 blocks locally. Composer simulates cross-chain
calls, includes them in Sync blocks and submits batches through an L1 builder.
Each signer independently re-executes the batch. Localnet and Lark require
two ECDSA attestations from three signers. ZisK proving is not active.

A follower can reconstruct L2 from L1 commitments and blob data. Until settlement,
reconciliation can replace speculative blocks. See the [settlement policy](docs/configurable-settlement-policy.md)
and [history and offline proving specification](docs/proposals/l1-origin-and-offline-proving.md).

## L1/L2 settlement correlation RPC

Copy the **L2 block hash** from the transaction receipt or explorer. With
`L2_BLOCK_HASH` set to that value, query the L2 RPC.

```sh
cast rpc --rpc-url https://rpc.eez.lark.hydration.cloud \
  eez_getSettlementByL2Block "$L2_BLOCK_HASH"
```

Check `canonicalL2` before opening `l1TransactionHash` in the
[L1 explorer](https://explorer-l1.eez.lark.hydration.cloud). A replaced block can
still appear by hash with `canonicalL2: false`. Finality is separate and
`l2Finalized` may still be false after posting. A missing record returns `null`.

For the reverse lookup, `eez_getSettledL2RangesByL1Block` returns the L2 ranges
posted in an L1 block, or `[]` for no batches. Both methods accept a block
number or hash. [Settlement lookup details](docs/runbooks/chiado-deployment.md#settlement-diagnostic).

## Development

Use Composer fronts for [wallet discovery](docs/proposals/composer-wallet-discovery.md)
and `eez_*` calls. Set `EEZ_L2_DATADIR` to persist the settlement index across
restarts. Lark keeps [tracing and witness generation](deploy/swarm/README.md#lark-public-endpoints) private.

Use Rust **1.96.0**, Foundry **1.7.1** and locked Cargo dependencies.
See [build prerequisites](AGENTS.md#build-and-validate), the
[deployment guide](deploy/README.md) and [test scripts](scripts/README.md).

[Documentation](docs/README.md) · [Hydration features](docs/hydration.md) ·
[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [License](LICENSE)
