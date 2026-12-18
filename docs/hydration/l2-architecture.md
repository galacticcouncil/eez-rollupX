# L2 architecture and contract wiring

RollupX is a custom EEZ rollup derived from `eez-rollup0`, built on **Reth and
REVM**. It uses Ethereum accounts, Solidity and Ethereum JSON-RPC. Its rollup
machinery comes from EEZ rather than Optimism's OP Stack.

The L2 executes application transactions on its own chain. The settlement L1
records accepted commitments to that chain and supplies consensus finality.
EEZ connects them: Composer prepares execution and settlement, the independent
signer checks proposed batches, and contracts on both chains implement the
cross-chain protocol.

Three activities happen on different timelines:

| Activity | What it accomplishes |
| --- | --- |
| L2 execution | Order transactions, run contracts and produce local blocks and receipts |
| Data publication | Publish replay inputs in L1 blobs so other nodes can reconstruct history |
| Settlement | Verify the configured attestation and consume accepted effects against L1 commitments |

A transaction can have a local receipt before its data is published or its
effects have settled. L1 finality is a later milestone. The current ECDSA backend
also means that execution validity depends on authorized attesters; publishing
to an L1 does not by itself remove that trust.

Read this page for the component and contract overview and transaction lifecycle.
The [Hydration inventory](../hydration.md) lists custom consensus rules, and the
[localnet guide](localnet.md) describes local configuration. Linked specifications
define exact behavior where this introduction simplifies it.

## Runtime components

```mermaid
flowchart TD
    U[Wallet or application]
    subgraph NODE[eez-node process]
        Q[L2 mempool and sequencer]
        C[Composer]
        D[Deriver]
        K[Shared BlockCommitter]
        L2[L2 Reth engine, EVM and database]
        Q -->|Ordinary block production| K
        Q <-->|Sync-slot coordination| C
        C -->|Composed blocks| K
        D -->|Replay, reconcile and update safe/finalized heads| K
        K -->|Payload and fork-choice control| L2
        L2 -->|State, blocks and execution witnesses| C
    end
    U -->|Ordinary L2 transaction| Q
    U -->|Cross-chain request through Composer fronts| C
    V[L1 execution/beacon clients and watcher]
    V -->|L1 state and opportunities| C
    V -->|Canonical batches, blob data, reorgs and finality| D
    C -->|Blocks, witnesses and settlement proposal| S[Independent proof signer]
    S -->|ECDSA attestation| C
    C -->|Submitter: ordered bundle and blob sidecars| B[L1 builder]
    B -->|Candidate payload through relay and MEV-Boost| P[L1 proposer]
    P -->|Proposes block for L1 consensus| L1[Canonical L1: settlement executes EEZ contracts]
    L1 -->|Execution data and consensus/blob access| V
    V -->|Canonical L1 data| F[Optional separate eez-follower: own deriver and L2 engine]
```

Arrows describe control or data dependencies, not a strictly sequential pipeline.
EEZ contracts execute as part of the L1 execution payload, including builder
simulation and canonical block execution; they are not a service invoked after
consensus. The deriver reads the resulting canonical L1 history and blob data
through chain clients. It does not receive a direct contract callback.

The follower is a separate node with its own chain access and engine. Its arrow
shows the same canonical data source, not a requirement to use the Composer's
watcher. An optional sequencer feed can supply its unsafe head; safe/finalized
heads remain L1-derived. See the [follower launcher](../../crates/eez-follower/src/lib.rs).

| Component | Responsibility |
| --- | --- |
| Reth and REVM | EVM execution, state/database access, blocks, receipts, networking and Ethereum RPC |
| Sequencer and scheduler | Local block production and coordination of settlement opportunities |
| Composer | Cross-chain request admission, simulation, grouping, proving requests and L1 submission |
| L1 watcher and chain clients | Canonical L1 state/context and consensus/blob access |
| Independent proof signer | Witness-backed replay, settlement validation and public-input attestation |
| Deriver | Reconcile L2 against accepted canonical L1 commitments and published data |
| Follower | Reconstruct L2 history from canonical L1 commitments and blob data |

