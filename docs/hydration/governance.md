# Hydration governance and runtime upgrades

Hydration needs a way to recover its EEZ rollup even if the rollup stops
producing blocks. That’s why governance runs on the settlement chain (L1).
From there, governance can replace an attester or upgrade the rollup manager
without waiting for another block on the rollup (L2).

Governance can also schedule changes to the rules for executing transactions
on L2. This guide follows a proposed runtime upgrade from V0 to V1 at L2
block 1,000. It shows how governance publishes the decision on L1 and how
operators can check which version applies on either side of that boundary.

**What happens at L2 block 1,000 in this example?** Anyone looking up block
999 sees V0. Looking up block 1,000 returns V1. That tells operators which
rules governance approved for each block.

Publishing the schedule does **not** switch the software that produces or
checks blocks. L1 also keeps its existing verification key. So if a node
still uses V0 for block 1,000, that block can settle as long as it passes
the existing checks. [Enforcing V1](#what-production-enforcement-would-require)
is a separate step.

## Where governance runs

**All three governance contracts run on L1**, where
EEZ settles the rollup. L2 runs the execution rules and applications.
Hydration OpenGov on the Substrate chain is the intended source of decisions.

```text
Hydration (Substrate)       OpenGov approves an exact call
                                      |
                           relay and L1 authentication (planned)
                                      |
Settlement chain (L1)                 v
                           GovernanceExecutor <--- TC multisig on L1
                              +--> AuthorityRegistry (roles and epoch)
                              +--> RuntimeUpgrades (release and L2 height)
                              +--> Manager ProxyAdmin (implementation)
                              +--> Rollup manager (keys and threshold)

Hydration rollup (L2)      Execution rules, precompiles and application state
                           Automatic use of the L1 schedule is still pending.
```

For example, to replace an attester, OpenGov would approve the exact manager
call. A relayer would bring the decision to L1, where an adapter would check
its origin and authorization before queuing it. Today a configured L1 address
stands in for that adapter. Once the executor owns the manager, an approved
call can change its settings directly on L1.

An application change takes a different route. The separate
[Hydration message bridge](https://github.com/galacticcouncil/hydrationX/blob/hydration-bridge/bridge/README.md)
passes messages through an L1 inbox to an L2 receiver. The receiver must
authenticate the Hydration sender and have permission to change the app.
Passing through that inbox does not authorize a call to the L1 executor.

## Who can do what?

The [AuthorityRegistry](../../contracts/src/governance/AuthorityRegistry.sol)
identifies a governance address and a distinct Technical Committee (TC)
contract. The [GovernanceExecutor](../../contracts/src/governance/GovernanceExecutor.sol)
can call contracts on L1 with the permissions they grant it. It forwards no ETH.
For a Substrate developer, the closest analogy is a scheduled Root call with
authority limited to specific contracts.

| Who queues the call | Normal wait on L1 | Who can execute early | Who can stop it |
| --- | --- | --- | --- |
| Governance | 24 hours by default | TC, with the exact approved call | TC veto or governance withdrawal |
| TC multisig | 30 days | Nobody | Governance veto or TC withdrawal |

The clock starts when the queue transaction lands on L1. After the wait,
anyone can execute for seven days. The deadline is exclusive. A veto or
withdrawal calls `cancel(operation)` directly and is final. In particular,
the TC cannot veto a governance cancellation. Once a call matures, the first
successful execution or cancellation wins.

For an urgent manager change, governance queues the exact call and the TC
calls `execute(operation, data)` immediately. This skips only the executor
delay. It cannot accelerate a referendum or deliver a missing message. If
governance is unavailable, the TC can instead queue its own recovery call,
including a change of authority. **After 30 days, a TC proposal can exercise
all permissions held by the executor unless governance has cancelled it.**

Both roles use independent nonces within a shared `epoch`. Changing either
address through `rotateAuthority` or `rotateCommittee` increments the epoch,
invalidates both queues and retires the replaced address. A departed governance
domain is retired too. Existing entries in the runtime schedule stay intact.

When monitoring the queue, check the operation's epoch against the registry
and compare the L1 timestamp with `expiresAt`. Rotation and expiry can leave
an entry marked `Scheduled` even though it can no longer execute.

## What the executor can change

- **Manager settings.** Once the executor owns the [rollup manager](../../eez-core-protocol/src/rollupContract/Rollup.sol),
  it can call owner functions such as `setThreshold` and `updateVerificationKey`.
  [RehearseGovernance](../../contracts/script/RehearseGovernance.s.sol) changes
  a key, rotates the authority and shows why an old queued call fails.
- **Contract implementation.** The manager and its ProxyAdmin have separate
  owners. The optional handoff transfers both to the executor. The
  [proxy test](../../contracts/test/GovernanceProxyIntegration.t.sol) shows
  why transferring only the manager leaves implementation upgrades outside
  the queue.
- **Runtime schedule.** A call to [RuntimeUpgrades](../../contracts/src/governance/RuntimeUpgrades.sol)
  publishes a release and an L2 height. The following example traces that call from approval to lookup.

## Walkthrough from V0 to V1 at block 1,000

[RehearseExecutionUpgrade](../../contracts/script/RehearseExecutionUpgrade.s.sol)
uses two-second L2 blocks and a simulated L1 clock. The timings and hashes
below are fixtures. The script runs entirely in Foundry.

### 1. Identify the release

The genesis release is V0. Each successor increments `runtimeVersion` by one
and must specify the previous release hash, a different release hash and a
later activation height. A release has five fields.

| Field | Meaning |
| --- | --- |
| `runtimeVersion` | Sequential identifier for the execution rules |
| `releaseHash` | Hash of the reviewed release manifest |
| `nodeArtifactHash` | Expected hash of the native node binary |
| `guestArtifactHash` | Expected hash of the program built for the proving environment |
| `programVKey` | Verification key for that program, which may be zero in the ECDSA rehearsal |

The first three hashes must be nonzero. The contract stores supplied values.
It never downloads software or checks the binary running on a machine. The
manifest should cover the full chain document because the genesis header alone
omits extra Hydration and RollupX configuration.

#### How localnet and Lark identify V0

The [Hydration Swarm installer](../../deploy/swarm/common/governance.py)
defines the V0 manifest. EEZ supplies the inputs. Each value is the SHA-256
of the indicated file, written as 64 lowercase hex characters without `0x`.

| Manifest key | File |
| --- | --- |
| `composer_sha256` | Native `eez-composer` executable |
| `genesis_sha256` | Operator's saved, rendered L2 `genesis.json`, including whitespace |
| `signer_sha256` | Native `eez-proof-signer` executable |

Localnet reads the running containers. Lark hashes binaries in the pinned
images and saves a formatted export of the chain document. To reproduce
`releaseHash`, encode those three fields as a single UTF-8 JSON object
with sorted keys, the spaces shown below and no trailing newline.

```python
encoded = json.dumps(manifest, sort_keys=True, separators=(", ", ": ")).encode("utf-8")
release_hash = "0x" + hashlib.sha256(encoded).hexdigest()
```

A rebuild or a formatting change to the saved genesis can change this hash
even if execution rules stay the same. The version and activation height
are separate. The on-chain `hashUpgrade` binds them to the proposed release,
its predecessor and the deployment.

These ECDSA testnets put the Composer hash in `nodeArtifactHash` and the
signer hash in `guestArtifactHash` as a placeholder. There is no ZisK guest
and `programVKey` is zero. This convention applies to the Swarm V0 installer.
`RuntimeUpgrades` accepts a supplied hash and does not prescribe a manifest
format for future releases.

### 2. Queue the exact call on L1

The authority encodes `RuntimeUpgrades.schedule(V0.releaseHash, V1, 1000)`
and calls `GovernanceExecutor.schedule(operation, data)`. The executor checks
the calldata hash and publishes the full call, its origin and both deadlines
in `OperationScheduled`. Reviewers can decode the call before it executes.
`hashOperation` binds the origin, epoch, domain, nonce, target and calldata
hash to this chain, executor, EEZ registry and rollup.

**The two calls named `schedule` happen at different times.** At this point
only the executor has a pending operation. The script checks that
`releaseAt(1000)` still returns V0.

### 3. Execute after the delay

Anyone with the approved calldata can call `GovernanceExecutor.execute` once
`notBefore` arrives and before `expiresAt`. The executor checks the current
authority epoch, target and calldata hash. If the target reverts, the operation
can be retried until expiry. A successful call cannot be replayed.

Here the target is the schedule. It checks the predecessor and the remaining
notice **at execution time**. It computes the expected activation time as
`L2_GENESIS_TIMESTAMP + activationBlock × L2_BLOCK_SECONDS`. It does not
observe the actual L2 head. `hashUpgrade` binds the predecessor, new release,
height, deployment, L2 genesis and block interval into an upgrade ID.

| Seconds since fixture genesis | What happens |
| ---: | --- |
| 0 | The authority queues the call. The rehearsal uses a 100-second governance delay. |
| 100 | The script executes the call. The 1,900 seconds remaining exceed the required 1,000 seconds of notice. |
| 1,800 | The 200-second cancellation cutoff takes effect. Cancellation must execute strictly before this point. |
| 2,000 | Expected time of L2 block 1,000. The script checks the lookup without producing this block. |

**Cancellation depends on the stage.** Before execution, either role can
cancel the queued operation. The nonce stays consumed. After publication,
removing the pending release requires a new operation targeting
`RuntimeUpgrades.cancel(upgradeId)`. Even a TC fast-track must respect
`MIN_NOTICE` for publication and `CANCEL_NOTICE` for removal. Neither role
can rewrite past entries.

### 4. Look up the scheduled rules

After the call succeeds, the contract can answer queries about future heights.

| L2 block | `releaseAt(block)` | Meaning |
| ---: | --- | --- |
| 999 | V0 | The schedule preserves the original release for historical lookups. |
| 1,000 | V1 | First block assigned to V1. |
| 1,001 | V1 | V1 remains scheduled until a later release. |

The script also checks that the manager still has its original verification
key. These assertions cover schedule data only.

## How Rust selects a version

The [schedule reader](../../crates/hydration-governance/src/execution_schedule.rs)
reads contract code and state at a single finalized L1 block hash using
EIP-1898 `requireCanonical`. It trusts the RPC provider. It checks deployment
addresses, contract bytecode hashes, chain identity, timing and ordered history.
Missing finality or unsupported hash reads cause an error.

Every entry, including a pending release, must exactly match a locally reviewed
`supported_releases` entry. **A matching version number with a different binary
hash fails this check.** Operators must independently verify the builds used
to prepare that list. Copying hashes from the schedule would defeat the check.

A future release may still be cancelled. The reader therefore answers only
through the last L2 block whose expected timestamp is at most
`finalized L1 timestamp + min(MIN_NOTICE, CANCEL_NOTICE)`. In the example,
a snapshot finalized at second 100 can answer through second 300, or block
150. To resolve block 1,000 it needs a snapshot finalized at second 1,800 or
later. A refresh may reflect a cancellation but cannot rewrite previously
safe history.

[RuntimeContext](../../crates/hydration-governance/src/runtime.rs) checks the
chain and block timestamp. Its `resolve` method returns one
[ExecutionVersion](../../crates/hydration-governance/src/execution_version.rs)
per block. The rehearsal recognizes V0 and V1. Publishing a snapshot with an
unknown version pauses selection even if the operator listed it. Failed
refreshes also pause selection until recovery. A caller can recheck an
`ExecutionPermit` before using a result. This state exists only in memory.
Older callers that used `resolve(...).1` should use the returned version
directly and resolve each additional height separately.

These release numbers are independent of Hydration `rulesVersion`, native
operations, history encoding, RPC validation version and signing domain.

## Localnet runtime rehearsal

Use the installed 414141/424242 fixture with governance and three healthy signers.
V1 adds a read-only `runtimeVersion()` call at the counter. Before activation
it reverts with `counter: unknown selector`. From the scheduled block it
returns 1. The original counter, roles, chain IDs and genesis block stay intact.

Build the `node` and `signer` targets of `Dockerfile.runtime` from the same
reviewed, clean revision. Use the labels in
[build-images.sh](../../deploy/swarm/common/build-images.sh) and local tags
`eez-localnet-node:<first eight commit digits>` and
`eez-localnet-proof-signer:<first eight commit digits>`. The helper checks
the Core pin, image revision and binary checksums. Keep the same checkout,
launcher and images through verification. Pause new submissions and reconcile
outstanding transactions before the service change. Pending queues are volatile.

```sh
bash scripts/governance/prepare-swarm-governance.sh
revision=$(git rev-parse HEAD)
sudo bash scripts/localnet.sh upgrade-v1 schedule "$revision"
sudo bash scripts/localnet.sh upgrade-v1 install "$revision"
# Once the block after activation exists, submit one fixture transaction.
sudo bash scripts/localnet.sh upgrade-v1 probe "$revision"
sudo bash scripts/localnet.sh upgrade-v1 verify "$revision"
```

1. **Schedule.** The fixture authority queues a call to `RuntimeUpgrades`
   through the normal executor delay. The target is about 70 minutes ahead.
   The helper saves the chain document, plan and expanded reader pins in
   `runtime-v1/` beside the original governance journal. V1 hashes the
   plan's `manifest` as compact sorted JSON with SHA-256. It covers the
   predecessor, height, original and new documents, image IDs and tags,
   revision, launcher and Composer, follower and signer binary digests.
2. **Install.** Wait for L1 to finalize the end of the cancellation window.
   The reader checks both sides of the height against local pins. A veto,
   cancellation, change of release or late finality stops the procedure.
   Swarm stops the Composer, changes all three signers and starts the
   Composer last. The original deployment volume stays read-only. Each
   launcher checks the same immutable `/runtime-v1.json` before startup.
   Run any separate follower with that document and the matching binary.
3. **Check.** The probe tests the marker at the preceding, activation and
   following blocks. It journals one ordinary L2 call and waits for a canonical
   L1 commitment covering its receipt. The read-only `verify` command checks
   the boundary and commitment without sending a transaction.

For later checks, pass the **original V1 image revision** even if the
operator checkout has advanced. `check-governance` reports the pinned V0
release and ownership. `upgrade-v1 verify` checks the V1 release and boundary.

Keep the original governance journal, V1 files and Swarm configs on restart.
Use `up` and `down` to preserve the installed service definitions. Re-rendering
the base stacks alone would lose the overlay. If the switch is interrupted,
keep the Composer stopped until the three signers and Composer agree on the
approved files. Inspect receipts before retrying a submission. A cancelled
plan must never be installed. If finality arrives too late, stop production
before the height and reconcile the final L1 decision. After activation,
retain V1-capable binaries for historical replay. Never roll back to V0
after a V1 block has settled.

This is an operator-coordinated fixture test. The existing ECDSA keys retain
their authority. It does not authenticate OpenGov messages or prove which
software produced a block.

## What production enforcement would require

The [ECDSA verifier](../../contracts/src/ECDSAProofSystem.sol) checks the
authorized attester's signature over the batch commitment. The
[registered verification key](../../crates/eez-control-rpc/VALIDATION_IDENTITY.md)
binds the network profile. Neither identifies the executable holding the key.

For the ECDSA testnets, one possible next step is to have each offline
signer authenticate the finalized schedule and replay each block using the
approved rules. If V1 applies at block 1,000, a batch containing blocks 999
and 1,000 must be checked under both versions or split at that boundary.
A block produced by older software can still be valid under V1.

To reject approvals for the wrong release on L1, settlement would also need
to bind signatures to the release and covered heights and check them against
the schedule. The current verifier receives only a signature and a batch
digest. Even with that change, L1 would rely on two of three signers to
execute the checks honestly. A validity proof can establish correct execution
of an approved program independently of those signers. It does not identify
the Composer executable that produced the block.

A production upgrade needs consistent rule selection in the Composer, evm2,
followers and historical replay. The offline signer or ZisK guest needs
authenticated evidence of the applicable rules. L1 must enforce the authorized
proof policy for the heights covered by each batch, including batches spanning
an upgrade. Recording `programVKey` alone does none of this.

The [trusted V1 rollout](governance-port.md#trusted-v1-rollout) relies on
operators distributing the same L2 chain document and activation height to
every role. L1 continues to trust the authorized attesters.

For incompatible changes today, follow the [coordinated upgrade procedure](../runbooks/chiado-deployment.md#rollup-manager-and-coordinated-upgrades).
It covers pending proofs, replacing or revoking old keys, coordinating runtime
roles and rollback limits. See the [port design](governance-port.md) for the
source revisions and compatibility boundaries.

## Local validation and rehearsal

Use Rust 1.96.0 and Foundry 1.7.1 with the pinned protocol initialized. Run
from the repository root. The two simulations need no RPC or funded accounts.

```sh
cargo +1.96.0 test --locked -p hydration-governance --all-targets
forge test --root contracts --match-contract 'GovernanceExecutorTest|RuntimeUpgradesTest|DeployGovernanceExecutorTest|DeployRuntimeGovernanceTest|GovernanceProxyIntegrationTest'
forge script --root contracts contracts/script/RehearseGovernance.s.sol:RehearseGovernance
forge script --root contracts contracts/script/RehearseExecutionUpgrade.s.sol:RehearseExecutionUpgrade
```

## Optional handoff on a fresh test network

For localnet and Lark use the [Swarm procedure](../../deploy/swarm/README.md#l1-governance).
The standalone instructions below apply to other fresh networks.

Normal startup skips governance deployment. Read the [deployment runbook](../runbooks/chiado-deployment.md)
first. Use an initialized, registered Core manager proxy. The signer must own
both the manager and its ProxyAdmin. Reserve that account exclusively until
both transfers are confirmed. The wrapper stops if either owner differs.

The executor is immutable. The new operation ABI, event layout, and
`HYDRATION_EEZ_GOVERNANCE_V2` domain require matching callers and indexers.
Use a fresh deployment with new reader pins. Existing executors and pending
calls stay on their original version. There is no automatic migration or
rollback of ownership. Chain history and the Rust pins format are unchanged.

The [deployment wrapper](../../scripts/governance/deploy-runtime-governance.sh) defaults
to simulation. It validates the L1 chain, registry, rollup and local reader
policy. The [genesis helper](../../crates/hydration-governance/examples/genesis_identity.rs)
derives the L2 identity and interval from the rendered genesis using the node's
loader. Prepare a public JSON configuration with these fields.

| Fields | Requirements |
| --- | --- |
| `l1_chain_id`, `manager`, `eez_registry`, `rollup_id` | Match the existing deployment. |
| `authority`, `source_domain` | Initial authority address and nonzero bytes32 domain. |
| `technical_committee` | Deployed TC multisig address. Verify its signers and threshold independently. The registry checks code presence and role separation. |
| `manager_proxy_admin` | The manager's ERC-1967 ProxyAdmin contract address, distinct from its owner. |
| `min_delay` | Optional governance delay in seconds. Defaults to 86,400. Allowed range is 1 second through 23 days. |
| `min_notice`, `cancel_notice`, `finality_budget` | Positive intervals in seconds as described below. |
| `genesis_release` | All five release fields above with version 0 and bytes32 hashes and key. |
| `supported_releases` | Optional local list including the exact genesis release. Defaults to genesis only. |
| `max_entries` | Optional history bound from 1 to 100,000. Defaults to 100. |

Set `min_notice > 2 × min_delay + cancel_notice`. This leaves time for two
delays if a role change invalidates a promptly queued cancellation. Allow
extra time for detection, voting and inclusion. Repeated rotations can still
exhaust that window.

Choose `finality_budget` to cover expected L1 finality lag and reader refresh
latency. The wrapper requires `cancel_notice > finality_budget`. The budget
is supplied by the operator. If finality stalls, the reader still refuses
stale lookups. For example, a 30-minute budget, one-hour cancellation notice
and seven-day minimum notice fit the default governance delay. The 200-second
fixture above is unsuitable for a network with a 15-minute finality lag.

If supplied, `l2_block_seconds` and the environment variable
`EEZ_L2_BLOCK_TIME_MS` must match the rendered genesis in their respective units.
Use an external Foundry signer. Keep secrets and authenticated URLs out of
the JSON and source control.

```sh
# Set EEZ_L1_RPC_URL and CURRENT_OWNER in this shell. Simulate first.
bash scripts/governance/deploy-runtime-governance.sh datadir/governance.json \
  datadir/genesis.json datadir/governance-pins.json --account dev-admin --sender "$CURRENT_OWNER"
```

Simulation checks the deployment and current owners. Add `--broadcast` only
when authorizing **both** transfers. The wrapper uses `--slow` for each phase.

1. [DeployRuntimeGovernance](../../contracts/script/DeployRuntimeGovernance.s.sol)
   deploys the executor with its registry, then the schedule. The wrapper checks
   for code at both confirmed addresses and verifies the schedule's executor.
2. [DeployGovernanceExecutor.handoff](../../contracts/script/DeployGovernanceExecutor.s.sol)
   checks the roles, delay, rollup and owners again. It transfers the manager,
   then the manager's ProxyAdmin. The wrapper checks both owners before writing
   pins. Other ProxyAdmins, recovery roles and the attester stay unchanged.

For an executor without a schedule, run `DeployGovernanceExecutor.run` and
`handoff` separately with the same configuration and `--slow`. Verify the
confirmed executor before the second call. Transactions are independent.
On partial failure, inspect receipts, contract code and both owners before
resuming. If only the admin transfer remains, the current admin owner must
complete it separately. Never rerun deployment blindly or overwrite old pins.

After broadcast, verify the recorded contract code hashes against the build.
Forge prints `GOVERNANCE_EXECUTOR`. The registry and schedule retain the
`CONTROLLER()` getter. The reader pins retain `controller` and
`controller_code_hash`. Use matching wrapper and Forge script revisions.

After L1 finality, inspect the schedule read-only. The last argument is the
L2 block number. Start at genesis and use a later height once it falls within
the reader's safe range.

```sh
cargo +1.96.0 run --locked -p hydration-governance --features alloy-provider/reqwest-rustls-tls --example runtime_schedule -- \
  datadir/governance-pins.json 0
```
