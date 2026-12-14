# Hydration → L2 messages on the Lark test network

| Field | Value |
| --- | --- |
| Date and status | 2026-12-14 (UTC). Completed: three test messages went from Ethereum to an L2 app, and one call went from the L2 to Ethereum. Open items are listed at the end. |
| Scope | Deploy `L1Inbox` and a demo L2 app on the Lark staging network, relay three messages, and make one L2 → Ethereum call. The L2 → Ethereum direction uses no bridge contract (it is a plain EEZ call), so one call was enough to show that the path works; the three messages exercise the bridge contracts. Not covered: real Wormhole guardians (a stand-in contract with one test guardian checked the messages), anything on Hydration, a relayer (the relays were sent by hand), and publishing from the L2 to Wormhole (tested only on a mainnet fork, see [`bridge/README.md`](../../../bridge/README.md)). |
| Source | `galacticcouncil/eez-rollupX`, branch `hydration-bridge` at `8fc7a73a77d9acb2e5f30bc6bc65efd7e819e2c0`, with the `bridge/` directory not yet committed. The SHA-256 of the files compiled into `TestWormhole`, `L1Inbox` and `RecordingReceiver`, and of the scripts that ran, are under [Evidence inventory](#evidence-inventory). The compiled files are unchanged in the commit that adds this record. `Value` is `contracts/src/Value.sol` at that commit, built with `contracts/foundry.toml`. |
| Protocol | `eez-core-protocol` at `84a5b5207880f192a6a5896cbfe0bac5249db47f` |
| Executables | Foundry 1.7.1 (commit `4072e48705af9d93e3c0f6e29e93b5e9a40caed8`); solc 0.8.34+commit.80d5c536, optimizer runs 1 and `via_ir` (set in [`bridge/foundry.toml`](../../../bridge/foundry.toml) and `contracts/foundry.toml`), EVM `osaka` (the default, not set in either file) |
| Environment | Lark staging network. Ethereum side (L1): chain 686868. L2: chain 696969, EEZ rollup id 1. Composer fronts `https://rpc-l1.eez.lark.hydration.cloud/` and `https://rpc.eez.lark.hydration.cloud/`; explorers `https://explorer-l1.eez.lark.hydration.cloud` and `https://explorer.eez.lark.hydration.cloud`. Every transaction we sent came from the shared test wallet 0, `0xf39F…2266` (public Anvil account 0). |
| Related records | [`bridge/README.md`](../../../bridge/README.md): design, rules, and the test-network steps (“Try it on a test network”); [`bridge/HYDRATION_SIDE.md`](../../../bridge/HYDRATION_SIDE.md): what the Hydration side needs; the later [L2 → Wormhole run on Lark](../2026-12-14-l2-to-wormhole-lark/README.md), with a stand-in Wormhole core |

## Findings

- **Three messages reached the L2 app, each once.** The stand-in's test guardian signed each
  message in the Hydration format, and wallet 0 relayed it to `L1Inbox` through the Composer's L1
  front. The demo app reports `received() = 3` and `delivered(id) = true` for all three ids. For
  each message, the relay on Ethereum and the delivery on the L2 carry the same cross-chain call
  hash, and the L2 call returned the `DELIVERED` receipt (`0xc71c8bcc…ecff`).
- **One L2 → Ethereum call ran on Ethereum.** Wallet 0 called `setValue(2026)` on the L2 proxy of
  the `Value` contract on Ethereum. The Composer's post ran it there: `Value.value()` is 2026, and
  the `ValueSet` event names wallet 0's EEZ proxy on Ethereum as the caller. `Value` is not part
  of the bridge: it is the repository's existing cross-chain smoke-test contract, deployed on the
  L1 only as a target for this call, because its event shows which address the call arrived from.
- **Everything settled.** The Composer reports all four cross-chain transactions as `terminal`,
  `Committed`, and the L2's `finalized` block (682806 when read) is past the last L2 transaction
  here (678306).
- **The inbox's proxy on the L2 had to be created by hand before the first relay.** The first relay's
  estimate failed with `NotFromL1Inbox()` (`0x4780c483`). The Composer simulates the L2 delivery
  with the inbox's proxy address as the caller, but does not create that proxy in the simulation,
  so the app's caller check failed. The real delivery on the L2 would create it
  (`EEZL2._processIncomingCalls`); only the simulation skips it. Creating the proxy with
  `EEZL2.createCrossChainProxy(L1Inbox, 0)` (transaction 4) fixed it. The cause was read from the
  Composer source at the commit above (`InboundL2TargetSession::execute` in
  `crates/eez-composer/src/local/slot.rs`). The revision Lark runs was not identified: its fronts
  do not answer `web3_clientVersion`. On Ethereum the caller's proxy needed no step: EEZ created
  wallet 0's proxy itself during the L2 → Ethereum post. The demo app's proxy on Ethereum was
  created by `L1Inbox`'s own `getOrCreateCrossChainProxy` call during the first relay.
- **One estimate needed a retry.** An estimate returned the retryable error
  `settlement_reconciliation_pending` (-32000); the second try succeeded.

Limits of this run:

- The stand-in Wormhole contract accepts one test guardian's signature, so anyone with that key
  can sign messages the Lark inbox accepts. The check against the real guardians was tested only on
  a mainnet fork.
- A relay's receipt on Ethereum and its `MessageRelayed` event do not prove delivery
  (`bridge/README.md`, rule 3). The app's `delivered(id)` on the L2 does, and it was read for all
  three ids.
- `DeployMessageReceiverL2` now also creates the inbox's L2 proxy. That step was added after this
  run and has only been simulated.

## Contracts and accounts

| Name | Chain | Address |
| --- | --- | --- |
| Stand-in Wormhole (`TestWormhole`, one test guardian `0xA822…095f`) | L1 | [`0x5FbDB2315678afecb367f032d93F642f64180aa3`](https://explorer-l1.eez.lark.hydration.cloud/address/0x5FbDB2315678afecb367f032d93F642f64180aa3) |
| `L1Inbox` | L1 | [`0xe7f1725E7734CE288F8367e1Bb143E90bb3F0512`](https://explorer-l1.eez.lark.hydration.cloud/address/0xe7f1725E7734CE288F8367e1Bb143E90bb3F0512) |
| `Value` (`contracts/src/Value.sol`) | L1 | [`0x5FC8d32690cc91D4c39d9d3abcBD16989F875707`](https://explorer-l1.eez.lark.hydration.cloud/address/0x5FC8d32690cc91D4c39d9d3abcBD16989F875707) |
| Demo app's EEZ proxy | L1 | [`0x58D712d6cEe5a84A61c5df2006c04668E381bBD2`](https://explorer-l1.eez.lark.hydration.cloud/address/0x58D712d6cEe5a84A61c5df2006c04668E381bBD2) |
| Wallet 0's EEZ proxy (for rollup 1) | L1 | [`0x9Ed2e4a7120cE0A9949C73FDf62269A8a3255cC9`](https://explorer-l1.eez.lark.hydration.cloud/address/0x9Ed2e4a7120cE0A9949C73FDf62269A8a3255cC9) |
| EEZ registry | L1 | [`0xbe32b62fdcbf70b4215411ff665e8e763920d426`](https://explorer-l1.eez.lark.hydration.cloud/address/0xbe32b62fdcbf70b4215411ff665e8e763920d426) |
| Composer poster | L1 | [`0x523313061AbE5b3a9C193b159Fc39237071Be94B`](https://explorer-l1.eez.lark.hydration.cloud/address/0x523313061AbE5b3a9C193b159Fc39237071Be94B) |
| Demo app (`RecordingReceiver`) | L2 | [`0x5FbDB2315678afecb367f032d93F642f64180aa3`](https://explorer.eez.lark.hydration.cloud/address/0x5FbDB2315678afecb367f032d93F642f64180aa3) |
| `L1Inbox`'s EEZ proxy | L2 | [`0x184D813568daCe943da773e5E524f43CadE3f7e4`](https://explorer.eez.lark.hydration.cloud/address/0x184D813568daCe943da773e5E524f43CadE3f7e4) |
| `Value`'s EEZ proxy | L2 | [`0xe0b458f74F6264676203408d41B6D0f2981A2037`](https://explorer.eez.lark.hydration.cloud/address/0xe0b458f74F6264676203408d41B6D0f2981A2037) |
| `EEZL2` | L2 | [`0x4b2760f84b83d6b3829e30a7573b0172b6d6402c`](https://explorer.eez.lark.hydration.cloud/address/0x4b2760f84b83d6b3829e30a7573b0172b6d6402c) |
| EEZ system sender | L2 | `0xffffFFFfFFffffffffffffffFfFFFfffFFFfFFfE` |
| Wallet 0 | both | `0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266` |

## Messages

All three came from the made-up Hydration sender `0x…a11c` (Wormhole chain 73, consistency level
202) and were addressed to the demo app on chain 696969.

| # | Text | Wormhole sequence | Message id |
| --- | --- | --- | --- |
| 1 | `hello from hydration` | 1 | `0x18ac7911c9846f9e25a510205312f5b8fcb7af1c15745ae4628fbffd2cbae2ce` |
| 2 | `second message: swap settled` | 2 | `0xcd31b3527321186343c36567d66e93bf43d249577ba74a6543ed42cf1b05fe03` |
| 3 | `third message: governance vote passed` | 3 | `0xcb9f29f4d38f332261e48f4e1a624c8fa62085cdc59875cee8187d2d337117bb` |

## Receipts

All 18 transactions have receipt status 1 (success). The table was produced from each
transaction's `eth_getTransactionReceipt` on the Composer fronts, with function and event names
decoded from the locally compiled ABIs. Where two transactions share a block, “first” and
“second” give their order in it.

### Setup

| # | Chain | Block | Transaction | From | To | Gas used | What it did |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | L1 | 121637 | [0xa7a5…38a3](https://explorer-l1.eez.lark.hydration.cloud/tx/0xa7a580bd13ebe8a1be272560ee8b5152f14ed199eff0292c40a449717c1538a3) | Wallet 0 | (contract creation) | 628,158 | Deployed the stand-in Wormhole contract (`TestWormhole`, one test guardian) at `0x5FbD…0aa3`. |
| 2 | L1 | 121638 | [0x582c…93e6](https://explorer-l1.eez.lark.hydration.cloud/tx/0x582ccafa4f5c260e15408f7014653c7a44924e1c66940c84af3a530e1f9693e6) | Wallet 0 | (contract creation) | 547,766 | Deployed `L1Inbox` at `0xe7f1…0512`: Wormhole = the stand-in, EEZ = the registry, rollup 1, chain 696969. |
| 3 | L2 | 678061 | [0x24a5…302d](https://explorer.eez.lark.hydration.cloud/tx/0x24a507db93f9638f5d60d1ff221e2b2661563ef311f034f9d700e2955f0c302d) | Wallet 0 | (contract creation) | 434,363 | Deployed the demo app (`RecordingReceiver`) at `0x5FbD…0aa3`, accepting messages from `L1Inbox`. |
| 4 | L2 | 678196 | [0x51b9…85c9](https://explorer.eez.lark.hydration.cloud/tx/0x51b98e9312fccbbd61862aded45f232b9f72f30b128fb2b32f454c548d4185c9) | Wallet 0 | `EEZL2` | 316,347 | `createCrossChainProxy(L1Inbox, 0)`. `CrossChainProxyCreated`: proxy `0x184D…f7e4` for `L1Inbox`. Needed before the first relay (see Findings). |

### Message 1: "hello from hydration"

| # | Chain | Block | Transaction | From | To | Gas used | What it did |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 5 | L1 | 121667 | [0x299e…7874](https://explorer-l1.eez.lark.hydration.cloud/tx/0x299ea65c17e1448cb1da8d65b199cc0bd8f55f12cbaeed47ca8c86d9f4f97874) | Composer poster | EEZ registry | 355,458 | Message 1, first in the block: the Composer's `postAndVerifyBatch` verified the batch and published the entry the relay consumes (`BatchPosted`). |
| 6 | L1 | 121667 | [0x8ec0…e3a4](https://explorer-l1.eez.lark.hydration.cloud/tx/0x8ec0e2a6217fb7f67c1a00b1a375830ec98bd5f2aa172bca6f342978996ae3a4) | Wallet 0 | `L1Inbox` | 404,844 | Message 1, second in the block: `relayMessage`. `L1Inbox` had the EEZ registry create the demo app's proxy on Ethereum, `0x58D7…bBD2` (`getOrCreateCrossChainProxy`, `CrossChainProxyCreated`), and called `onHydrationMessage` through it: call hash `0x43eb97c7…`, entry consumed (`ExecutionConsumed`). `MessageRelayed(0x18ac…e2ce, 0x…a11c, demo app)`. |
| 7 | L2 | 678222 | [0xc110…2414](https://explorer.eez.lark.hydration.cloud/tx/0xc1106de0f66880a1441f2ae839c7462de65f294587402e7b170a9ed591672414) | EEZ system sender | `EEZL2` | 584,833 | Message 1 delivered: `executeIncomingCrossChainCall` (system transaction, type `0x45`). `IncomingCrossChainCallExecuted` with call hash `0x43eb97c7…` from `L1Inbox` on rollup 0 to the demo app; `CallResult` success, returned `DELIVERED`. |

### Message 2: "second message: swap settled"

| # | Chain | Block | Transaction | From | To | Gas used | What it did |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 8 | L1 | 121673 | [0x1f91…ffef](https://explorer-l1.eez.lark.hydration.cloud/tx/0x1f9128e39a450fbd4db731382ef886e99f8226fbf1ab6aac1711414b2530ffef) | Composer poster | EEZ registry | 187,545 | Message 2, first in the block: the Composer's post (`BatchPosted`). |
| 9 | L1 | 121673 | [0xdfcf…723a](https://explorer-l1.eez.lark.hydration.cloud/tx/0xdfcf75cd5874818dc39d10ea6cbefbd1d2214da4e7cfdb9e69b452020613723a) | Wallet 0 | `L1Inbox` | 120,031 | Message 2, second in the block: `relayMessage` through the existing app proxy; call hash `0xf3aeeee2…`. `MessageRelayed(0xcd31…fe03, 0x…a11c, demo app)`. |
| 10 | L2 | 678258 | [0x6ccf…8c00](https://explorer.eez.lark.hydration.cloud/tx/0x6ccf2baed3fedae2af2ad4bcc6ede0ba715fa358ca93e3f7df6f2ef0ee1d8c00) | EEZ system sender | `EEZL2` | 192,227 | Message 2 delivered: call hash `0xf3aeeee2…`; `CallResult` success, returned `DELIVERED`. |

### Message 3: "third message: governance vote passed"

| # | Chain | Block | Transaction | From | To | Gas used | What it did |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 11 | L1 | 121675 | [0x7c3d…5d9a](https://explorer-l1.eez.lark.hydration.cloud/tx/0x7c3d7754a10931ad010db0cb3417ee7df325465a5ac65b22c3e44e18cce05d9a) | Composer poster | EEZ registry | 187,569 | Message 3, first in the block: the Composer's post (`BatchPosted`). |
| 12 | L1 | 121675 | [0xce4d…d914](https://explorer-l1.eez.lark.hydration.cloud/tx/0xce4db13181140da8818a680ffc4a94d98cf032b3f34ce29fa3d27253780ad914) | Wallet 0 | `L1Inbox` | 120,609 | Message 3, second in the block: `relayMessage`; call hash `0xdf336d99…`. `MessageRelayed(0xcb9f…17bb, 0x…a11c, demo app)`. |
| 13 | L2 | 678270 | [0x524d…6553](https://explorer.eez.lark.hydration.cloud/tx/0x524d39ef4734b090d4b0ee50691983505f4c7cf02e1bacae9fb9281107386553) | EEZ system sender | `EEZL2` | 262,625 | Message 3 delivered: call hash `0xdf336d99…`; `CallResult` success, returned `DELIVERED`. |

### L2 → Ethereum call: `setValue(2026)`

| # | Chain | Block | Transaction | From | To | Gas used | What it did |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 14 | L1 | 121678 | [0xaf16…d858](https://explorer-l1.eez.lark.hydration.cloud/tx/0xaf1662465e9600b8ad23f597a6abb1924af213d2b5494f09825bc39af446d858) | Wallet 0 | (contract creation) | 168,011 | Deployed `Value` (`contracts/src/Value.sol`) at `0x5FC8…5707`, the target of the L2 → Ethereum call. |
| 15 | L2 | 678295 | [0xe6d4…8994](https://explorer.eez.lark.hydration.cloud/tx/0xe6d47df7b10635434ab73c2bd33d3b1191efacd320a4132fc1dd5fc426c48994) | Wallet 0 | `EEZL2` | 316,347 | `createCrossChainProxy(Value, 0)`. `CrossChainProxyCreated`: proxy `0xe0b4…2037` for `Value`. |
| 16 | L2 | 678306 | [0x7dcd…7c1f](https://explorer.eez.lark.hydration.cloud/tx/0x7dcd872e78bfcfa00b77fc1dd96de45ea900c87580ee034fff9ee72635557c1f) | EEZ system sender | `EEZL2` | 123,888 | First in the block: system transaction `loadExecutionTable`, loading the entry the next transaction consumes. |
| 17 | L2 | 678306 | [0x0477…93d3](https://explorer.eez.lark.hydration.cloud/tx/0x047767651974b9343ea15ed1e9d4bec9bd3918c57528582d2defdb7676ee93d3) | Wallet 0 | `Value`'s L2 proxy | 87,806 | Second in the block: wallet 0 called `setValue(2026)` on `Value`'s L2 proxy. `CrossChainCallExecuted` with call hash `0x1a958f08…`; entry consumed. |
| 18 | L1 | 121681 | [0xccfa…9bd8](https://explorer-l1.eez.lark.hydration.cloud/tx/0xccfa11e47085fe6b67f462cefc7c222b8c8723df43e8b2e7fd21fb7539a39bd8) | Composer poster | EEZ registry | 493,152 | The Composer's post ran the call on Ethereum. EEZ created wallet 0's proxy on Ethereum, `0x9Ed2…5cC9` for rollup 1, and called `Value.setValue(2026)` through it: `ValueSet(0x9Ed2…5cC9, 2026)`; `CallResult` success, returned `(true, 2026)`. |

## State after the run

Read on 2026-12-14 from the Composer fronts, with `eth_call`, block tags and `eez_getCrossChainTransaction` (L1 head 122578, L2 head 683691 at the
start of the reads).

| Read | Chain | Result |
| --- | --- | --- |
| `received()` on the demo app | L2 | 3 |
| `delivered(id)` on the demo app, for the three message ids | L2 | true, true, true |
| `lastData()` on the demo app | L2 | `third message: governance vote passed` |
| `value()` on `Value` | L1 | 2026 |
| `authorizedProxies(0x184D…f7e4)` on `EEZL2` | L2 | `(true, L1Inbox, 0)` |
| `authorizedProxies(0xe0b4…2037)` on `EEZL2` | L2 | `(true, Value, 0)` |
| `authorizedProxies(0x58D7…bBD2)` on the EEZ registry | L1 | `(true, demo app, 1)` |
| `authorizedProxies(0x9Ed2…5cC9)` on the EEZ registry | L1 | `(true, wallet 0, 1)` |
| L2 block tags `safe` / `finalized` | L2 | 683706 / 682806 |
| `eez_getCrossChainTransaction` for transactions 6, 9, 12 and 17 | L1 / L2 fronts | each `terminal`, `Committed`, on L1 blocks 121667, 121673, 121675 and 121681 |

## Source verification

`TestWormhole`, `L1Inbox`, `RecordingReceiver` and `Value` are verified on the Lark explorers
(Blockscout, standard JSON input) as exact matches: solc v0.8.34+commit.80d5c536, optimizer runs 1,
`via_ir`, EVM `osaka`, constructor arguments as in the deploy transactions. The EEZ proxies are
EEZ's own and were not verified.

## Evidence inventory

| ID | Contents / provenance | Location and digest | Availability / retention |
| --- | --- | --- | --- |
| E1 | This record: receipts, decoded events and state reads | This file | Checked in |
| E2 | The transactions and contract state on Lark | The Lark explorers and Composer fronts above | Retrievable while the staging network keeps its history; it may be reset |
| E3 | Step logs, signed messages, estimates, Composer responses, explorer verification log, source and bytecode hashes | `artifacts/lark-messages-2026-12-14/` (git-ignored); no digest recorded | Local to the machine that ran the test; not available in other checkouts |

SHA-256 of the files compiled into `TestWormhole`, `L1Inbox` and `RecordingReceiver`, and of the
scripts that ran, taken before the deploy. `DeployMessageReceiverL2.s.sol` and `bridge/README.md`
changed after the run; the other files are unchanged in the commit that adds this record.

```text
2605e99e04fcf7de801076a966e5e7222f704543db6fc5eb25cda3bb78526d70  bridge/src/DeliveryReceipt.sol
647e42cba0344039186c0cdaceb54ace88092dfc3f25380fe9851cce01004c26  bridge/src/HydrationMessage.sol
d692180632e55498c49b2fcac10ac0bfabcc9d17a1cefbc7bd63e7d7581436af  bridge/src/HydrationMessageReceiver.sol
4218ec0b193d10c31bcffa845a7bbe3157a4698ff37b8c9bf27c8af912b2906f  bridge/src/L1Inbox.sol
aeab65643f89d547adbc05cf242da687b6a46426f96dec1e706d166a334cd483  bridge/src/interfaces/IMessaging.sol
66cc2b99211993572eebc7d41bce336cae07af9efbbb15b2949766dc09ed2cc2  bridge/src/interfaces/IProxyRegistry.sol
692ffcc4305722cc5073b27a38ffe07dbd439c7c4a2fcff0eba42dd1fd6642bb  bridge/src/interfaces/IWormhole.sol
9e441d0c10c116aa12e6e5ab0437e50faa0a809e2f9a104302f87adf222bfd22  bridge/test/mocks/RecordingReceiver.sol
9960dee4adc1eae9d935a48bdf4a969868bd1a30ab50de44baf491d6673af0ce  bridge/test/mocks/TestWormhole.sol
1b8aa5a8b2ef090a8393eaf2987e553854c342b1ddf7d1e0b92dac40a114d78f  bridge/foundry.toml
47d3a6546b3ecde709ea52a0a9c687912706baeed833916131e4986ddd197b91  bridge/script/DeployMessageInboxL1.s.sol
5b72127983a8d590d0ad240ec3194af4151df492699c1d4ef5b4d2ccee7a14d1  bridge/script/DeployMessageReceiverL2.s.sol
5e8c08ffb1d1e72e14b9c1d82f4f37ebd40de346e0e49b0cdc1800f61af7baba  bridge/script/SignTestMessage.s.sol
```

`Value` and its deploy script come from the `contracts/` project, unchanged since before the run
(the last commit touching them is `3641b519`):

```text
76e2eb2f4291ae9f1304757d2dcb0cb16bc9e37bafef08879174a48570b3bb5a  contracts/src/Value.sol
9fe6d7d53ec0e4f7b92360846879fb10fa7c4cb7da3d0f6dbafabc2abcf6f2a1  contracts/script/DeployValueL2.s.sol
0ffeb5a4035d76e332d2ddd75e403a963918e13e6368c40fe53a0aa86e9dd773  contracts/foundry.toml
```

## Reproduction and executed checks

The bridge deploys and relays followed the version of “Try it on a test network” in
`bridge/README.md` that was current then (its scripts are hashed above), except that the inbox's
L2 proxy was created with a separate transaction (transaction 4), not by
`DeployMessageReceiverL2`. `Value` was deployed on Ethereum with
`contracts/script/DeployValueL2.s.sol` (run against the L1 despite its name); transactions 15 and
17 were sent directly from wallet 0. The results can be checked again with
read-only calls, from the repository root:

```bash
sha256sum bridge/src/*.sol bridge/src/interfaces/IMessaging.sol \
  bridge/src/interfaces/IProxyRegistry.sol bridge/src/interfaces/IWormhole.sol \
  bridge/test/mocks/RecordingReceiver.sol bridge/test/mocks/TestWormhole.sol bridge/foundry.toml \
  bridge/script/DeployMessageInboxL1.s.sol bridge/script/SignTestMessage.s.sol \
  contracts/src/Value.sol contracts/script/DeployValueL2.s.sol contracts/foundry.toml

L1=https://rpc-l1.eez.lark.hydration.cloud/ L2=https://rpc.eez.lark.hydration.cloud/
APP=0x5FbDB2315678afecb367f032d93F642f64180aa3
cast receipt --rpc-url $L1 0x8ec0e2a6217fb7f67c1a00b1a375830ec98bd5f2aa172bca6f342978996ae3a4
cast call --rpc-url $L2 $APP "received()(uint256)"
cast call --rpc-url $L2 $APP "delivered(bytes32)(bool)" \
  0x18ac7911c9846f9e25a510205312f5b8fcb7af1c15745ae4628fbffd2cbae2ce
cast call --rpc-url $L1 0x5FC8d32690cc91D4c39d9d3abcBD16989F875707 "value()(uint256)"
cast rpc --rpc-url $L1 eez_getCrossChainTransaction \
  0x8ec0e2a6217fb7f67c1a00b1a375830ec98bd5f2aa172bca6f342978996ae3a4
```

| Question | Check | Evidence type | Result |
| --- | --- | --- | --- |
| Does a relayed message reach the L2 app, once? | `received()`, `delivered(id)` for three ids | Live | Pass (E1, E2) |
| Do the Ethereum relay and the L2 delivery belong together? | Same call hash in `CrossChainCallExecuted` (Ethereum) and `IncomingCrossChainCallExecuted` (L2) | Live | Pass for all three messages (E1, E2) |
| Did the L2 app return the receipt? | `CallResult` on the L2 returns `0xc71c8bcc…ecff` | Live | Pass for all three messages (E1, E2) |
| Does an L2 → Ethereum call run on Ethereum? | `ValueSet` and `value()` | Live | Pass (E1, E2) |
| Did everything settle? | Composer status, L2 `finalized` tag | Live | Pass (E1, E2) |
| Are the deployed contracts the reviewed sources? | Explorer exact-match verification, SHA-256 above; `Value` by explorer verification and the source commit | Live, static | Pass (E1, E2) |

Every result was read back from the chain; no independent replay of the L2 blocks was run.

## Operational changes

All transactions were sent from the shared test wallet 0 on the Lark staging network. They added
the contracts and EEZ proxies listed above and changed no existing contract's settings. The new
contracts have no owner and hold no funds, so nothing needs to be rolled back. The Lark `L1Inbox`
accepts anything the stand-in's test guardian signs, so it must not be used outside tests.

## Open work and superseding evidence

| Unmet criterion / uncertainty | Impact | Next concrete check or action |
| --- | --- | --- |
| The Composer does not create the caller's proxy when it simulates an Ethereum → L2 delivery | Each Ethereum contract that calls L2 contracts which check their caller with `authorizedProxies` needs its proxy on the L2 created once before its first call can be estimated | Report to the Composer maintainers; until it is fixed, deploys create the proxy |
| Real Wormhole guardians on this route | Not exercised on Lark, which has no Wormhole core | Run on a network with a real Wormhole core |
| Relayer | The relays were sent by hand | Build the relayer that picks up signed messages and calls `relayMessage` |
