# What the Hydration side needs

Status: draft, 2026-12-14. For whoever builds the Hydration contracts and the relayer. The EEZ
side is described in [README.md](README.md); this file lists what the other side has to do and
why. Requirements are numbered so they can be referred to; none is accepted yet.

| Direction | Our side (EEZ) | Needed on the other side |
| --- | --- | --- |
| Hydration → L2 | Built: `L1Inbox` on Ethereum, `HydrationMessageReceiver` on the L2 | A sender contract on Hydration ([S1–S5](#1-sending-from-hydration)) and a relayer that hands each signed message to `L1Inbox` ([R1–R6](#2-relaying-hydration--l2)) |
| L2 → Hydration | Nothing to deploy: an L2 contract publishes through the Ethereum Wormhole core via EEZ | A receiver contract on Hydration ([H1–H7](#3-receiving-on-hydration)) and a relayer that brings each signed message to it ([T1–T3](#4-relaying-l2--hydration)) |

**Neither direction delivers in order.** Messages arrive in the order they are relayed, and one
that is refused does not hold back later ones. If order matters, put a counter in the payload and
check it in the receiving app.

On test networks without Wormhole, `TestWormholeCore` stands in for the core, and scripts sign
messages as its test guardian; see
[Plugging in the real Wormhole](README.md#plugging-in-the-real-wormhole). That covers our L1 and
a fresh Hydration dev chain. A test network forked from Hydration mainnet keeps EVM chain id
222222 and the real core, so a test there needs the real core's guardian set replaced in the
fork's storage instead. Nothing on the Hydration side has been run yet.

Terms:

- **Signed message (VAA):** a Wormhole message plus the guardians' signatures. Its **emitter** is
  the contract that called `publishMessage`, as 32 bytes (the 20-byte address left-padded with
  zeros). Each emitter's messages are numbered by a **sequence**.
- **Composer:** the operator that builds the L2's blocks and settles them on Ethereum. Its
  **fronts** are its JSON-RPC endpoints for Ethereum and for the L2. A **post** is its Ethereum
  transaction that carries a proof and the matching cross-chain calls.
- **EEZ proxy:** the contract that stands in on one chain for an address on the other. **Rollup
  id:** EEZ's number for a chain; Ethereum is 0.

## Fixed values

| Value | |
| --- | --- |
| Wormhole chain ids | Hydration 73, Ethereum 2 |
| Wormhole core on Hydration (EVM chain 222222) | `0x3792a6d63c31941B2805181771795D9176fA82A1`. Fee 0 and guardian set 7 when checked on 2026-12-14 |
| Wormhole core on Ethereum | `0x98f3c9e6E3fAce36bAAd05FE09d375Ef1464288B`. Fee 0 and guardian set 7 when checked on 2026-12-14 |
| Finalized consistency level | 202 |
| Message tag, Hydration → L2 | `keccak256("eez.hydration.l2-message.v0")` = `0x4f6601dff1daa8db67e8f9103c0cb2f62f5d882f6d79dabe64b875f58595b876` ([`HydrationMessage.TAG`](src/HydrationMessage.sol)) |
| `L1Inbox`, the EEZ registry on Ethereum, `EEZL2`, the L2 chain id and rollup id, the Composer's fronts | Set per deployment; there is no mainnet deployment yet. `eez_composerInfo` on a front returns the registry, `EEZL2` and both EVM chain ids |

## 1. Sending from Hydration

A Hydration contract sends a message to an L2 contract by publishing it on Hydration's Wormhole
core:

```solidity
bytes memory payload = abi.encode(TAG, l2ChainId, l2Target, data); // = HydrationMessage.encode
wormhole.publishMessage{value: wormhole.messageFee()}(nonce, payload, 202);
```

- **S1. The payload is exactly `abi.encode(bytes32 TAG, uint256 l2ChainId, address l2Target,
  bytes data)`.** `l2ChainId` is the L2's EVM chain id and `l2Target` an L2 contract that
  implements `IHydrationMessageReceiver`. `nonce` is free; the inbox ignores it. *Why:* `L1Inbox`
  rejects a payload that does not start with `TAG` (`NotAnL2Message`) or does not decode as those
  four types, and the chain id stops a message meant for one L2 from being relayed into another,
  since a Wormhole message is valid on every chain.
- **S2. The consistency level is 202 (finalized).** *Why:* `L1Inbox` rejects every other level.
  The guardians then sign only after Hydration has finalized the block, so a reorg on Hydration
  cannot undo a message the L2 already acted on.
- **S3. Pay exactly `messageFee()`.** *Why:* the core rejects any other amount. It is 0 today.
- **S4. The sending contract's address is the sender the L2 app sees.** It arrives as Wormhole's
  32-byte emitter address, the 20-byte address left-padded with zeros. Deploy the sender once and
  give its address to the L2 app owners. Deploying a contract on Hydration's EVM needs a deployer
  that Hydration governance has whitelisted (the `EVMAccounts` pallet).
  *Why:* `L1Inbox` passes on messages from any Hydration contract, so each L2 app accepts only the
  senders it knows.
- **S5. Publish each message once; never publish again to retry.** *Why:* each publish gets a new
  sequence number and so a new message id, so the L2 app would accept the copy as a second
  message. A retry is a new relay of the same signed message (R5). Publish again only if the first
  publish has no `LogMessagePublished` in a finalized Hydration block.

## 2. Relaying Hydration → L2

Anyone can relay. The relayer pays gas on Ethereum. If the deployment charges cross-chain fees
([`EEZ_FEES_L1_TO_L2_ENABLED`](../docs/configurable-settlement-policy.md#cross-chain-fee-configuration),
off by default), it also pays the Composer's fee: quote the exact relay transaction with
`eez_quoteFee` on the L1 front and sign it with the quoted fee fields, or the front refuses it.

- **R1. Wait for the guardians' signatures, then fetch the signed message** by (emitter chain 73,
  emitter, sequence), from a guardian spy or a Wormhole API. Find the messages in the
  `LogMessagePublished` events of Hydration's core: relay those whose payload starts with `TAG` and
  names this L2's chain id; the emitter is the event's `sender`. *Why:* with level 202 the
  guardians sign only after Hydration finalizes the block.
- **R2. Send `L1Inbox.relayMessage(vaa)` through the Composer's L1 front, not through an ordinary
  Ethereum RPC.** *Why:* the relay is an Ethereum → L2 call. Only the Composer can include it in
  a post with the matching L2 delivery. Sent past it, the call reverts because no post carries an
  entry for it (`ExecutionNotInCurrentBlock` in a block without a post for the L2,
  `ExecutionNotFound` in one whose post has no matching entry).
- **R3. Estimate first and read the result.** Only code 3 with revert data is a revert. A `-32000`
  error comes from the estimator:
  - `error.data.retryable` true (`settlement_reconciliation_pending`,
    `estimation_context_changed`): retry soon.
  - `error.data.code` `insufficient_funds`: fund the relayer's wallet, then retry.
  - No data and a busy, timeout or transport message: retry with backoff.
  - Any other `-32000` (for example an unsupported cross-chain estimate, or execution that
    differs from the composition): it can depend on the message itself, so retry a bounded number
    of times, then report it instead of retrying forever.

  Reverts:
  - Final: `WrongSourceChain`, `NotFinalized`, `NotAnL2Message` and `WrongDestination` (the
    message is not one for this inbox).
  - `AlreadyDelivered`: stop sending, but keep the message. The estimate runs on L2 blocks that
    may not have settled, and a Composer restart can discard them. Keep reading `delivered(id)`
    until R4 holds, and relay the message again if it reads false.
  - `InvalidMessage(reason)`: this copy's signatures do not verify on the Ethereum core now. It may
    be a bad or partial copy, signed by a guardian set the core has not installed yet
    ("invalid guardian set"), or by an old set that has expired ("guardian set has expired").
    Fetch the message again and retry; the id does not change. It is final only if a fresh copy
    signed by the core's current guardian set still fails. A plain error string from the core
    (for example "VM version incompatible") means a malformed copy: fetch it again.
  - `MissingDeliveryReceipt`: the L2 target returned no receipt (no code at that address, or not
    a receiver). Final unless a receiver is deployed at that address later.
  - An empty revert: a payload that starts with `TAG` but does not decode (final), a target with
    code but without `onHydrationMessage` or a fallback, or an app that reverted without a reason.
  - `NotFromL1Inbox` usually means the setup step in R6 is missing. `ExecutionNotInCurrentBlock`
    or `ExecutionNotFound` means the relay did not go through the front (R2).
  - Any other revert comes from the L2 app refusing the message; retrying later is up to the app.
- **R4. "Done" means `delivered(id)` is true on the L2 app at the L2's `finalized` block.** Keep
  the signed message until then: the Composer keeps pending work in memory, and a restart can
  discard L2 blocks that have not settled. `id` is the message hash, `keccak256(keccak256(body))`,
  where `body` is the signed message from the timestamp onward, after the signatures; the core's
  `parseVM(vaa)` returns it as `hash`. *Why:* the receipt on Ethereum and the `MessageRelayed`
  event do not prove delivery. EEZ can return a predicted `DELIVERED` for a call it never applied
  on the L2 ([README.md](README.md), rule 3). `eez_getCrossChainTransaction` on the front shows
  when the relay has settled, or why it was rejected; a missing receipt alone does not prove a
  rejection.
- **R5. To retry, relay the same signed message again,** or a freshly fetched copy of it (R3).
  Relay again too when the front reports the relay rejected, or R4's check never turns true.
  *Why:* a failed relay changes nothing,
  and the L2 app accepts each id once, so a duplicate relay fails with `AlreadyDelivered`
  instead of delivering twice.
- **R6. Setup, once per L2: create `L1Inbox`'s EEZ proxy on the L2,** with
  `EEZL2.getOrCreateCrossChainProxy(L1Inbox, 0)`. Anyone can call it, and it does nothing if the
  proxy exists (`createCrossChainProxy` reverts then). Check it with
  `authorizedProxies(computeCrossChainProxyAddress(L1Inbox, 0))` on `EEZL2`, and again after an
  EEZ upgrade. *Why:* the current Composer does not create that proxy when it simulates the
  delivery, so every relay fails with `NotFromL1Inbox` until it exists.

## 3. Receiving on Hydration

An L2 contract publishes through the Ethereum Wormhole core via EEZ ([README.md](README.md),
"From the L2 to Wormhole"). The message's emitter is that L2 contract's EEZ proxy on Ethereum, and
the payload is whatever the L2 contract chose. Deploying the receiver needs a whitelisted deployer
(S4). A receiver contract on Hydration, given a signed message:

- **H1. Verifies it with Hydration's Wormhole core (`parseAndVerifyVM`) and requires `valid`.**
  Hydration's core can install a new guardian set later than Ethereum's (set 7 arrived there
  about 19 days later), so a correctly signed message can fail with "invalid guardian set" for a
  while (T3).
- **H2. Requires emitter chain 2 (Ethereum).**
- **H3. Requires the emitter to be the expected L2 contract's EEZ proxy on Ethereum, not the L2
  contract's own address.** Get the address with
  `computeCrossChainProxyAddress(<L2 contract>, <L2 rollup id>)` on the EEZ registry on Ethereum,
  store it in the receiver's configuration and compare `vm.emitterAddress` with
  `bytes32(uint256(uint160(proxy)))`. *Why:* only EEZ can make that proxy call anything, and only
  for a proven call by that L2 contract, so the emitter identifies the sender. An EEZ upgrade can
  change the proxy address, so check it again after one. Then add the new emitter (its sequence
  starts at 0) and remove the old one only once all of its messages are delivered.
- **H4. Requires consistency level 202.** *Why:* the guardians then sign only after the Ethereum
  block with the Composer's post is final, so a reorg on Ethereum cannot remove a message that
  Hydration has already acted on.
- **H5. Records each message's `vm.hash` and rejects repeats.** Not a hash of the whole signed
  message: the same message can come with different sets of signatures. If verification or
  handling fails, revert and record nothing, so the message can be submitted again. *Why:* anyone
  can submit a signed message, any number of times.
- **H6. Decodes the payload in the format agreed with the L2 sender.** This format is not fixed
  yet. Whatever it is, the payload should name its destination (a tag, the destination chain and
  the Hydration receiver or target), and the receiver should reject any other; which chain id
  to use is part of the open decision. *Why:* a Wormhole message is valid on every chain, and
  H5's record is per receiver.
- **H7. Trusts EEZ and the L2 contract as well as the guardians.** *Why:* "proven" means signed
  by the L2's registered attester key(s), and the owners who can upgrade the EEZ registry, or
  change the L2's rollup contract and its proof system, can change what counts as proven. The
  emitter proves which L2 contract published, not which L2 account asked it to: an L2 contract
  that publishes whatever any caller passes it lets anyone on the L2 send to Hydration. Trust
  only L2 contracts that control who may send and what they publish.

## 4. Relaying L2 → Hydration

Anyone can relay. The relayer pays gas on Hydration.

- **T1. Find the message** in the Ethereum core's `LogMessagePublished` events with `sender` = the
  emitter (the EEZ proxy); the event carries the sequence. It is normally in the Composer's post.
  A publish that an L2 contract makes while handling an Ethereum → L2 call is run by EEZ inside
  that Ethereum transaction instead. The sequence the L2 contract gets back from `publishMessage`
  is only the Composer's prediction until the post lands.
- **T2. Wait for the guardians' signatures, then fetch the signed message** by (2, emitter,
  sequence). With level 202, they sign after the Ethereum block is finalized.
- **T3. Submit it to the Hydration receiver with an ordinary Hydration transaction.** It needs no
  Composer. Retry "invalid guardian set" later (H1). *Why:* nothing on the EEZ side takes part
  in this hop, and the receiver's once-only record (H5) makes repeated submissions harmless.

## Open decisions

| Decision | Affects |
| --- | --- |
| The payload format for L2 → Hydration messages | H6, and every L2 sender |
| Who runs the two relayers | R1–R6, T1–T3 |
| Who may change the Hydration receiver's trusted emitters | H3, H7 |
| How Hydration sender addresses reach the L2 app owners | S4 |
| The mainnet `L1Inbox` deployment with the real Wormhole core, and the inbox's L2 proxy (R6) | S1, R2 |
