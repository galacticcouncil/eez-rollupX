# Integration contracts

The pinned [Core protocol](../eez-core-protocol/) supplies the rollup manager
and registry. This directory contains the contracts that integrate them with
the node, plus deployment scripts and test workloads.

| Area | Start here |
| --- | --- |
| L1 settlement | [ECDSA attestation verification](src/ECDSAProofSystem.sol) and [rollup registration](script/RegisterRollup.s.sol) |
| L1 governance | [Governance contracts](src/governance/) and [authorization and upgrade limits](../docs/hydration/governance.md) |
| L2 predeploys | [Fee vault](src/L2/FeeVault.sol) and [L1 block history](src/L2/L1BlockhashContract.sol) |
| ZisK integration | [Verifier interface and proof system](src/zisk/). The mock verifier is for testing only. |
| Cross-chain tests | [Counter](src/Counter.sol), [setter wrapper](src/SetterWrapper.sol) and [Foundry tests](test/) |

Read the network's delayed L1 history directly through `getL1BlockHash(number)`
at `0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee0077`. A zero result means the block is
outside the retained history range. See the [history API and polling rules](L1_HISTORY_SPEC.md#application-polling)
for sequential consumption, strict error handling and compatibility.

## Build and test

From the repository root with Foundry 1.7.1 and the pinned submodule initialized, run

```sh
forge build --root contracts
forge test --root contracts
```

Keep the [compiler settings and remappings](foundry.toml) aligned with Core.
Source paths can affect bytecode metadata, deployment addresses and genesis.
Use the [deployment guides](../deploy/README.md) for network-specific setup.
