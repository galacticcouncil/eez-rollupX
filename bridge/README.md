# Hydration → L2 messages

Contracts that deliver messages from Hydration to contracts on our EEZ L2. The other way, an L2
contract can publish a Wormhole message on Ethereum: see
[From the L2 to Wormhole](#from-the-l2-to-wormhole). Nothing on Hydration receives those yet.
[HYDRATION_SIDE.md](HYDRATION_SIDE.md) lists what the Hydration side needs for both directions.
[GOVERNANCE.md](GOVERNANCE.md) explains the two contracts that connect Hydration OpenGov to the
rollup's governance.
Where there is no Wormhole, a stand-in core takes the real one's place; see
[Plugging in the real Wormhole](#plugging-in-the-real-wormhole).

## The route

A Hydration message goes Hydration → Ethereum → L2. Each hop uses a different mechanism.

```
  HYDRATION
    Hydration contract   publishes the message
        |
        |   Wormhole leg (already live, not ours)
        |   - Wormhole guardians sign every message
        |
  ETHEREUM (L1)
    Wormhole core        checks the guardians' signatures
    L1Inbox              a relayer hands it the signed message
        |
        |   EEZ leg (built in this project)
        |   - an L1 contract calls an L2 contract through an EEZ proxy
        |   - the Composer and proofs make both sides happen together
        |   - no guardians
        |
  OUR L2
    L2 apps              receive Hydration messages
```

## How a message works

A Hydration contract sends a message to a contract on the L2. No tokens move.

```
  Hydration contract
      |  1. publishes a Wormhole message:
      |     (TAG, L2 chain id, L2 target, data)
      v
  Wormhole guardians
      |  2. sign it once Hydration has finalized it
      v
  Relayer (anyone, through the Composer's L1 front)
      |  3. relayMessage(signed message)
      v
  L1Inbox (Ethereum)
      |  4. checks the signatures with the real Wormhole
      |     contract, and that the message is from Hydration,
      |     finalized and for our L2
      |  5. calls onHydrationMessage(id, sender, data) on
      |     the target through the EEZ proxy
      v
  L2 app (L2)
      |  6. records `id`, refusing one it has seen before
      |  7. checks `sender`, handles `data`
      |  8. returns DELIVERED (the delivery receipt)
      v
  L1Inbox
         9. gets DELIVERED back
```

- **`sender` is the Hydration contract that published the message** (Wormhole's 32-byte emitter
  address). The inbox passes on messages from any Hydration contract, so each L2 app checks
  `sender` itself.
- **The L2 app's record is the proof of delivery.** `delivered(id)` on the L2 app turns true only
  when the message really arrives. The L1 transaction and its `MessageRelayed` event are not proof:
  EEZ can hand an L1 caller a `DELIVERED` that was predicted for a call it never applied on L2
  (see rule 3). That is also why the inbox keeps no "already relayed" record of its own.
- **If the L2 app fails, the relay fails** and the message stays undelivered. Relaying the same
  signed message again later is the retry.
- **L2 → Ethereum needs nothing new.** An L2 contract calls an L1 contract through its EEZ proxy.
  That includes the Wormhole core: see [From the L2 to Wormhole](#from-the-l2-to-wormhole).

Sending on Hydration (the Wormhole core charges `messageFee()`):

```solidity
bytes memory payload = HydrationMessage.encode(l2ChainId, l2Target, data);
wormhole.publishMessage{value: wormhole.messageFee()}(
    nonce, payload, HydrationMessage.FINALIZED
);
```

Receiving on the L2:

```solidity
contract MyApp is HydrationMessageReceiver {
    // The Hydration contract allowed to send, as Wormhole's 32 bytes.
    bytes32 constant SENDER = bytes32(uint256(uint160(0x1234)));

    constructor(address eezL2, address l1Inbox)
        HydrationMessageReceiver(eezL2, l1Inbox)
    {}

    function _onHydrationMessage(
        bytes32 id,
        bytes32 sender,
        bytes calldata data
    ) internal override {
        require(sender == SENDER, "unknown sender");
        // handle data; reverting rejects the message
    }
}
```

## The rules for Hydration → L2 messages

Every bridge contract here follows them. The Wormhole core is not ours and returns its own value;
calls to it follow [From the L2 to Wormhole](#from-the-l2-to-wormhole) instead.

1. **Only accept calls from the inbox.** An L2 app accepts `onHydrationMessage` only from the EEZ
   proxy of `L1Inbox`, nothing else. Create that proxy on the L2 once, before the first message
   (`EEZL2.createCrossChainProxy(L1Inbox, 0)`; anyone can do it). The current Composer checks a
   relay by simulating the delivery with the proxy as the caller, and does not create a missing
   proxy in that simulation, so until the proxy exists every relay fails with `NotFromL1Inbox`.
2. **Return a delivery receipt on success.** Every function that receives a cross-chain call
   returns a fixed 32-byte value, `DeliveryReceipt.DELIVERED`.
3. **Require the receipt, never swallow a failure.** The sending side requires `DELIVERED` back and
   never wraps the call in try/catch. A call to a proxy that was never created "succeeds" with
   nothing returned, and a caught failure would let EEZ settle the transaction without delivering
   anything; both are rejected this way. `DeliveryReceipt.callAndCheck` does both.
   A receipt is still not proof of delivery. If a transaction makes a cross-chain call inside a
   frame that it reverts afterwards, EEZ treats the call as a lookup: it predicts the return and
   applies nothing on the far side. Another transaction later in the same L1 block can make the
   identical call and receive that predicted `DELIVERED`. So "done" records belong on the
   receiving side.
4. **Each message has an ID,** and the L2 app accepts each ID only once.

## From the L2 to Wormhole

An L2 contract can publish a Wormhole message on Ethereum without any bridge contract there. It
calls the Ethereum Wormhole core through the core's EEZ proxy on the L2, like any other L2 → Ethereum
call, and EEZ runs the call on Ethereum in the Composer's next post.

```
  L2 contract
      |  1. publishMessage(nonce, payload, 202) on the Wormhole core's
      |     EEZ proxy on the L2, sent through the Composer's L2 front
      v
  The L2 contract's EEZ proxy (Ethereum)
      |  2. EEZ has it make the same call on the real Wormhole core
      v
  Wormhole core (Ethereum)
         3. publishes the message with that proxy as the emitter;
            the guardians sign it once the Ethereum block is final
```

- **The emitter is the L2 contract's EEZ proxy on Ethereum,** not the L2 contract's own address.
  Get it with `computeCrossChainProxyAddress(<L2 contract>, <L2 rollup id>)` on the EEZ registry.
  Only EEZ can make that proxy call anything, and only for a proven call by that L2 contract, so a
  receiver that checks emitter chain 2 (Ethereum) and this address knows which L2 contract sent
  the message.
- **That rests on EEZ's own trust, on top of the guardians'.** "Proven" means signed by the L2's
  registered attester key(s). The owners who can upgrade the EEZ registry, or change the L2's
  `Rollup` contract and its proof system, can change what counts as proven. A receiver on
  Hydration trusts all of them. An EEZ upgrade can also change the proxy address an L2 contract
  gets, so check the emitter again after one.
- **The L2 contract gets the message's sequence number back.** It is the Composer's prediction.
  If the core returns anything else, EEZ skips that call on Ethereum: nothing is published, and
  the L2 state in which the contract saw the wrong number is not settled.
- **Use a typed call and never catch it.** A call to a proxy that does not exist returns nothing,
  and decoding the sequence then reverts.
- **Fee:** the core requires exactly `messageFee()`, which is 0 on Ethereum today, and the example
  sends none. If Wormhole sets a fee, sending fails until the L2 contract pays it.
- **Nothing on Hydration receives these messages yet.**

```solidity
import {IProxyRegistry} from "src/interfaces/IProxyRegistry.sol";
import {IWormholePublisher, WORMHOLE_FINALIZED} from "src/interfaces/IWormholePublisher.sol";

contract MyL2App {
    // The Ethereum Wormhole core's EEZ proxy on this L2.
    IWormholePublisher immutable WORMHOLE;

    constructor(address eezL2, address wormholeOnEthereum) {
        WORMHOLE = IWormholePublisher(
            IProxyRegistry(eezL2).getOrCreateCrossChainProxy(wormholeOnEthereum, 0)
        );
    }

    function send(bytes calldata payload) external returns (uint64 sequence) {
        return WORMHOLE.publishMessage(0, payload, WORMHOLE_FINALIZED);
    }
}
```

[`WormholeSender`](test/mocks/WormholeSender.sol) is this as a demo contract. On a test network
it publishes on the stand-in core; see [L2 → Wormhole](#l2--wormhole).

## Plugging in the real Wormhole

Each contract that uses Wormhole takes the core's address when it is deployed, and the deploy
scripts take it as an argument. On a chain without Wormhole,
[`TestWormholeCore`](test/mocks/TestWormholeCore.sol) stands in for it at one address: it checks
signed messages and publishes messages like the real core, but trusts a test guardian key instead
of the guardians, and nothing watches what it publishes. Moving to the real Wormhole
means passing the real core's address instead and getting signed messages from Wormhole.

| What takes a core | Test network | Real network |
|---|---|---|
| `L1Inbox` ([`DeployL1Inbox`](script/DeployL1Inbox.s.sol)) | `TestWormholeCore` on the L1, chain id 2 ([`DeployTestWormholeCore`](script/DeployTestWormholeCore.s.sol)) | Ethereum's core, `0x98f3c9e6E3fAce36bAAd05FE09d375Ef1464288B` |
| L2 senders ([`DeployWormholeSenderL2`](script/DeployWormholeSenderL2.s.sol), or the app's constructor) | The same stand-in on the L1 | Ethereum's core |
| Hydration contracts ([HYDRATION_SIDE.md](HYDRATION_SIDE.md)) | On a fresh Hydration dev chain, `TestWormholeCore` with chain id 73. A fork of Hydration mainnet keeps the real core (see below). Not run yet | Hydration's core, `0x3792a6d63c31941B2805181771795D9176fA82A1` |
| Signed messages | [`SignTestMessage`](script/SignTestMessage.s.sol) (Hydration → L2) and [`SignPublishedMessage`](script/SignPublishedMessage.s.sol) (L2 → Wormhole) sign as the test guardian | The guardians sign. Fetch the signed message by (chain, emitter, sequence), for example from Wormholescan: `https://api.wormholescan.io/api/v1/vaas/<chain>/<emitter as 32 bytes>/<sequence>` |

- **The scripts guard the switch on the chains they know.** [`WormholeCores`](script/WormholeCores.sol)
  lists the real cores of Ethereum mainnet and Hydration: `DeployTestWormholeCore` refuses those
  two chains, and `DeployL1Inbox` accepts only the real core there. Other chains with a real core,
  such as Ethereum testnets, are not listed. On any chain, `DeployL1Inbox` also requires an
  address that answers like a core (`chainId()`, `getCurrentGuardianSetIndex()`) and a rollup that
  is registered on the EEZ registry.
- **Hydration test networks.** A fork of Hydration mainnet keeps EVM chain id 222222 and the real
  core, so the stand-in is refused there; a test needs the real core's guardian set replaced in
  the fork's storage, and messages signed for that set's index. Also, `forge script` (Foundry
  1.7.1) cannot run against Hydration's EVM, whose blocks have no `prevrandao`; deploy there with
  `forge create` instead.
- **Each contract keeps its core for good** (no owner, no setter), so switching means deploying
  again. A new `L1Inbox` has a new EEZ proxy on the L2, which must be created once (rule 1), and
  each `HydrationMessageReceiver` takes the inbox's address in its constructor, so L2 apps are
  redeployed too. A new L2
  sender is a new emitter, so whatever trusts its emitter on Hydration must be updated.
- **Signatures do not carry over.** Messages signed by the test guardian fail on a real core, and
  the stand-in rejects the guardians' signatures. A message's id does not depend on who signed
  it: `SignPublishedMessage` builds the same body the guardians sign, which the fork tests check
  against a real Ethereum message.

## Contracts

| Contract | Chain | What it does |
|---|---|---|
| [`L1Inbox`](src/L1Inbox.sol) | Ethereum | Checks a signed Hydration message with the Wormhole contract and calls the L2 target |
| [`HydrationMessageReceiver`](src/HydrationMessageReceiver.sol) | L2 | Base for L2 apps: accepts calls only from the inbox's EEZ proxy, accepts each message once, returns `DELIVERED` |
| [`HydrationMessage`](src/HydrationMessage.sol) | Hydration, Ethereum | The message format: `(TAG, L2 chain id, target, data)` |
| [`DeliveryReceipt`](src/DeliveryReceipt.sol) | Ethereum, L2 | The `DELIVERED` receipt value and the one helper for cross-chain calls |
| [`GovernanceAdapter`](src/GovernanceAdapter.sol) | Ethereum | The L1 governance executor's authority: checks a signed Hydration OpenGov message and passes its `schedule` and `cancel` calls to the executor ([GOVERNANCE.md](GOVERNANCE.md)) |
| [`L2GovernanceExecutor`](src/L2GovernanceExecutor.sol) | L2 | Runs each operation the L1 governance executor sends it once, as the owner of the L2 contracts it governs |
| [`interfaces/`](src/interfaces) | – | The inbox and receiver interfaces, and the parts of Wormhole and EEZ the contracts and L2 senders use |

`L1Inbox`, `GovernanceAdapter` and `L2GovernanceExecutor` are deployed on their own.
`HydrationMessageReceiver` is a base contract: each L2 app
that receives Hydration messages inherits it. On test networks, `TestWormholeCore` in
[`test/mocks/`](test/mocks) stands in for the Wormhole core, next to the demo L2 contracts the
scripts deploy.

## Status

| Part | State |
|---|---|
| Hydration → L2 messages (`L1Inbox`, `HydrationMessageReceiver`) | Built, tested, including against the real Wormhole contract on a copy (fork) of Ethereum mainnet |
| Test-network deploy scripts ([below](#try-it-on-a-test-network)) | Run on a test network: three messages reached the demo app on the L2 (transactions and results in the [run record](../docs/audits/2026-12-14-hydration-bridge-lark/README.md)). That run used the one-step script [`DeployMessageInboxL1`](https://github.com/galacticcouncil/hydrationX/blob/d2aef973d2c11fdfb505415912b8af134b92bad2/bridge/script/DeployMessageInboxL1.s.sol). Step 2's proxy creation and `DeployL1Inbox` came after it and have only been simulated. Steps 1 and 6–10 ran in the [L2 → Wormhole run](../docs/audits/2026-12-14-l2-to-wormhole-lark/README.md), in the form they had then (the record lists the differences) |
| Relayer for Hydration messages | Next: picks up each signed message and calls `relayMessage` |
| L2 → Ethereum messages | Nothing to build: a plain EEZ call |
| L2 → Wormhole messages | Nothing to deploy where Wormhole exists. Tested against the real Wormhole core on a copy (fork) of Ethereum mainnet. Run on a test network with the stand-in core: one message published and signed as a test guardian ([run record](../docs/audits/2026-12-14-l2-to-wormhole-lark/README.md)). Nothing on Hydration receives them yet |
| Governance (`GovernanceAdapter`, `L2GovernanceExecutor`) | Built, with no tests in this repository. The deploy scripts ([below](#governance)) and the adapter's installation have run on local chains only, where one governance message signed as a test guardian scheduled an operation that then ran. `L2GovernanceExecutor` has no safe caller until the L1 executor can relay to it ([GOVERNANCE.md](GOVERNANCE.md#not-built-yet)) |

## Build and test

Run from the repository root, with Foundry 1.7.1.

```bash
forge build --root bridge
forge test --root bridge
```

- `test/unit/` – the receipt check on its own; the Wormhole publishing ABI, pinned to the real
  core's selectors and event topic; and `SignPublishedMessage` on a stand-in for Hydration's core
  (Wormhole chain 73).
- `test/integration/` – the message inbox, publishing to Wormhole from the L2, and the EEZ proxy
  rules through the real EEZ contracts, with both chains in one EVM and the test standing in for
  the Composer and prover. Messages there are signed by test guardians and checked, or published,
  by stand-in Wormhole contracts. The Wormhole tests run on `TestWormholeCore`, and the fork
  suite runs them again on the real core.
- `test/fork/` – the same against the real Wormhole contract on a copy of Ethereum mainnet: a real
  Hydration message passes its signature check, a tampered or test-signed one fails, a full relay
  reaches the L2 app, an L2 contract publishes a message through the real core, and
  `SignPublishedMessage` rebuilds the exact body the guardians signed for a real Ethereum message.
  These tests are skipped unless `ETH_RPC_URL` points to an Ethereum mainnet RPC that serves logs:

  ```bash
  ETH_RPC_URL=<mainnet RPC> forge test --root bridge --match-path 'test/fork/*'
  ```

## Try it on a test network

These steps rehearse the mainnet flow on a test network. On mainnet the same scripts and calls
run against Ethereum's Wormhole core, and the guardians sign the messages. On a test network the
stand-in core takes the real core's place, and a test key signs in the guardians' place. The
contracts, the calls through the Composer's fronts, the relay and the checks are the same.

| Step | Test network | Mainnet |
|---|---|---|
| 1 | Deploy the stand-in core for Wormhole chain 2 | Skip it: `WORMHOLE` is Ethereum's core, `0x98f3c9e6E3fAce36bAAd05FE09d375Ef1464288B` |
| 1b, 2 | Deploy the inbox, the demo app and the inbox's L2 proxy | The same on the real core, with your own app in place of the demo |
| 3 | `SignTestMessage` makes a message from a made-up Hydration sender and signs it with the test key | A Hydration contract publishes the message on Hydration's core ([How a message works](#how-a-message-works)). Once Hydration has finalized it, the guardians sign it: fetch it by (73, the contract, its sequence), as below |
| 4, 5 | Relay the message through the L1 front, then check the app on the L2 | The same; relaying is a relayer's job |
| 6–9 | Deploy the demo sender, publish through the L2 front and follow it until it is posted | The same on the real core, with your own L2 contract in place of the demo |
| 10 | `SignPublishedMessage` signs the published message with the test key | Once Ethereum has finalized the post's block, the guardians sign it: fetch it by (2, `EMITTER`, `SEQUENCE`), as below. Its id is the one step 10 prints |
| 11, 12 | Deploy the governance adapter and rotate the governance executor's authority to it | The same on Ethereum's core. For an executor not yet deployed, deploy the adapter first and pass it to the executor ([Deployment order](GOVERNANCE.md#deployment-order)) |
| 13 | Deploy the L2 governance executor and the L1 executor's L2 proxy | The same |

On mainnet, fetch a signed message from Wormholescan's public API as hex, for example for step 10.
It sets `VAA` only once Wormholescan has the signed message:

```bash
VAA_B64=$(curl -fsS "https://api.wormholescan.io/api/v1/vaas/2/$(cast to-uint256 $EMITTER | cut -c3-)/$SEQUENCE" \
  | jq -er .data.vaa) && [ -n "$VAA_B64" ] \
  && export VAA=0x$(printf '%s' "$VAA_B64" | base64 -d | od -An -v -tx1 | tr -d ' \n')
```

A test network cannot show the guardians signing, anything on Hydration, or a Wormhole fee
(Ethereum's is 0, as on the stand-in). A test-signed message fails on a real core with
`InvalidMessage`, and anyone with the test key can sign messages the stand-in accepts, so use the
stand-in and the inbox on it for tests only. `DeployTestWormholeCore` refuses Ethereum mainnet and
Hydration, which have real cores, and `DeployL1Inbox` accepts only the real core there.

The scripts in [`script/`](script) take every address and URL as an argument. Each one prints its
results as `NAME=value` lines; copy them into your shell before the next step.

The relay is an L1 → L2 call, so it must go through the Composer's L1 front. A front passes
contract creations and ordinary transactions on to its chain, so deploys and reads can use the
same URLs. The commands assume the Composer charges no cross-chain fees. Where it does
([fee configuration](../docs/configurable-settlement-policy.md#cross-chain-fee-configuration)),
quote the relay in step 4 and the send in step 8 with `eez_quoteFee` on the same front and sign
them with the quoted fee fields, or the front refuses them. Run the commands from `bridge/`:

```bash
export L1_FRONT=<the Composer's L1 front>
export L2_FRONT=<the Composer's L2 front>
export EEZ_L1=<EEZ registry on L1> EEZ_L2=<EEZL2 on the L2>
# The inbox keeps both ids for good, so read them from the L2 it serves.
export L2_CHAIN_ID=$(cast chain-id --rpc-url $L2_FRONT)
export L2_ROLLUP_ID=$(cast call --rpc-url $L2_FRONT $EEZ_L2 "ROLLUP_ID()(uint64)")
export PK=<the deployer's key>; export ME=$(cast wallet address --private-key $PK)
export TEST_GUARDIAN_KEY=$(cast keccak "<any test phrase>")
export TEST_GUARDIAN=$(cast wallet address --private-key $TEST_GUARDIAN_KEY)
```

```bash
# 1. L1: the stand-in Wormhole core, for Wormhole chain 2. Prints TEST_WORMHOLE_CORE.
forge script script/DeployTestWormholeCore.s.sol \
  --sig "run(uint16,address)" 2 $TEST_GUARDIAN \
  --rpc-url $L1_FRONT --broadcast --slow --private-key $PK
export WORMHOLE=$TEST_WORMHOLE_CORE

# 1b. L1: the inbox on that core. Prints L1_INBOX.
forge script script/DeployL1Inbox.s.sol \
  --sig "run(address,address,uint64,uint256)" $WORMHOLE $EEZ_L1 $L2_ROLLUP_ID $L2_CHAIN_ID \
  --rpc-url $L1_FRONT --broadcast --slow --private-key $PK

# 2. L2: a demo app that records each message, and the inbox's L2 proxy if it is missing
#    (see rule 1). Prints DEMO_RECEIVER, L1_INBOX_PROXY_ON_L2.
forge script script/DeployMessageReceiverL2.s.sol \
  --sig "run(address,address)" $EEZ_L2 $L1_INBOX \
  --rpc-url $L2_FRONT --broadcast --slow --private-key $PK

# 3. Sign a message from a made-up Hydration sender. Sends nothing. Prints VAA, MESSAGE_ID.
#    Use a new sequence number for each message.
forge script script/SignTestMessage.s.sol \
  --sig "run(address,uint256,bytes32,uint64,bytes)" \
  $DEMO_RECEIVER $L2_CHAIN_ID $(cast to-uint256 0xa11c) 1 $(cast from-utf8 hello)

# 4. Relay it through the L1 front (this is the relayer's job). The estimate returns the gas
#    to use, or the reason the relay would fail (decode it with `cast decode-error`).
cast estimate --rpc-url $L1_FRONT --from $ME $L1_INBOX "relayMessage(bytes)" $VAA
cast send --async --rpc-url $L1_FRONT --private-key $PK --gas-limit <estimate plus a margin> \
  $L1_INBOX "relayMessage(bytes)" $VAA

# 5. Follow the relay until the Composer posts it, then check on the L2: true once the app has
#    the message. It is done only when the second read, at the L2's finalized block, is true.
cast rpc --rpc-url $L1_FRONT eez_getCrossChainTransaction <tx hash>
cast call --rpc-url $L2_FRONT $DEMO_RECEIVER "delivered(bytes32)(bool)" $MESSAGE_ID
cast call --rpc-url $L2_FRONT --block finalized $DEMO_RECEIVER "delivered(bytes32)(bool)" $MESSAGE_ID
```

To test a retry, first make the app refuse with
`cast send --rpc-url $L2_FRONT --private-key $PK $DEMO_RECEIVER "setRefusing(bool)" true`. The
relay then fails. Switch it back to `false` and relay the same message again. Relaying a message
that was already delivered fails with `AlreadyDelivered`.

If the relay estimate fails with `NotFromL1Inbox()`, the inbox's L2 proxy is missing. Create it
with
`cast send --rpc-url $L2_FRONT --private-key $PK $EEZ_L2 "getOrCreateCrossChainProxy(address,uint64)" $L1_INBOX 0`.

### L2 → Wormhole

With the variables above and the core from step 1. The send is an L2 → L1 call, so it goes
through the Composer's L2 front.

```bash
# 6. L2: the demo sender. Prints WORMHOLE_SENDER, WORMHOLE_PROXY_ON_L2. The script cannot see the
#    L1, so first check that WORMHOLE is a core there: the call returns 2.
cast call --rpc-url $L1_FRONT $WORMHOLE "chainId()(uint16)"
forge script script/DeployWormholeSenderL2.s.sol \
  --sig "run(address,address)" $EEZ_L2 $WORMHOLE \
  --rpc-url $L2_FRONT --broadcast --slow --private-key $PK

# 7. Its emitter on the L1, and the sequence its next message gets.
export EMITTER=$(cast call --rpc-url $L1_FRONT $EEZ_L1 \
  "computeCrossChainProxyAddress(address,uint64)(address)" $WORMHOLE_SENDER $L2_ROLLUP_ID)
export SEQUENCE=$(cast call --rpc-url $L1_FRONT $WORMHOLE "nextSequence(address)(uint64)" $EMITTER)

# 8. Publish through the L2 front.
cast estimate --rpc-url $L2_FRONT --from $ME $WORMHOLE_SENDER "send(uint32,bytes)" 0 $(cast from-utf8 hello)
cast send --async --rpc-url $L2_FRONT --private-key $PK --gas-limit <estimate plus a margin> \
  $WORMHOLE_SENDER "send(uint32,bytes)" 0 $(cast from-utf8 hello)

# 9. Follow it until the Composer reports `lifecycle` `terminal` and `ownership.reason`
#    `Committed`. The core's event is in the post's L1 block, `ownership.canonical.number`.
#    (Before that, `transactions.l1` is only the proposed post and can change.)
cast rpc --rpc-url $L2_FRONT eez_getCrossChainTransaction <tx hash>
export L1_BLOCK=<ownership.canonical.number>

# 10. Sign the message as the test guardian, in the guardians' place. Sends nothing.
#     Prints VAA, MESSAGE_ID and VALID_ON_CORE (true when the stand-in accepts the signature).
forge script script/SignPublishedMessage.s.sol \
  --sig "run(address,uint256,address,uint64)" $WORMHOLE $L1_BLOCK $EMITTER $SEQUENCE \
  --rpc-url $L1_FRONT
```

The signed message is what a relayer would hand to the Hydration side. With the real core,
skip step 10 and fetch the guardians' signed message by (2, `EMITTER`, `SEQUENCE`) instead, as
[above](#try-it-on-a-test-network).

### Governance

[GOVERNANCE.md](GOVERNANCE.md) explains the two contracts. Where the L1 governance executor
already exists, the adapter is installed by rotating the executor's authority to it: the current
authority schedules the rotation, and it runs after the executor's delay unless the committee
executes it earlier. With the variables above and the core from step 1:

```bash
# Once governance is installed, its executor owns the rollup manager.
export MANAGER=$(cast rpc --rpc-url $L1_FRONT eez_composerInfo | jq -r .eezContracts.eezRollupManagerAddress)
export EXECUTOR=$(cast call --rpc-url $L1_FRONT $MANAGER "owner()(address)")
export DISPATCHER=0x00302167F9597b9d90Bd342311c5c4be39BF0Fa0   # Hydration's GovernanceDispatcher

# 11. L1: the adapter for that executor. Prints GOVERNANCE_ADAPTER, ADAPTER_SOURCE_DOMAIN,
#     AUTHORITY_REGISTRY and ROTATE_AUTHORITY_DATA.
forge script script/DeployGovernanceAdapter.s.sol \
  --sig "run(address,address,address)" $WORMHOLE $DISPATCHER $EXECUTOR \
  --rpc-url $L1_FRONT --broadcast --slow --private-key $PK

# 12. Install it with the rotation commands in GOVERNANCE.md, "Deployment order", using
#     L1_RPC=$L1_FRONT and the executor's current authority's key as AUTHORITY_KEY.

# 13. L2: the L2 executor, and the L1 executor's L2 proxy if it is missing. Prints
#     L2_GOVERNANCE_EXECUTOR, L1_EXECUTOR_PROXY_ON_L2. The script cannot see the L1, so first
#     check that EXECUTOR is the governance executor there: the call returns its registry.
cast call --rpc-url $L1_FRONT $EXECUTOR "AUTHORITY_REGISTRY()(address)"
forge script script/DeployL2GovernanceExecutor.s.sol \
  --sig "run(address,address)" $EEZ_L2 $EXECUTOR \
  --rpc-url $L2_FRONT --broadcast --slow --private-key $PK
```

No script here signs a governance message, so a test network cannot yet send one to the adapter.
Nothing can deliver to the L2 executor yet either: the L1 executor has no way to relay to it
([GOVERNANCE.md](GOVERNANCE.md#not-built-yet)).
