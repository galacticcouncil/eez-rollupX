# Deployment

Run commands from the repository root. [Connect to Lark](../README.md#connect-to-lark)
if you only need a running network.

| Environment | Start here | Manage it |
| --- | --- | --- |
| devnet | [Fork Lark L2](devnet/README.md#run-the-l2-fork) | [Fund, snapshot or reset](devnet/README.md#local-operations) |
| localnet | [Provision both chains](swarm/README.md#reset-the-whole-localnet) | [Start, check or stop](swarm/README.md#run-check-and-stop) |
| Lark | [Bootstrap with Swarmpit](swarm/README.md#lark-bootstrap) | [Check and maintain Lark](swarm/README.md#lark-operation) |

## Deployment tools

- [Network planning](networks/README.md) checks a runtime manifest before deployment.
- [Swarm templates and checks](swarm/README.md#source-layout-and-compatibility) support localnet and Lark.
- The [deployment image](Dockerfile.deploy) builds genesis and deploys contracts.
- [Network tests](../testing/network/README.md) cover cross-chain calls and settlement on localnet and [Kurtosis](../testing/kurtosis/README.md).
- [Operator runbooks](../docs/runbooks/README.md) cover Chiado and Ethereum deployments.
