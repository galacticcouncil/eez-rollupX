# Runbooks

Repeatable review and operational procedures for humans and agents. Start here
before reconstructing a process from scripts, old logs, or an earlier conversation.

| Task | Procedure | Verification status |
| --- | --- | --- |
| Run localnet or Lark with Blockscout | [Swarm testnets](../../deploy/swarm/README.md) | See the network health and settlement checks in the guide |
| Inspect/rehearse Hydration governance and optional manager ownership handoff | [Governance PoC](../hydration/governance.md) | Ported local tests/rehearsals; no production activation or live deployment |
| Review and implement backports from rollup0 or another source | [Backport review and implementation](backport-review.md) | Procedure only; each review records its own baseline and evidence |
| Retire homelab CI, transfer ownership, and publish source/packages | [Public release](public-release.md) | Preparation PR; hosted execution and administrative cutover require verification |
| New Chiado rollup: minimal command sequence | [Chiado quick start](chiado-quickstart.md) | Published-image procedure; fresh-host rehearsal pending |
| Add or replace a Composer on a Chiado L2 created with the offline profile | [Existing-rollup Composer](chiado-existing-rollup.md) | Source reviewed; live replay/restore rehearsal pending |
| Deploy, start, check, and stop a Chiado rollup | [Chiado deployment](chiado-deployment.md) | Source reviewed; static checks; full deployment rehearsal pending |
| Validate a delayed-cutoff canary with sustained mixed traffic | [Mixed-load validation](chiado-mixed-validation.md) | Complete live workload/replay with funding intervention; later safeguards checked offline |
| Measure compact fee quotes and nested/Safe settlement | [Chiado fee load](chiado-fee-load.md) | Live candidate ramp and burst completed; expanded independent verification passed after a retained availability-wait correction |
| Start and check a Composer on Ethereum mainnet, Hoodi or Sepolia | [Ethereum node](ethereum-node.md) | Static Compose checks, unit tests and builder acceptance probes; not yet run against a synced Ethereum node |
| Trace Composer gas for selected source hashes or an address | [Composer gas traces](composer-gas-tracing.md) | Hash-mode Chiado evidence; address-mode local coverage |

For recovery of older standalone installations, use the archived
[Nethermind follower](https://github.com/galacticcouncil/hydrationX/blob/cf225f06b17f2de770e4fa3bae447b30c5abb04a/docs/runbooks/nethermind-follower.md),
[SNAP](https://github.com/galacticcouncil/hydrationX/blob/cf225f06b17f2de770e4fa3bae447b30c5abb04a/docs/runbooks/nethermind-snap.md) and
[Chiado explorers](https://github.com/galacticcouncil/hydrationX/blob/cf225f06b17f2de770e4fa3bae447b30c5abb04a/docs/runbooks/explorers.md)
procedures with their matching source revision and existing state.

Use `docs/proposals/` for intended changes, `docs/audits/` for dated evidence,
and `docs/runbooks/` for the current procedure. Keep host-specific deployment
inventories and secrets in the operator's private records; link sanitized
execution evidence from an [audit](../audits/TEMPLATE.md).

When adding or updating a runbook, include:

- Scope, supported topology, source baseline, and verification status.
- Prerequisites, required inputs, resource ownership, and files to preserve.
- Ordered commands with working directory, expected results, and stop conditions.
- Separate first-time operations from repeatable start/stop and recovery.
- Health checks, common failures, rollback limits, and a handoff record.

Link the scripts and configuration that implement the procedure. Keep one
authoritative walkthrough and link it from the README and `AGENTS.md`. When
an operation reveals a missing step, update the procedure after verifying it;
record one-off observations and unverified hypotheses in the audit. Reading a
runbook does not itself authorize deployment, funding, or destructive recovery.

For several independent attesters, follow [Composer attestation quorum](attestation-quorum.md).
