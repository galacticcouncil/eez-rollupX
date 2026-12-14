# Hydration → L2 messages

Contracts that deliver messages from Hydration to contracts on our EEZ L2. The other way, an L2
contract can publish a Wormhole message on Ethereum: see
[From the L2 to Wormhole](#from-the-l2-to-wormhole). Nothing on Hydration receives those yet.
[HYDRATION_SIDE.md](HYDRATION_SIDE.md) lists what the Hydration side needs for both directions.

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

[`WormholeSender`](test/mocks/WormholeSender.sol) is this as a demo contract.

## Contracts

| Contract | Chain | What it does |
|---|---|---|
| [`L1Inbox`](src/L1Inbox.sol) | Ethereum | Checks a signed Hydration message with the Wormhole contract and calls the L2 target |
| [`HydrationMessageReceiver`](src/HydrationMessageReceiver.sol) | L2 | Base for L2 apps: accepts calls only from the inbox's EEZ proxy, accepts each message once, returns `DELIVERED` |
| [`HydrationMessage`](src/HydrationMessage.sol) | Hydration, Ethereum | The message format: `(TAG, L2 chain id, target, data)` |
| [`DeliveryReceipt`](src/DeliveryReceipt.sol) | Ethereum, L2 | The `DELIVERED` receipt value and the one helper for cross-chain calls |
| [`interfaces/`](src/interfaces) | – | The inbox and receiver interfaces, and the parts of Wormhole and EEZ the contracts and L2 senders use |

Only `L1Inbox` is deployed on its own. `HydrationMessageReceiver` is a base contract: each L2 app
that receives Hydration messages inherits it.

## Status

| Part | State |
|---|---|
| Hydration → L2 messages (`L1Inbox`, `HydrationMessageReceiver`) | Built, tested, including against the real Wormhole contract on a copy (fork) of Ethereum mainnet |
| Test-network deploy scripts ([below](#try-it-on-a-test-network)) | Run on a test network: three messages reached the demo app on the L2 (transactions and results in the [run record](../docs/audits/2026-12-14-hydration-bridge-lark/README.md)). Step 2's proxy creation was added after that run (the proxy was created by hand there) and has only been simulated |
| Relayer for Hydration messages | Next: picks up each signed message and calls `relayMessage` |
| L2 → Ethereum messages | Nothing to build: a plain EEZ call |
| L2 → Wormhole messages | Nothing to deploy. Tested against the real Wormhole core on a copy (fork) of Ethereum mainnet. Not run on a test network, which has no Wormhole. Nothing on Hydration receives them yet |

## Build and test

Run from the repository root, with Foundry 1.7.1.

```bash
forge build --root bridge
forge test --root bridge
```

- `test/unit/` – the receipt check on its own.
- `test/integration/` – the message inbox, publishing to Wormhole from the L2, and the EEZ proxy
  rules through the real EEZ contracts, with both chains in one EVM and the test standing in for
  the Composer and prover. Messages there are signed by test guardians and checked, or published,
  by stand-in Wormhole contracts.
- `test/fork/` – the same against the real Wormhole contract on a copy of Ethereum mainnet: a real
  Hydration message passes its signature check, a tampered or test-signed one fails, a full relay
  reaches the L2 app, and an L2 contract publishes a message through the real core. These tests
  are skipped unless `ETH_RPC_URL` points to an Ethereum mainnet RPC:

  ```bash
  ETH_RPC_URL=<mainnet RPC> forge test --root bridge --match-path 'test/fork/*'
  ```

## Try it on a test network

The scripts in [`script/`](script) deploy the contracts on a test network. Each one prints its
results as `NAME=value` lines; copy them into your shell before the next step. They take every
address and URL as an argument.

There is no Wormhole on a test network. `DeployMessageInboxL1` therefore deploys a stand-in
Wormhole contract with a single test guardian, and refuses Ethereum mainnet. `SignTestMessage`
signs messages as that guardian. Anyone with the test guardian key can sign messages this inbox
accepts, so use that inbox for tests only.

The relay is an L1 → L2 call, so it must go through the Composer's L1 front. A front passes
contract creations and ordinary transactions on to its chain, so deploys and reads can use the
same URLs. Run the commands from `bridge/`:

```bash
export L1_FRONT=<the Composer's L1 front>
export L2_FRONT=<the Composer's L2 front>
export EEZ_L1=<EEZ registry on L1> EEZ_L2=<EEZL2 on the L2>
export L2_ROLLUP_ID=<the L2's rollup id> L2_CHAIN_ID=<the L2's chain id>
export PK=<the deployer's key>; export ME=$(cast wallet address --private-key $PK)
export TEST_GUARDIAN_KEY=$(cast keccak "<any test phrase>")
export TEST_GUARDIAN=$(cast wallet address --private-key $TEST_GUARDIAN_KEY)
```

```bash
# 1. L1: the stand-in Wormhole contract and the inbox. Prints TEST_WORMHOLE, L1_INBOX.
forge script script/DeployMessageInboxL1.s.sol \
  --sig "run(address,uint64,uint256,address)" $EEZ_L1 $L2_ROLLUP_ID $L2_CHAIN_ID $TEST_GUARDIAN \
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
#    the message.
cast rpc --rpc-url $L1_FRONT eez_getCrossChainTransaction <tx hash>
cast call --rpc-url $L2_FRONT $DEMO_RECEIVER "delivered(bytes32)(bool)" $MESSAGE_ID
```

To test a retry, first make the app refuse with
`cast send --rpc-url $L2_FRONT --private-key $PK $DEMO_RECEIVER "setRefusing(bool)" true`. The
relay then fails. Switch it back to `false` and relay the same message again. Relaying a message
that was already delivered fails with `AlreadyDelivered`.

If the relay estimate fails with `NotFromL1Inbox()`, the inbox's L2 proxy is missing. Create it
with
`cast send --rpc-url $L2_FRONT --private-key $PK $EEZ_L2 "getOrCreateCrossChainProxy(address,uint64)" $L1_INBOX 0`.
