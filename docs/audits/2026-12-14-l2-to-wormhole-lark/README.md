# L2 → Wormhole on the Lark test network, with a stand-in core

| Field | Value |
| --- | --- |
| Date and status | 2026-12-14 (UTC). Completed: one message went from an L2 contract to a stand-in Wormhole core on Lark's Ethereum side, and was signed as a test guardian would. Open items are listed at the end. |
| Scope | Deploy the stand-in core (`TestWormholeCore`) on the L1 and the demo `WormholeSender` on the L2, publish one message from the L2, and sign it with `SignPublishedMessage` in the guardians' place. Follows [L2 → Wormhole](../../../bridge/README.md#l2--wormhole) in `bridge/README.md`, steps 1 and 6–10. Not covered: real Wormhole guardians (Lark has no Wormhole), anything on Hydration (nothing receives these messages yet), a relayer, and a nonzero Wormhole fee. |
| Source | `galacticcouncil/eez-rollupX`, branch `hydration-bridge` at `93f966513bf8fbe05283674ab67a43059dd074e5`, with the stand-in core, its scripts and tests not yet committed. The SHA-256 of the files compiled into the two contracts, and of the scripts that ran, are under [Evidence inventory](#evidence-inventory). |
| Protocol | `eez-core-protocol` at `84a5b5207880f192a6a5896cbfe0bac5249db47f` |
| Executables | Foundry 1.7.1 (commit `4072e48705af9d93e3c0f6e29e93b5e9a40caed8`); solc 0.8.34+commit.80d5c536, optimizer runs 1 and `via_ir` (set in [`bridge/foundry.toml`](../../../bridge/foundry.toml)), EVM `osaka` (the default) |
| Environment | Lark staging network. Ethereum side (L1): chain 686868. L2: chain 696969, EEZ rollup id 1. Composer fronts `https://rpc-l1.eez.lark.hydration.cloud/` and `https://rpc.eez.lark.hydration.cloud/`; explorers `https://explorer-l1.eez.lark.hydration.cloud` and `https://explorer.eez.lark.hydration.cloud`. Every transaction we sent came from the shared test wallet 0, `0xf39F…2266` (public Anvil account 0). |
| Related records | [`bridge/README.md`](../../../bridge/README.md): [From the L2 to Wormhole](../../../bridge/README.md#from-the-l2-to-wormhole) and [Plugging in the real Wormhole](../../../bridge/README.md#plugging-in-the-real-wormhole); the earlier [Hydration → L2 run on Lark](../2026-12-14-hydration-bridge-lark/README.md) |

## Findings

- **An L2 contract published a Wormhole message on Ethereum, with its EEZ proxy as the emitter.**
  Wallet 0 called `send(0, "hello Hydration, from the Lark L2 through Wormhole")` on the demo
  sender through the Composer's L2 front. The Composer's post ran the call on the L1, where the
  stand-in core emitted `LogMessagePublished` with sender `0x2b5A…4392`. That is the sender's EEZ
  proxy on the L1 (`computeCrossChainProxyAddress(sender, 1)`), which EEZ created during the same
  post. The event carries sequence 0, nonce 0, level 202 and the payload unchanged.
- **The sequence the L2 contract saw was the one the core returned.** On the L2, EEZ consumed the
  loaded entry for call hash `0x42358324…30a6`, `publishMessage(0, payload, 202)` from the sender
  to the core's L2 proxy. On the L1, the same call's `CallResult` is a success returning
  `abi.encode(0)`. EEZ checks that match before applying the call, so the L2 state with sequence 0
  is the one the post settled.
- **The published message signs into a message the core accepts.** `SignPublishedMessage` read the
  event from the L1 front and signed the body as the stand-in's test guardian. The core's
  `parseAndVerifyVM` returns `valid = true` with emitter chain 2, the emitter above, sequence 0,
  level 202, the payload and the L1 block's timestamp. A separate rebuild of the body from the raw
  receipt, without the script, gives the same message id, `0x3bb08741…d180`.
- **It was posted within half a minute.** The Composer reported the send `queued` at 16:30:02,
  `in_flight` at 16:30:12 and `terminal`, `Committed` at 16:30:32 (L1 block 122820).
- **One estimate needed a retry,** as in the earlier run: `settlement_reconciliation_pending`
  (-32000, `retryable: true`), then 98,570 gas on the second try.

Limits of this run:

- The stand-in trusts one test guardian, whose key derives from a test phrase kept out of this
  record. Anyone with that key can sign messages the stand-in accepts. Nothing watches what the
  stand-in publishes: the signature here comes from `SignPublishedMessage`, not from guardians.
  That the script builds the same body the real guardians sign was tested on a mainnet fork
  against a real Ethereum message (`test_fork_signerRebuildsTheBodyTheGuardiansSigned`), not here.
- The L2's `finalized` tag had not yet reached the send's block when this was written: the block
  was `safe` (posted), and L1 block 122820 was not yet finalized (L1 `finalized` 122741).
- Nothing on Hydration received the message. The signed copy was checked on the stand-in only.

## Contracts and accounts

| Name | Chain | Address |
| --- | --- | --- |
| Stand-in Wormhole core (`TestWormholeCore`; Wormhole chain 2, fee 0, guardian set 0 with test guardian `0xA822…095f`) | L1 | [`0x0165878A594ca255338adfa4d48449f69242Eb8F`](https://explorer-l1.eez.lark.hydration.cloud/address/0x0165878A594ca255338adfa4d48449f69242Eb8F) |
| Demo sender (`WormholeSender`) | L2 | [`0xDc64a140Aa3E981100a9becA4E685f962f0cF6C9`](https://explorer.eez.lark.hydration.cloud/address/0xDc64a140Aa3E981100a9becA4E685f962f0cF6C9) |
| The core's EEZ proxy | L2 | [`0xDdf18A49405eAd147E0eB139B6cF1734A7C2eb21`](https://explorer.eez.lark.hydration.cloud/address/0xDdf18A49405eAd147E0eB139B6cF1734A7C2eb21) |
| The sender's EEZ proxy, the messages' emitter | L1 | [`0x2b5A0420D33Ea483Ae799ce95c3e62B038984392`](https://explorer-l1.eez.lark.hydration.cloud/address/0x2b5A0420D33Ea483Ae799ce95c3e62B038984392) |
| EEZ registry | L1 | [`0xbe32b62fdcbf70b4215411ff665e8e763920d426`](https://explorer-l1.eez.lark.hydration.cloud/address/0xbe32b62fdcbf70b4215411ff665e8e763920d426) |
| Composer poster | L1 | [`0x523313061AbE5b3a9C193b159Fc39237071Be94B`](https://explorer-l1.eez.lark.hydration.cloud/address/0x523313061AbE5b3a9C193b159Fc39237071Be94B) |
| `EEZL2` | L2 | [`0x4b2760f84b83d6b3829e30a7573b0172b6d6402c`](https://explorer.eez.lark.hydration.cloud/address/0x4b2760f84b83d6b3829e30a7573b0172b6d6402c) |
| EEZ system sender | L2 | `0xffffFFFfFFffffffffffffffFfFFFfffFFFfFFfE` |

## The message

| Field | Value |
| --- | --- |
| Payload | `hello Hydration, from the Lark L2 through Wormhole` (50 bytes) |
| Emitter chain / emitter | 2 (Ethereum) / `0x2b5A…4392` as 32 bytes |
| Sequence / nonce / consistency level | 0 / 0 / 202 |
| Timestamp | 1797265817 (2026-12-14 16:30:17 UTC), L1 block 122820 |
| Message id, `keccak256(keccak256(body))` | `0x3bb087412b310c7afe8cc493452b08f94d072c71beed3d010f42adb10aa4d180` |
| Signed copy | 173 bytes: version 1, guardian set 0, one signature from guardian 0 |

## Receipts

Every transaction succeeded (status 1). Times are block times, UTC.

| # | Chain | Block | Transaction | From | To | Gas used | What it did |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | L1 | 122815 (16:29:17) | [0xa222…5d18](https://explorer-l1.eez.lark.hydration.cloud/tx/0xa222de4251749de293b7f45de441bd3100af850be6d07fce83a348a92a345d18) | Wallet 0 | (contract creation) | 755,246 | `DeployTestWormholeCore`: deployed the stand-in core at `0x0165…Eb8F` for Wormhole chain 2, with test guardian `0xA822…095f` as guardian set 0 and no fee. |
| 2 | L2 | 685117 (16:29:31) | [0xd3a8…e421](https://explorer.eez.lark.hydration.cloud/tx/0xd3a8c7c10ead4861c89ff2fd52b3134bd2902d6da8439277a601e85f3390e421) | Wallet 0 | (contract creation) | 473,163 | `DeployWormholeSenderL2`: deployed `WormholeSender` at `0xDc64…F6C9`. Its constructor had `EEZL2` create the core's proxy on the L2: `CrossChainProxyCreated(0xDdf1…eb21, core, 0)`. |
| 3 | L2 | 685140 (16:30:17) | [0xd298…2ee6](https://explorer.eez.lark.hydration.cloud/tx/0xd298b191b3bafb454dcd5712cb4dd3716d187e9c4b61089bf066da128f682ee6) | EEZ system sender | `EEZL2` | 69,872 | First in the block: system transaction (type `0x45`) `loadExecutionTable`, loading the entry the next transaction consumes (`ExecutionTableLoaded`). |
| 4 | L2 | 685140 (16:30:17) | [0x174a…a019](https://explorer.eez.lark.hydration.cloud/tx/0x174a87d300a49aec6c00ada1841a34040e9e3e67e2a3e9c0f3231e775d9ea019) | Wallet 0 | `WormholeSender` | 91,576 | Second in the block: `send(0, payload)`. The sender called `publishMessage(0, payload, 202)` on the core's L2 proxy: `CrossChainCallExecuted` with call hash `0x42358324…30a6`, entry consumed (`ExecutionConsumed`, `EntryExecuted`). |
| 5 | L1 | 122820 (16:30:17) | [0xadc2…9e63](https://explorer-l1.eez.lark.hydration.cloud/tx/0xadc26c0c93afc2f419182f0774172d25c0ca2122543358797492bab3ba179e63) | Composer poster | EEZ registry | 496,873 | The Composer's post (`postAndVerifyBatch`, blob transaction). EEZ created the sender's proxy on the L1, `CrossChainProxyCreated(0x2b5A…4392, sender, 1)`, and called the core through it: `LogMessagePublished(0x2b5A…4392, 0, 0, payload, 202)`; `CallResult` success, returned `abi.encode(0)`. Then `BatchPosted` for rollup 1. |

## State after the run

Read on 2026-12-14 from the Composer fronts, with `eth_call`, block tags and
`eez_getCrossChainTransaction`, between 16:30 and 16:33 UTC.

| Read | Chain | Result |
| --- | --- | --- |
| `chainId()`, `messageFee()`, `getCurrentGuardianSetIndex()` on the core | L1 | 2, 0, 0 |
| `nextSequence(0x2b5A…4392)` on the core | L1 | 1 (was 0 before the send) |
| `authorizedProxies(0x2b5A…4392)` on the EEZ registry | L1 | `(true, WormholeSender, 1)` (was `(false, 0, 0)` with no code before the post) |
| `authorizedProxies(0xDdf1…eb21)` on `EEZL2` | L2 | `(true, core, 0)` |
| `WORMHOLE()` on the sender | L2 | `0xDdf1…eb21` |
| `parseAndVerifyVM(signed copy)` on the core | L1 | `valid = true`, fields as in [The message](#the-message) |
| `eez_getCrossChainTransaction` for transaction 4 | L2 front | `terminal`, `Committed`, canonical L1 block 122820; L2 transactions 3 and 4, L1 transaction 5 |
| Block tags at 16:32:47 | L1 / L2 | L1 `safe` 122773, `finalized` 122741; L2 `safe` 685140, `finalized` 684606 |

## Source verification

`TestWormholeCore` and `WormholeSender` are verified on the Lark explorers (Blockscout, standard
JSON input) as exact matches: solc v0.8.34+commit.80d5c536, optimizer runs 1, `via_ir`, EVM
`osaka`, constructor arguments as in the deploy transactions. The standard JSON inputs name only
repository-relative files. The EEZ proxies are EEZ's own and were not verified.

## Evidence inventory

| ID | Contents / provenance | Location and digest | Availability / retention |
| --- | --- | --- | --- |
| E1 | This record: receipts, decoded events and state reads | This file | Checked in |
| E2 | The transactions and contract state on Lark | The Lark explorers and Composer fronts above | Retrievable while the staging network keeps its history; it may be reset |
| E3 | Step logs, estimates, Composer responses, the post's receipt, the signed copy, explorer verification log, source hashes | `artifacts/lark-wormhole-2026-12-14/` (git-ignored); no digest recorded | Local to the machine that ran the test; not available in other checkouts |

SHA-256 of the files compiled into `TestWormholeCore` and `WormholeSender`, and of the scripts
that ran, taken before the deploy. After the run, a review changed the comment in
`bridge/script/WormholeCores.sol`; the other files are unchanged in the commit that adds this
record, and the two contracts' bytecode, metadata hash included, matches a build of it.

```text
5512a03e0bcc7a696be7d308a648162fdcefa679bf2f0604714f435916a2f04d  bridge/test/mocks/TestWormholeCore.sol
9960dee4adc1eae9d935a48bdf4a969868bd1a30ab50de44baf491d6673af0ce  bridge/test/mocks/TestWormhole.sol
61fa65187ef76061ddb2ba9e646c70c7483fa08a55a42b25e4c59dd6e450c029  bridge/test/mocks/WormholeSender.sol
e2f779c55268656897b872f24199a297853192a060bdc233a8204a391dd41d2b  bridge/src/interfaces/IWormholePublisher.sol
692ffcc4305722cc5073b27a38ffe07dbd439c7c4a2fcff0eba42dd1fd6642bb  bridge/src/interfaces/IWormhole.sol
66cc2b99211993572eebc7d41bce336cae07af9efbbb15b2949766dc09ed2cc2  bridge/src/interfaces/IProxyRegistry.sol
90e33d1f18f0c5334ee7b093c84b3e09f4a782b384b227cb42183698911baf5b  bridge/script/DeployTestWormholeCore.s.sol
3a337de046d44ca138be5519be1ab1fd9e6a22773581e18d094514331397d371  bridge/script/WormholeCores.sol
45cd2e775d71aeb028d9cd93aed00fdc50fad4034ddd7f47a596c9601451ace4  bridge/script/DeployWormholeSenderL2.s.sol
9ba0a429d2b5a53a34c4e43db22eb329f24c5afbfd8bf9d98ae9ca66c5956b5d  bridge/script/SignPublishedMessage.s.sol
1b8aa5a8b2ef090a8393eaf2987e553854c342b1ddf7d1e0b92dac40a114d78f  bridge/foundry.toml
```

## Reproduction and executed checks

The deploys, the send and the signature followed [L2 → Wormhole](../../../bridge/README.md#l2--wormhole)
in `bridge/README.md` (steps 1 and 6–10), from `bridge/`, with `PAYLOAD` the UTF-8 text above.
The estimate was sent as a raw `eth_estimateGas` request to see the front's error data. Step 9
took the L1 block from the post's receipt; the README now takes it from
`ownership.canonical.number`, which gives the same block, 122820. The
signed message was then checked with `parseAndVerifyVM` on the core, and its body rebuilt from the
post's receipt and the block timestamp in a separate script. The results can be checked again with
read-only calls, from the repository root:

```bash
sha256sum bridge/test/mocks/TestWormholeCore.sol bridge/test/mocks/TestWormhole.sol \
  bridge/test/mocks/WormholeSender.sol bridge/src/interfaces/IWormholePublisher.sol \
  bridge/src/interfaces/IWormhole.sol bridge/src/interfaces/IProxyRegistry.sol \
  bridge/script/DeployTestWormholeCore.s.sol bridge/script/WormholeCores.sol \
  bridge/script/DeployWormholeSenderL2.s.sol bridge/script/SignPublishedMessage.s.sol bridge/foundry.toml

L1=https://rpc-l1.eez.lark.hydration.cloud/ L2=https://rpc.eez.lark.hydration.cloud/
CORE=0x0165878A594ca255338adfa4d48449f69242Eb8F EMITTER=0x2b5A0420D33Ea483Ae799ce95c3e62B038984392
cast receipt --rpc-url $L1 0xadc26c0c93afc2f419182f0774172d25c0ca2122543358797492bab3ba179e63
cast call --rpc-url $L1 $CORE "nextSequence(address)(uint64)" $EMITTER
cast call --rpc-url $L1 0xbe32b62fdcbf70b4215411ff665e8e763920d426 \
  "authorizedProxies(address)(bool,address,uint64)" $EMITTER
cast rpc --rpc-url $L2 eez_getCrossChainTransaction \
  0x174a87d300a49aec6c00ada1841a34040e9e3e67e2a3e9c0f3231e775d9ea019
```

| Question | Check | Evidence type | Result |
| --- | --- | --- | --- |
| Does an L2 contract's message reach the core on the L1? | `LogMessagePublished` in transaction 5 | Live | Pass (E1, E2) |
| Is the emitter the L2 contract's EEZ proxy? | Event sender = `computeCrossChainProxyAddress(sender, 1)`; `authorizedProxies` names the sender | Live | Pass (E1, E2) |
| Did the L2 contract see the sequence the core returned? | L2 entry consumed for call hash `0x42358324…`; L1 `CallResult` returned `abi.encode(0)`; `nextSequence` now 1 | Live | Pass (E1, E2) |
| Does the published message sign into one the core accepts? | `SignPublishedMessage`, then `parseAndVerifyVM` | Live | Pass (E1, E3) |
| Is the signed body the one the event describes? | Separate rebuild from the receipt; same message id | Live, static | Pass (E3) |
| Did it settle? | Composer status; L2 block tags | Live | Posted: `terminal`, `Committed`, L2 `safe` at the send's block. L2 `finalized` not yet reached when read |
| Are the deployed contracts the reviewed sources? | Explorer exact-match verification, SHA-256 above | Live, static | Pass (E1, E2) |

Every result was read back from the chain; no independent replay of the L2 blocks was run.

## Operational changes

All transactions were sent from the shared test wallet 0 on the Lark staging network, with the
user's authorization for this test. They added the stand-in core, the demo sender and two EEZ
proxies, and changed no existing contract's settings. The new contracts have no owner and hold no
funds, so nothing needs to be rolled back. The stand-in core accepts anything its test guardian
signs, so it must not be used outside tests.

## Open work and superseding evidence

| Unmet criterion / uncertainty | Impact | Next concrete check or action |
| --- | --- | --- |
| L2 `finalized` had not reached block 685140 when this was written | Settlement shown as posted, not final | Read `eth_getBlockByNumber("finalized")` on the L2 front |
| Real guardians signing an L2 message | Not possible on Lark, which has no Wormhole | Run on an EEZ L2 that settles on a network Wormhole watches |
| A receiver on Hydration | Nothing consumed the signed message | Build the Hydration receiver ([HYDRATION_SIDE.md](../../../bridge/HYDRATION_SIDE.md), H1–H7) and relay the signed copy to it |
