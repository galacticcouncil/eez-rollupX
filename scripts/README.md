# Scripts

Run commands from the repository root. Start with the guide for the selected
network before running commands that deploy contracts or spend funds.

| Task | Entry point | Guide |
| --- | --- | --- |
| Fork Lark L2 into memory | [devnet.sh](devnet.sh) | [Native devnet](../deploy/devnet/README.md) |
| Operate the full local stack | [localnet.sh](localnet.sh) | [Swarm](../deploy/swarm/README.md) |
| Operate Lark | [lark-swarmpit.py](lark-swarmpit.py) | [Lark operations](../deploy/swarm/README.md#lark-operation) |
| Prepare or deploy L1 governance | [governance/](governance/) | [Governance](../docs/hydration/governance.md) |
| Start, stop or exercise Chiado | [chiado/](chiado/) | [Chiado deployment](../docs/runbooks/chiado-deployment.md) |
| Diagnose builder exclusions | [why-excluded.py](diagnostics/why-excluded.py) | [Ethereum node](../docs/runbooks/ethereum-node.md) |

The Chiado drivers use a deployed rollup. In particular,
[devnet-test.sh](chiado/devnet-test.sh) needs both chains. Use
[localnet validation](../deploy/swarm/README.md#cross-chain-validation) for
Swarm. The [staged Chiado runner](chiado/run-chiado-staged-performance.sh)
measures throughput by default. Pass `--verify` for semantic checks.

Shared deployment and genesis scripts stay at the top level because the
deployment image and CI use the same paths. [CI tools](ci/) handle artifact
production and test orchestration. [Network checks](../testing/network/README.md)
run against Swarm or Kurtosis.
