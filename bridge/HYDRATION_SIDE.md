# What the Hydration side needs

Status: draft, 2026-12-14. For whoever builds the Hydration contracts and the relayer. The EEZ
side is described in [README.md](README.md); this file lists what the other side has to do and
why. Requirements are numbered so they can be referred to; none is accepted yet.

| Direction | Our side (EEZ) | Needed on the other side |
| --- | --- | --- |
| Hydration → L2 | Built: `L1Inbox` on Ethereum, `HydrationMessageReceiver` on the L2 | A sender contract on Hydration ([S1–S5](#1-sending-from-hydration)) and a relayer that hands each signed message to `L1Inbox` ([R1–R6](#2-relaying-hydration--l2)) |
| L2 → Hydration | Nothing to deploy: an L2 contract publishes through the Ethereum Wormhole core via EEZ | A receiver contract on Hydration ([H1–H7](#3-receiving-on-hydration)) and a relayer that brings each signed message to it ([T1–T3](#4-relaying-l2--hydration)) |

## Fixed values

| Value | |
| --- | --- |
| Wormhole chain ids | Hydration 73, Ethereum 2 |
| Wormhole core on Hydration (EVM chain 222222) | `0x3792a6d63c31941B2805181771795D9176fA82A1`. Fee 0 and guardian set 7 when checked on 2026-12-14 |
| Wormhole core on Ethereum | `0x98f3c9e6E3fAce36bAAd05FE09d375Ef1464288B`. Fee 0 and guardian set 7 when checked on 2026-12-14 |
| Finalized consistency level | 202 |
| Message tag, Hydration → L2 | `keccak256("eez.hydration.l2-message.v0")` ([`HydrationMessage.TAG`](src/HydrationMessage.sol)) |
| `L1Inbox`, EEZ registry on Ethereum, L2 chain id and rollup id | Set per deployment; there is no mainnet deployment yet |

## 1. Sending from Hydration

A Hydration contract sends a message to an L2 contract by publishing it on Hydration's Wormhole
core:

```solidity
bytes memory payload = abi.encode(TAG, l2ChainId, l2Target, data); // = HydrationMessage.encode
wormhole.publishMessage{value: wormhole.messageFee()}(nonce, payload, 202);
```

- **S1. The payload is exactly `abi.encode(TAG, l2ChainId, l2Target, data)`.** `l2ChainId` is the
  L2's EVM chain id and `l2Target` an L2 contract that implements `IHydrationMessageReceiver`.
  *Why:* `L1Inbox` rejects any other payload, and the chain id stops a message meant for one L2
  from being relayed into another, since a Wormhole message is valid on every chain.
- **S2. The consistency level is 202 (finalized).** *Why:* `L1Inbox` rejects every other level.
  The guardians then sign only after Hydration has finalized the block, so a reorg on Hydration
  cannot undo a message the L2 already acted on.
- **S3. Pay exactly `messageFee()`.** *Why:* the core rejects any other amount. It is 0 today.
- **S4. The sending contract's address is the sender the L2 app sees.** It arrives as Wormhole's
  32-byte emitter address, the 20-byte address left-padded with zeros. Deploy the sender once and
  give its address to the L2 app owners. *Why:* `L1Inbox` passes on messages from any Hydration
  contract, so each L2 app accepts only the senders it knows.
- **S5. Publish each message once; never publish again to retry.** *Why:* each publish gets a new
  sequence number and so a new message id, so the L2 app would accept the copy as a second
  message. A retry is a new relay of the same signed message (R5).

## 2. Relaying Hydration → L2

Anyone can relay. The relayer pays gas on Ethereum.

- **R1. Wait for the guardians' signatures, then fetch the signed message** by (emitter chain 73,
  emitter, sequence), from a guardian spy or a Wormhole API. *Why:* with level 202 the guardians
  sign only after Hydration finalizes the block.
- **R2. Send `L1Inbox.relayMessage(vaa)` through the Composer's L1 front, not through an ordinary
  Ethereum RPC.** *Why:* the relay is an Ethereum → L2 call. Only the Composer can include it in
  a post with the matching L2 delivery. Sent past it, the call reverts because no post carries an
  entry for it (`ExecutionNotInCurrentBlock` in a block without a post for the L2).
- **R3. Estimate first and read the result.** Retry later if the front answers -32000
  `settlement_reconciliation_pending`. Treat these reverts as final:
  - `InvalidMessage`, `WrongSourceChain`, `NotFinalized`, `NotAnL2Message` and `WrongDestination`:
    the message is not one for this inbox;
  - `MissingDeliveryReceipt`: the target is not a receiver;
  - `AlreadyDelivered`: the message is already done.

  `NotFromL1Inbox` usually means the setup step in R6 is missing. Any other revert comes from the L2 app
  refusing the message; retrying later is up to the app.
- **R4. "Done" means `delivered(id)` is true on the L2 app.** `id` is the signed message's hash,
  `keccak256(keccak256(body))`. *Why:* the receipt on Ethereum and the `MessageRelayed` event do
  not prove delivery. EEZ can return a predicted `DELIVERED` for a call it never applied on the L2
  ([README.md](README.md), rule 3). `eez_getCrossChainTransaction` on the front shows when the
  relay has settled.
- **R5. To retry, relay the same signed message again.** *Why:* a failed relay changes nothing,
  and the L2 app accepts each id once, so a duplicate relay fails with `AlreadyDelivered`
  instead of delivering twice.
- **R6. Setup, once per L2: create `L1Inbox`'s EEZ proxy on the L2,** with
  `EEZL2.createCrossChainProxy(L1Inbox, 0)` (anyone can call it). *Why:* the current Composer does
  not create that proxy when it simulates the delivery, so every relay fails with `NotFromL1Inbox`
  until it exists.

## 3. Receiving on Hydration

An L2 contract publishes through the Ethereum Wormhole core via EEZ ([README.md](README.md),
"From the L2 to Wormhole"). The message's emitter is that L2 contract's EEZ proxy on Ethereum, and
the payload is whatever the L2 contract chose. A receiver contract on Hydration, given a signed
message:

- **H1. Verifies it with Hydration's Wormhole core (`parseAndVerifyVM`) and requires `valid`.**
- **H2. Requires emitter chain 2 (Ethereum).**
- **H3. Requires the emitter to be the expected L2 contract's EEZ proxy on Ethereum, not the L2
  contract's own address.** Get the address with
  `computeCrossChainProxyAddress(<L2 contract>, <L2 rollup id>)` on the EEZ registry on Ethereum,
  and store it in the receiver's configuration. *Why:* only EEZ can make that proxy call anything,
  and only for a proven call by that L2 contract, so the emitter identifies the sender. An EEZ
  upgrade can change the proxy address, so check it again after one.
- **H4. Requires consistency level 202.** *Why:* the guardians then sign only after the Ethereum
  block with the Composer's post is final, so a reorg on Ethereum cannot remove a message that
  Hydration has already acted on.
- **H5. Records each message's hash and rejects repeats.** *Why:* anyone can submit a signed
  message, any number of times.
- **H6. Decodes the payload in the format agreed with the L2 sender.** This format is not fixed
  yet. If one receiver serves several L2 contracts or Hydration targets, put a tag and the target
  in the payload, as `HydrationMessage` does for the other direction.
- **H7. Trusts EEZ as well as the guardians.** *Why:* "proven" means signed by the L2's
  registered attester key(s), and the owners who can upgrade the EEZ registry, or change the L2's
  rollup contract and its proof system, can change what counts as proven.

## 4. Relaying L2 → Hydration

Anyone can relay. The relayer pays gas on Hydration.

- **T1. Find the message.** The Composer's post on Ethereum contains the core's
  `LogMessagePublished` event: `sender` is the emitter (the EEZ proxy), and it carries the
  sequence. The L2 contract also gets the sequence back from `publishMessage`.
- **T2. Wait for the guardians' signatures, then fetch the signed message** by (2, emitter,
  sequence). With level 202, they sign after the Ethereum block is finalized.
- **T3. Submit it to the Hydration receiver with an ordinary Hydration transaction.** It needs no
  Composer. *Why:* nothing on the EEZ side takes part in this hop, and the receiver's once-only
  record (H5) makes repeated submissions harmless.

## Open decisions

| Decision | Affects |
| --- | --- |
| The payload format for L2 → Hydration messages | H6, and every L2 sender |
| Who runs the two relayers | R1–R6, T1–T3 |
| The mainnet `L1Inbox` deployment with the real Wormhole core, and the inbox's L2 proxy (R6) | S1, R2 |