Composer, the sequencer, the deriver and the L2 execution engine run together
inside the same `eez-node` process. The sequencer orders transactions and produces blocks;
Composer coordinates cross-chain work and settlement of both ordinary and
cross-chain activity. The proof signer is a separate process/service. These
rows describe logical responsibilities, not separate service requirements. See the
[production launcher](../../crates/eez-node/src/lib.rs) and
[Swarm service topology](../../deploy/swarm/README.md#services-and-interfaces).
Composer fronts serve cross-chain admission, all `eez_*` methods and wallet
discovery. Regular node RPC serves standard `debug_*` calls; see the
[discovery contract](../proposals/composer-wallet-discovery.md).

Ordinary L2 production follows the local clock and can continue while L1,
proving or settlement is unavailable. A local receipt precedes canonical L1
settlement, and speculative execution may be replaced during reconciliation.
The [history/offline-proving contract](../proposals/l1-origin-and-offline-proving.md)
defines that separation. L1 consensus supplies settlement finality.

## Following an ordinary transaction

Consider an ordinary transfer from Alice to Bob on L2:

1. Alice signs an Ethereum-compatible transaction and submits it to the L2 RPC.
   It enters the mempool; cross-chain requests instead use Composer's fronts.
2. The sequencer selects the transaction for a block. The L2 EVM executes it,
   updates balances and charges fees; the node stores the block, receipt and
   execution witness. A witness supplies the state data needed for independent
   replay without a full copy of the database.
3. Composer selects an unsettled range ending at a permitted Sync boundary.
   It builds the replay data, blobs and settlement entries and requests signer
   validation. Batching can include many L2 blocks, including empty ones.
4. After checking the response, Composer signs a blob-carrying L1 transaction
   with the poster key and submits it through the configured builder path.
5. In canonical L1 execution, EEZ verifies the attestation and applies accepted
   commitment transitions. The deriver maps those transitions back to L2 and
   updates the node's safe head. L1 finalization later advances its finalized head.

| L2 head | Meaning for the application |
| --- | --- |
| Unsafe / locally executed | A local block and receipt exist, but settlement may replace that history |
| Safe / settled | The matching history is accepted on canonical L1; an L1 reorg can still affect it |
| Finalized | The corresponding L1 settlement history has finalized under L1 consensus |

Finalization does not remove attester or upgrade-authority trust. It describes
the canonicality of the settlement, not a stronger execution-proof backend.

The runtime distinguishes ordinary **Live** production, **Future** construction
ahead of a target timestamp, and **Sync** boundaries where cross-chain effects
can land and settlement ranges end. A Sync boundary is not a promise to publish
every interval. Settlement policy decides when to prepare a post; gas, blob,
prover and timing limits decide what fits. The
[settlement policy](../configurable-settlement-policy.md) defines the exact
triggers, admission limits and retry rules.

### Local timing and settlement example

The [local Hydration testnet](localnet.md) uses L1 chain ID **414141**, L2 chain
ID **424242**, a **two-second L2 interval** and **12-second L1 slots**. The
following example describes the local setup recorded on 2026-11-26; other
deployments can select different timing and settlement policies.

Six L2 positions fit into the 12-second grid, with the final position a Sync
boundary. Preparation can begin after position three, nominally six seconds
into the interval, leaving time for validation and submission. Future block
construction helps prepare the target Sync before its timestamp.

The recorded policy prepares settlement when ordinary transactions or eligible
cross-chain work require it. Otherwise, it consolidates empty history after
**900 unsettled L2 blocks**, roughly 30 minutes at this cadence. A Sync boundary
can therefore remain an ordinary checkpoint without cross-chain effects or an
L1 post; a 12-second grid does not require settlement every 12 seconds.

The recorded local counter canary illustrates the difference between execution
and settlement:

```text
Counter executes in L2 block 550
    → signer validates the window through block 558
    → one-blob settlement transaction is included in L1 block 13022
    → independent RPC checks confirm the matching canonical L2 commitment
```

This established canonical settlement of the increment, not that the L1 block
had already finalized. The [local validation record](localnet.md#local-validation)
distinguishes that result from outstanding cross-chain, follower, recovery and
ZisK qualification. The example is historical evidence, not a current health check.

### When settlement falls behind

A publication outage leaves the locally executed head ahead of the L1-derived
safe head. Ordinary transactions can continue while local execution and durable
witness storage remain healthy. An L1-only follower cannot advance its safe
head from unpublished activity.

On recovery, Composer settles retained ordinary history in bounded ranges,
preserving the recorded transactions and L1-history choices. Catch-up can use
an actual-parent binding or an explicit recent historical anchor. In historical
mode, complete parent-linked L1-header evidence connects the older origin to
the recent anchor; old L2 blocks do not each need an old hash accessible through
L1 `BLOCKHASH`. The anchor must still be available at inclusion, and proof and
evidence limits apply. Recovery beyond those limits is not specified. See
[multipart recovery](../proposals/l1-origin-and-offline-proving.md#multipart-recovery-outside-the-l1-blockhash-window).

Live cross-chain work depends on its target L1 context and may require a fresh
proposal and attestation. Replacing a speculative cross-chain block can rebuild
its descendants; local receipts remain reversible. Pending cross-chain requests
and retry counters are in memory. After restart, ordinary history is rechecked
against canonical L1, and clients may need to resubmit unsettled cross-chain
work. Durable block storage does not imply durable request-queue recovery.

For example, with a two-second L2 interval, a two-hour publication outage can
leave roughly 3,600 additional local blocks above the last settled head.
Recovery publishes and settles that backlog in admissible parts while ordinary
production continues. It does not require putting two hours of activity into
one transaction, and catch-up speed depends on available settlement capacity.

## Cross-chain execution

Composer simulates combined L1/L2 execution before settlement. The EVM on one
chain does not directly execute against another chain's live database. Instead,
EEZ prepares matching execution tables and commitments for both sides.

For an L2-origin call:

1. An L2 application calls a local proxy representing an L1 contract.
2. Composer prepares the cross-chain execution and the result used on L2.
3. The signer validates the proposed L2 execution and settlement payload.
4. At L1 settlement, EEZ executes the corresponding L1 calls and checks the
   recorded cross-chain observations against the committed rolling hash.
5. The deriver reconciles the actually consumed effects with L2 history.

L1-origin calls use an L1 proxy representing an L2 contract. Composer prepares
the corresponding L2 effects and the result that the L1 call will observe.
Supported calls can include static reads, nested calls and callbacks. The
signer accepts a narrower profile than Core; its
[supported profile](../../crates/eez-proof-signer/SPEC.md#1-purpose-and-supported-profile)
defines the boundary. This fork supports interactions between L1 and one
configured L2; Core's broader multi-rollup model does not enable arbitrary
L2-to-L2 calls in this signer profile. Prepared results remain conditional on
canonical settlement, not a guarantee of immediate cross-chain completion.

For example, an L2 application may call an L1 contract that calls back into L2
before returning. Composer simulates this call tree and prepares the tables and
return values for its supported execution pattern. On inclusion, the L1 portion
must actually execute consistently with the committed observations. Missing the
target context can require recomposition; a locally observed result is not a
completed L1 action. This coordination is why Composer needs a compatible
builder accepting ordered bundles rather than just a public transaction RPC.

A `CrossChainProxy` represents one remote address and rollup ID. Its deterministic
address also depends on the local EEZ manager and proxy creation code. When it
calls a local target on behalf of a remote source, the target sees the proxy as
`msg.sender`; applications must authenticate that remote identity through the
correct deployment.

Execution tables describe incoming calls and expected outgoing calls. Rolling
hashes bind recorded call observations and outcomes; starting rollup commitments
bind execution to the required history. These checks have defined limits and
do not replace proof-system trust. Although the Core ABI calls these commitments
`root`, this fork uses **L2 block hashes**, including canonical prefix-block
hashes for intermediate checkpoints. Block headers commit to state and receipts;
these are not bare EVM state roots. The
[RPC commitment contract](../../crates/eez-control-rpc/SPEC.md#31-settlement-batch-and-native-da)
defines that distinction. The pinned
[Core specification](../../eez-core-protocol/docs/CORE_PROTOCOL_SPEC.md) and
[call-pattern limits](../../eez-core-protocol/docs/CALL_PATTERN_LIMITS.md)
describe the exact guarantees.

L2 native transaction type `0x45` carries privileged cross-chain operations
under the reserved system identity. Type `0x46` records authenticated L1 history.
Neither requires an operator system-account signing key. See the
[native transaction profile](../proposals/native-system-transactions.md) and
[history contract](../../contracts/L1_HISTORY_SPEC.md).

Live cross-chain proposals bind the intended L1 parent and timestamp. Composer
submits an ordered bundle to an L1 builder, then the relay/MEV-Boost path connects
the candidate block to the L1 proposer. Historical ordinary catch-up can use
the explicit recent-anchor mode described above. A failed live attempt cannot simply become
historical mode. Builder acknowledgement and a posting receipt do not establish
completion of every effect: partial consumption is supported. The
[settlement ownership contract](../../crates/eez-control-rpc/SPEC.md#8-settlement-ownership-after-submission)
owns reconciliation and request disposition.

## What the blobs publish

Each settlement ties together three different artifacts:

| Artifact | Purpose |
| --- | --- |
| Blob payload | Public replay inputs for the L2 history and cross-chain semantics |
| L1 transaction calldata | Batch entries, proof-system selection, blob references and attestation bytes consumed by EEZ |
| Signer request evidence | Blocks, state witnesses and L1-header evidence used off-chain to decide whether to attest |

The signer's evidence is not copied wholesale into the blobs. An L1 EVM contract
does not read the full blob payload: EEZ binds selected blob hashes in its public
inputs, while the signer and followers decode the data off-chain.

Composer publishes a compact binary replay record in EIP-4844 blobs. The native
profile contains one leading rollup-operations message, followed by complete
cross-chain semantic transactions when present, and an end-of-blob-stream marker.
It uses the pinned
[EEZ blob format](../../eez-core-protocol/docs/blobs/BLOB_FORMAT_SPEC.md);
this fork's native profile puts the complete stream into blobs with no calldata
tail.

| Published data | Contents |
| --- | --- |
| Ordinary L2 operations | Exact transaction bytes, including signatures for signed transactions; per-block transaction counts; beneficiaries and `extraData`; compact empty-block and repeated-metadata runs |
| Recorded L1 history | Native `0x46` history-update transactions in the ordinary prefix |
| Cross-chain semantics | Originating transaction data, call identities, calldata and value, return/revert data, and transaction, nesting and rollback markers |

The operations payload currently uses V1, while historical V0 remains readable;
the enclosing standardized EEZ stream remains version `00`. Cross-chain native
transactions and paired outbound user transactions are reconstructed from the
authenticated semantic stream rather than duplicated in the ordinary column.
The [native profile](../proposals/native-system-transactions.md#direct-v0-wire-contract)
and [operations codec](../../crates/eez-payload-codec/src/v0.rs) define this split.

A follower combines these published inputs with genesis, prior state, protocol
rules and canonical L1 context to reconstruct execution. Blobs do not contain a
full database snapshot or the signer's execution witnesses. Execution computes
the resulting state, receipts and logs. The attestation and settlement entries
are supplied through the L1 settlement transaction, whose public inputs bind
the selected blob hashes. Blob publication supplies replay data; contract
verification and canonical consumption establish settlement.

Reconstruction also requires access to the historical published data. A live
beacon node's blob retention is not a permanent archive; a fresh follower needs
the required blobs or a supported recovery source. See the
[recovery procedure](../runbooks/chiado-deployment.md#recovery-and-upgrades).

## Attestation and authority

The current backend is **ECDSA attestation**. `eez-proof-signer` independently
replays blocks from witnesses, checks the configured execution and settlement
rules, recomputes the public-input hash and signs it. The signer has no chain
RPC provider; Composer supplies the evidence required by the
[signer specification](../../crates/eez-proof-signer/SPEC.md).

The attestation flow is:

1. Composer sends the proposed block window, execution witnesses, L1-header
   evidence and settlement payload to the signer.
2. The signer independently validates execution, applicable Hydration rules,
   blob encoding, commitments and settlement effects, then recomputes the hash
   it authorizes. It does not blindly sign a Composer-supplied hash.
3. Composer includes the resulting 65-byte ECDSA signature in the L1 batch's
   proofs array.
4. EEZ recomputes the public-input hash from the submitted batch and calls
   `ECDSAProofSystem`, which checks recovery against the authorized attester.
5. Entry consumption checks starting rollup commitments and executes applicable
   effects. The deriver observes canonical consumption; L1 consensus determines
   later finality.

The attester key approves the public-input hash. The separate L1 poster key
signs and pays for the settlement transaction. The signer receives no poster
key, submits no transactions and does not pay L1 gas. Composer validates the
signer's response before constructing the final submission.

The public-input hash binds full mutable/static entries, selected blob hashes,
batch calldata, rollup-specific L1 context and the per-proof-system rollup/key
accumulator. Core can optionally bind the submitter; the current signer profile
does not support sender binding. The signature does not cover every transaction
argument: for example, Core's immediate-versus-queued dispatch counts are outside
the public input. See the exact
[multi-prover construction](../../eez-core-protocol/docs/MULTI_PROVER_SPEC.md) and
the fork's [ECDSA verifier](../../contracts/src/ECDSAProofSystem.sol).

An attestation authorizes a particular validated settlement hash. It does not
establish future inclusion, canonicality, finality or complete consumption of
every cross-chain effect. The
[signer guarantees](../../crates/eez-proof-signer/SPEC.md#11-what-the-signature-does-not-establish)
describe the precise limits.

The on-chain ECDSA verifier checks authorization of that hash. The attester is
trusted to perform validation; the signature is not an on-chain proof of the
execution trace. This deployment has neither an Optimism-style fault-proof path
nor a wired ZisK execution-proof path. The Hydration ZisK adapter exists, but
the real guest/prover and production integration remain outside this deployment.
A compromised attester key can authorize false claims within the remaining
on-chain checks. Separating the signer process from Composer does not create
independent organizational control of their keys.

The recorded deployment uses one attester. Core supports proof-system thresholds;
the fork's [attestation quorum procedure](../runbooks/attestation-quorum.md)
defines explicit multi-attester operation with separate verifier/key members.
Trust independence depends on who controls those members, not their process count.

Administrative authority also belongs in this model. ProxyAdmin owners can
replace contract implementations. The Core Rollup owner controls proof-system
membership, keys and threshold, and can call its root-replacement escape hatch
subject to registry restrictions. See
[Core Rollup](../../eez-core-protocol/src/rollupContract/Rollup.sol) and the
[manager/key upgrade policy](../runbooks/chiado-deployment.md#rollup-manager-and-coordinated-upgrades).

## Contract inventory

The [deployment script](../../scripts/deploy.sh) broadcasts the L1 infrastructure
and registers the rollup with its genesis block commitment:

| L1 contract | Role |
| --- | --- |
| Core `EEZ` registry/dispatcher | Register rollups, track commitments and ETH accounting, verify batches and dispatch cross-chain effects |
| Core `Rollup` manager | Configure this rollup's allowed proof systems, keys and threshold; supply the L1 context binding |
| Fork `ECDSAProofSystem` | Verify the authorized attester's signature over the batch public-input hash |
| EEZ and Rollup implementations, proxies and ProxyAdmins | Upgradeable instances and their separate upgrade authority |

The configured verification key binds the network profile and deployment
identities into Core's public inputs. Registration does not attest the signer
binary or every genesis JSON field. The RPC validation identity additionally
binds the complete chain document; see
[validation identity](../../crates/eez-control-rpc/VALIDATION_IDENTITY.md).

The following L2 infrastructure is installed **in genesis**, including proxy
storage and administration, rather than broadcast as ordinary deployment
transactions:

| L2 contract | Public proxy address | Role |
| --- | --- | --- |
| `EEZL2` | `0x4B2760F84B83d6b3829E30A7573B0172B6d6402C` | L2-side cross-chain execution tables, calls and proxy management |
| `L1BlockhashContract` | `0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee0077` | Authenticated imported L1 number/hash pairs |
| `FeeVault` | `0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee0078` | Accumulate ordinary L2 base fees for treasury withdrawal |

Each proxy has an implementation and dedicated ProxyAdmin. The
[genesis generator](../../scripts/update-eezl2-genesis.sh) owns the fixed account
layout; the [history specification](../../contracts/L1_HISTORY_SPEC.md) and
[treasury runbook](../runbooks/fee-vault.md) own their behavior and upgrades.
Priority fees go to the block beneficiary selected by the producer.

Cross-chain identity proxies are created as integrations need them. Bridges,
tokens, oracle/PEPL applications and test probes are application deployments;
they are not implied by enabling the base rollup or its Hydration roles.
The counter at `0x0000000000000000000000000000000000000800` is an engine
precompile, not a Solidity deployment. The
[Hydration inventory](../hydration.md#activation-and-compatibility-contract)
defines its genesis activation and matching executor/signer rules.

## Hydration behavior and fees

Hydration-specific rules activate together through a valid `config.hydration`
section in L2 genesis. Without that section, the Hydration hooks are inert.
The configured profile adds:

- A reserved Live-block prefix: optional L1-history update, optional oracle
  update, optional PEPL keeper transaction, then ordinary transactions. The
  configured authorities enter through the ordinary L2 mempool.
- A stateful counter precompile at `0x...0800`, installed by the L2 EVM factory.
- Matching checks in block production, import, follower execution and independent
  signer replay. All participants must use the same genesis rules.

EEZ's native history/cross-chain machinery is part of the base rollup; the
Hydration overlay adds the role ordering and counter behavior. The counter is
not a deployed oracle, keeper or governance application. Those applications
need their own contracts. See the [feature inventory](../hydration.md#feature-inventory).

Ordinary L2 transactions pay L2 gas: base fees go to FeeVault and priority fees
to the block beneficiary. The poster separately needs L1 funds for settlement
execution and blob fees. Native `0x45`/`0x46` transactions pay zero fees while
their execution remains metered against block limits. Optional application
cross-chain fee quotes are a separate policy; L2 fee collection does not by
itself transfer funds to the L1 posting wallet. See the
[settlement fee policy](../configurable-settlement-policy.md) and
[treasury operations](../runbooks/fee-vault.md).

## What an operator runs

The current producer deployment runs `eez-node`, a separate proof-signer service,
and L1 execution/consensus access. The producer launcher embeds an L1 execution
client; a beacon client supplies the consensus/blob view. Signer process
separation allows different hosting or control, but does not require a different
physical server. A separate follower can independently reconstruct settled L2
history without running Composer or holding an attester key.

| Infrastructure | Deployment responsibility |
| --- | --- |
| Composer/sequencer node and settlement poster | L2 operator |
| Signer services and attester keys | Authorized attester operators; independent control must be arranged explicitly |
| Chain clients, official RPC, monitoring and historical-data recovery | L2 operator or selected providers |
| Compatible L1 builder path | Team-operated or external arrangement; required capabilities must be verified |
| Explorers and their databases | Optional application infrastructure, not part of execution validity |
| L1 proposer/validator network | Existing settlement-chain operators on a public L1 |

The private test environment also runs its own L1 validators, builder, relay,
MEV-Boost and supporting databases to exercise the full path. A deployment on
an existing public L1 uses that chain's consensus network. It still needs its
own compatible submission arrangement. The private test topology does not
establish which organizations will run each mainnet role.

## Networks and deployment records

| Environment | Settlement L1 chain ID | L2 chain ID |
| --- | --- | --- |
| Localnet | 414141 | 424242 |
| Lark staging | 686868 | 696969 |
| Chiado | 10200 | Selected per deployment |

Lark staging uses a separate private Ethereum PoS L1. The Hydration Lark chain
is not its settlement chain. Network selection is documented in the
[network index](../../deploy/networks/README.md); deployment operations and
qualification remain in the [Swarm guide](../../deploy/swarm/README.md).
This topology does not assign mainnet operator ownership: attester control,
upgrade authority and the compatible builder arrangement require deployment
decisions separate from selecting the settlement L1.

The recorded Lark bootstrap used runtime revision `6b788a9e` and the Core pin
above, deploying EEZ, the ECDSA proof system and unchanged Core Rollup manager,
then registering rollup ID 1. The inventory records counter settlement and
L2/explorer readiness; this overview makes no fresh live-health or broader
cross-chain/recovery qualification claim.

L1 addresses vary per deployment. Use its generated `deployments.env` for the
registry, manager, proof system, implementation/admin addresses and rollup ID.
Use the accompanying generated genesis and profile for L2 bindings. Preserve
those records together; an address from a previous network or a base fixture
does not identify the active deployment.

## Source baseline

Fresh Core v0.1.0 deployments use a new EEZL2 implementation and a separate
contract that supplies the proxy creation bytecode. The registry checks a closing
ETH balance on each update. The signer checks the change between consecutive
balances against observed transfers. See the [version 11 deployment boundary](../../crates/eez-control-rpc/VALIDATION_IDENTITY.md#core-v010).


This guide was introduced at fork revision
`1431c93e1a896d01efed72bdf0908476f3aaa6fa`. Runtime wiring and explanatory text
were checked against `b0e7c541cca05179eef275b66d77773d8d36c2d0` on 2026-11-30,
with Core pinned to `84a5b5207880f192a6a5896cbfe0bac5249db47f`. Source inspection
does not establish deployment of that revision. Historical Lark runtime identity
and qualification limits are stated separately above.
