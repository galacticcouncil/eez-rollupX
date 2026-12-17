# Hydration governance port

| Field | Value |
| --- | --- |
| Design status | User-authorized port of the governance PoC; dynamic production runtime activation remains a draft, not an accepted profile change |
| Date | 2026-11-24 |
| Source baseline | Galactic Council eez-rollup0 `runtime_upgrades` at `2858f7e7d864bed222c6c779dff129206297e9f0`, including local guarded-adapter/snapshot changes; governance source commits `5190f47`, `fa74cd9`, `2858f7e` |
| Target baseline | [galacticcouncil/hydrationX](https://github.com/galacticcouncil/hydrationX), local `../eez`, branch `gov`, `9666c539919cdcebb7d939e30ede133312ba3434` |
| Protocol baseline | `84a5b5207880f192a6a5896cbfe0bac5249db47f`; unchanged |

## Scope and compatibility

Port timelocked Root authorization, authority rotation, release/height metadata,
the finalized administrative reader, and the engine-neutral rehearsal model.
Adapt manager integration to pinned Core `Rollup` proxies, its four-argument
initializer and `EEZContract()` getter; registration is performed as manager owner.
Keep the core ABI, protocol pin, registered-key derivation, validation identity,
native formats, genesis and production execution paths unchanged.

The current engine is evm2/Reth 2.11, not the source's revm/Reth 2.2. Ordinary
production must not wait for L1 and the signer must remain offline. The old
`GuardedEvm`/`ChainEvmConfig` wrapper is therefore intentionally not installed or
copied as a replacement engine. Its snapshot publication, pause/recovery and
selection checks are preserved in isolated `hydration-governance`; the optional
permit API is not an evm2 hook. No shipping binary depends on this crate.

The original governance port used RPC validation version 9. The
[trusted V1 rollout](#trusted-v1-rollout) uses version 10 on both sides of
the activation height. Rehearsal release IDs 0 and 1 are independent of
`config.hydration.rulesVersion = 1`, native operations V0/V1, history format
version 1 and signing domain 7.
The full chain document, including extra genesis configuration, must be bound by
reviewed release manifests; genesis header identity alone is insufficient.

## Source inventory

| Source component | Disposition in this port |
| --- | --- |
| Authority registry and timelock | Extended with distinct governance and TC origins, public calldata and a shared rotation epoch |
| RuntimeUpgrades | Carried as an opt-in authorization metadata registry; not proof enforcement |
| Deploy scripts and local rehearsals | Adapted to actual registry/manager proxies and current ownership checks |
| Finalized reader and local snapshot consistency changes | Carried into an isolated role-free governance library, not the offline signer |
| Runtime selection / retained pause state | Adapted to engine-neutral block coordinates and explicit recheckable permits |
| Old guarded revm EVM/config and node executor builder | Intentionally different: do not restore superseded engine/profile or block production on live L1 reads |
| Runtime marker at 0x0801 | Retired in favor of the optional runtimeVersion() method on the existing counter at 0x0800 |
| Deployment helper and identity inspector | Opt-in only; default deploy/startup is unchanged |
| Native/OpenGov authentication and height-aware proof selection | Still absent, as in the source checkpoint |

## Permission boundaries

The opt-in [L1 handoff](governance.md#optional-handoff-on-a-fresh-test-network)
transfers the manager and its ProxyAdmin separately to the immutable executor.
The EEZ registry and L2 ProxyAdmins, recovery roles and attester stay separate.
The TC can accelerate a governance operation, veto it, or propose a 30-day
recovery operation. Either role can cancel pending calls directly. A role
rotation invalidates both queues. The V2 operation format uses a separate
nonce space per role and starts the clock at queue inclusion. V1 calls cannot
be imported. This change affects the L1 administrative contracts only.

The registered vkey binds the current network profile, not a padded ECDSA address.
Rehearsal hashes are fixtures and cannot replace a deployed profile/key. Existing
incompatible upgrades still require the [coordinated key/runtime procedure](../runbooks/chiado-deployment.md#rollup-manager-and-coordinated-upgrades).

## Acceptance and validation

- Run authority, replay/epoch, schedule/cancellation and ownership tests against
  the exact pinned proxy contracts, plus a timelocked ProxyAdmin-call test.
- Test finalized-only reads, deployment/chain mismatches, cancellation, stale
  snapshots, changed safe history and unsupported rehearsal versions.
- Check that no production node, engine, signer, schema, genesis or pin changes.
- Use the target Rust/Foundry versions and existing dependency pins; report any
  tooling/version limitations separately from test results.
- No deployment, funding, service change, issue/PR creation or push is authorized
  by this port. Live/proof validation remains separate from local tests.

## Trusted V1 rollout

**Phase 1 design, 2026-12-16.** Baseline `gov` at `0bb2275f`, Core
`84a5b520`. Operators coordinate a scheduled release. The existing ECDSA
quorum remains responsible for checking execution. L1 does not enforce the
height or measure running software. Binding a ZisK guest and its verification
key to the applicable L2 heights is future work.

The operator supplies one reviewed L2 chain document with an optional
`config.hydration.runtimeV1Block`. Omission leaves V0 active. A positive
integer selects V1 from that L2 block onward. V1 adds a read-only
`runtimeVersion()` call to the existing counter. All other counter calls and
prefix rules remain unchanged. The shared EVM uses the block being executed,
including historical calls and replay. No per-role overrides, L1 polling or
new proof bytes are needed. L1 outages cannot change the local selection.

The operator must check the final L1 decision, remove cancelled schedules
before activation and keep identical documents and compatible binaries on
every role. A missed cancellation can produce a divergent chain. A dishonest
quorum can still attest to obsolete rules. Treat a disagreement as an
operational incident and reconcile against canonical settlement before
resuming. Do not silently downgrade after V1 inclusion.

The [process test](../../crates/eez-node-e2e/tests/hydration.rs) settles a
marker transaction on each side of the activation height, restarts the
Composer with its existing databases and settles another V1 transaction.
A fresh follower must agree through that transaction and replay the boundary.

The [localnet rehearsal](governance.md#localnet-runtime-rehearsal) installs the
same optional marker on a running fixture after the cancellation deadline
finalizes. The chain document digest changes
even though the genesis header is identical. Validation identity version 10
requires coordinated upgrades. Keep signing domain 7 and the pinned Core
manager. On an existing network reconcile outstanding submissions and
[replace incompatible keys](../runbooks/chiado-deployment.md#rollup-manager-and-coordinated-upgrades)
before the switch. The fixture keeps its existing 2-of-3 attester set and
trusts the operator to replace all three signer binaries. Old key holders
retain signing authority. This does not qualify a production migration.

| Check | Expected result |
| --- | --- |
| Configuration | Reject zero, null, malformed or conflicting settings. Different heights produce different validation identities. |
| Execution | Before the height the selector reverts. At and after it the call returns 1. Replay preserves both behaviors. |
| Settlement | Include transactions on both sides, verify their receipts and confirm the canonical L1 commitment covers them. |
| Release | Reproduce the release commitment and exact governance calldata from reviewed files. Reject altered artifacts or a changed schedule. |
