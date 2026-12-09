# Deployment

| Guide | Purpose |
| --- | --- |
| [Native devnet](devnet/README.md) | Lightweight native L2 fork for application development |
| [Swarm testnets](swarm/README.md) | Full-stack localnet and Lark setup, operation, funding and recovery |
| [Network planning](networks/README.md) | Validate public network intent against a runtime manifest |
| [Explorer assets](explorers/README.md) | Standalone Chiado explorer builds and verification |

Use `scripts/localnet.sh` for localnet and `scripts/lark-swarmpit.py` for Lark.
Lark deploys through Swarmpit; image building/testing is separate from deployment.
Shared service definitions and checks live under `swarm/common/`.
