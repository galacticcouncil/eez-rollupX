# L2 → Wormhole on the Lark test network, with a stand-in core

| Field | Value |
| --- | --- |
| Date and status | 2026-12-14 (UTC). Completed: one message went from an L2 contract to a stand-in Wormhole core on Lark's Ethereum side, and was signed as a test guardian would. Corrected later the same day after an independent check; see [Corrections](#corrections). Open items are listed at the end. |
| Scope | A rehearsal of the mainnet L2 → Wormhole flow: the stand-in core (`TestWormholeCore`) takes the place of Ethereum's Wormhole core, and `SignPublishedMessage` the guardians' place. Deploy the stand-in on the L1 and the demo `WormholeSender` on the L2, publish one message from the L2, and sign it. Follows `bridge/README.md` [Try it on a test network](../../../bridge/README.md#try-it-on-a-test-network), step 1, and [L2 → Wormhole](../../../bridge/README.md#l2--wormhole), steps 6–10, as they stood at the run; the README's table gives each step's mainnet form. Not covered: real Wormhole guardians (Lark has no Wormhole), anything on Hydration (nothing receives these messages yet), a relayer, and a nonzero Wormhole fee. |
| Source | `galacticcouncil/eez-rollupX`, branch `hydration-bridge` at `93f966513bf8fbe05283674ab67a43059dd074e5`, with the stand-in core, its scripts and tests, and an edit to `IWormholePublisher.sol`, not yet committed. Commit `7584da3b` added them; the SHA-256 of the files compiled into the two contracts, and of the scripts that ran, are under [Evidence inventory](#evidence-inventory), with the files changed since. |
| Protocol | `eez-core-protocol` at `84a5b5207880f192a6a5896cbfe0bac5249db47f`, no working-tree changes when checked after the run |
| Executables | Foundry 1.7.1 (commit `4072e48705af9d93e3c0f6e29e93b5e9a40caed8`); solc 0.8.34+commit.80d5c536, optimizer runs 1 and `via_ir` (set in [`bridge/foundry.toml`](../../../bridge/foundry.toml)), EVM `osaka` (the default) |
| Environment | Lark staging network. Ethereum side (L1): chain 686868. L2: chain 696969, EEZ rollup id 1. Composer fronts `https://rpc-l1.eez.lark.hydration.cloud/` and `https://rpc.eez.lark.hydration.cloud/`; explorers `https://explorer-l1.eez.lark.hydration.cloud` and `https://explorer.eez.lark.hydration.cloud`. Every transaction we sent came from the shared test wallet 0, `0xf39F…2266` (public Anvil account 0). The Composer and EEZ revision Lark runs was not identified: its fronts do not answer `web3_clientVersion`. |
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
  to the core's L2 proxy; the entry, loaded in transaction 3, gives `abi.encode(0)` as the call's
  return data. On the L1, the post's second entry ran the same call: `CallResult` is a success
  returning `abi.encode(0)`. The entry's proven rolling hash, `0x150210ec…7c3d`, includes that
  result. EEZ recomputed the hash after the call and found it equal (`EntryExecuted` with the same
  value, no `L2TxSkipped`), then set rollup 1's root to the hash of L2 block 685140
  (`L2ExecutionPerformed`). The proofs, not EEZ's check, tie the expected L1 result to the value
  the L2 entry returned.
- **The published message signs into a message the core accepts.** `SignPublishedMessage` read the
  event from the L1 front and signed the body as the stand-in's test guardian. The core's
  `parseAndVerifyVM` returns `valid = true` with emitter chain 2, the emitter above, sequence 0,
  level 202, the payload and the L1 block's timestamp. A separate rebuild of the body from the
  post's receipt and the block's time, with `cast` instead of the script, gives the same body and
  message id, `0x3bb08741…d180` (commands under
  [Reproduction](#reproduction-and-executed-checks)).
- **It was posted within 16 seconds.** The send was submitted at 16:30:01, and the post landed in
  L1 block 122820 at 16:30:17. Polling `eez_getCrossChainTransaction` saw `queued` at 16:30:02,
  `in_flight` at 16:30:12 and `terminal`, `Committed` at 16:30:32.
- **One estimate needed a retry,** as in the earlier run: `settlement_reconciliation_pending`
  (-32000, `retryable: true`), then 98,570 gas on the second try.

Limits of this run:

- The stand-in trusts one test guardian, whose key derives from a test phrase kept out of this
  record. Anyone with that key can sign messages the stand-in accepts. Nothing watches what the
  stand-in publishes: the signature here comes from `SignPublishedMessage`, not from guardians.
  That the script builds the same body the real guardians sign was tested on a mainnet fork
  against a real Ethereum message (`test_fork_signerRebuildsTheBodyTheGuardiansSigned`; see
  [Reproduction](#reproduction-and-executed-checks)), not here.
- When the run ended, the send's block was `safe` (posted) but not yet `finalized` on the L2: L1
  block 122820 was not yet finalized. It is now: at 17:46:27 UTC the L2's `finalized` block was
  686940 (E3).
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
| 5 | L1 | 122820 (16:30:17) | [0xadc2…9e63](https://explorer-l1.eez.lark.hydration.cloud/tx/0xadc26c0c93afc2f419182f0774172d25c0ca2122543358797492bab3ba179e63) | Composer poster | EEZ registry | 496,873 | The Composer's post (`postAndVerifyBatch`, blob transaction). EEZ created the sender's proxy on the L1, `CrossChainProxyCreated(0x2b5A…4392, sender, 1)`, and called the core through it: `LogMessagePublished(0x2b5A…4392, 0, 0, payload, 202)`; `CallResult` success, returned `abi.encode(0)`. The post held two immediate entries; this was the second, which set rollup 1's root to the hash of L2 block 685140 (`L2ExecutionPerformed`) with rolling hash `0x150210ec…7c3d` (`EntryExecuted`). Then `BatchPosted` for rollup 1. |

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
| Block tags at 16:32:47 (read live; the raw output was not kept) | L1 / L2 | L1 `safe` 122773, `finalized` 122741; L2 `safe` 685140, `finalized` 684606 |
| Block tags at 17:46:27 | L1 / L2 | L1 `finalized` 123125; L2 `safe` and `finalized` 686940, past the send's block 685140 (E3) |

## Source verification

`TestWormholeCore` and `WormholeSender` are verified on the Lark explorers (Blockscout, standard
JSON input) as exact matches: solc v0.8.34+commit.80d5c536, optimizer runs 1, `via_ir`, EVM
`osaka`, constructor arguments as in the deploy transactions. The standard JSON inputs name files
relative to `bridge/`, with relative remappings, and contain no absolute paths. The EEZ proxies are
EEZ's own and were not verified.

## Evidence inventory

| ID | Contents / provenance | Location and digest | Availability / retention |
| --- | --- | --- | --- |
| E1 | This record: receipts, decoded events and state reads | This file | Checked in |
| E2 | The transactions and contract state on Lark | The Lark explorers and Composer fronts above | Retrievable while the staging network keeps its history; it may be reset |
| E3 | Step logs, estimates, Composer responses, the post's receipt, the signed copy, source hashes; explorer verification (one `forge verify` output; the `WormholeSender` output was lost and its verification read back from the explorer API at 16:32:02); added after the run, the body rebuild (`step7-rebuild.txt`, 17:47:02) and a block-tag read (`step9-finalized.txt`, 17:46:27) | `artifacts/lark-wormhole-2026-12-14/` (git-ignored); no digest recorded | Local to the machine that ran the test; not available in other checkouts. Both verifications can be read back with `/api/v2/smart-contracts/<address>` on the explorers |

SHA-256 of the files compiled into `TestWormholeCore` and `WormholeSender`, and of the scripts
that ran, taken before the deploy. Commit `7584da3b` holds them unchanged except
`bridge/script/WormholeCores.sol`, whose comment a review changed after the run. A later review
changed three of the scripts, `WormholeCores.sol`, `DeployWormholeSenderL2.s.sol` and
`SignPublishedMessage.s.sol` (see [Corrections](#corrections)), but none of the files compiled
into the two contracts. Their deploy transactions' inputs, metadata hash included, still begin
with the creation bytecode of a build of the current sources.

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

The deploys, the send and the signature followed `bridge/README.md` steps 1 and 6–10 as they
stood at the run, from `bridge/`, with the payload the UTF-8 text above. The README has changed
since and is not hashed here. The run differed from its current text in three ways: the estimate
was sent as a raw `eth_estimateGas` request, to see the front's error data; the status was polled
with a script instead of `cast rpc`; and step 9 took the L1 block from the post's receipt instead
of `ownership.canonical.number`, which gives the same block, 122820. The signed message was then
checked with `parseAndVerifyVM` on the core. The body was rebuilt without the script after the
run, from the post's receipt and the block's time.

The signed copy (173 bytes):

```text
0x01000000000100390b0f890cbb29b3a377f5648fb1275a8a41f1dc285a92ee9136276738b21003281afa1ee1b6feffda5f2e11d9aad5fb193c1483583d7361d6fb56b5f5b2fe2a016b2019990000000000020000000000000000000000002b5a0420d33ea483ae799ce95c3e62b0389843920000000000000000ca68656c6c6f20487964726174696f6e2c2066726f6d20746865204c61726b204c32207468726f75676820576f726d686f6c65
```

The results can be checked again with read-only calls, from the repository root. All of these
were run on 2026-12-14 after the run and exited 0:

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
VAA=<the signed copy above>
cast call --rpc-url $L1 $CORE "parseAndVerifyVM(bytes)((uint8,uint32,uint32,uint16,bytes32,uint64,uint8,bytes,uint32,(bytes32,bytes32,uint8,uint8)[],bytes32),bool,string)" $VAA

# The body, rebuilt from the post's receipt and the block's time without the script
# (in bash: `mapfile` and the array indices need it):
# timestamp(4) nonce(4) chain 2 (2) emitter(32) sequence(8) level(1) payload.
POST=0xadc26c0c93afc2f419182f0774172d25c0ca2122543358797492bab3ba179e63
DATA=$(cast receipt --rpc-url $L1 $POST --json | jq -r --arg c "$(echo $CORE | tr A-F a-f)" \
  --arg t "$(cast keccak 'LogMessagePublished(address,uint64,uint32,bytes,uint8)')" \
  '.logs[] | select((.address|ascii_downcase)==$c and .topics[0]==$t) | .data')
mapfile -t F < <(cast abi-decode --input "f(uint64,uint32,bytes,uint8)" "$DATA")  # sequence nonce payload level
TS=$(cast block --rpc-url $L1 "$(cast receipt --rpc-url $L1 $POST blockNumber)" -f timestamp)
BODY=0x$(printf '%08x%08x%04x' $TS ${F[1]} 2)$(cast to-uint256 $EMITTER | cut -c3-)$(printf '%016x%02x' ${F[0]} ${F[3]})${F[2]#0x}
cast keccak $(cast keccak $BODY)   # the message id
```

With an Ethereum mainnet RPC, the fork tests check the signer against a real message:

```bash
ETH_RPC_URL=<mainnet RPC> forge test --root bridge --match-path 'test/fork/*'
```

At `7584da3b` the whole suite with `ETH_RPC_URL` set gave 45 passed, 0 failed, 0 skipped. Without
it, the fork suites skip themselves, so a run that counts skipped tests did not check this.

| Question | Check | Evidence type | Result |
| --- | --- | --- | --- |
| Does an L2 contract's message reach the core on the L1? | `LogMessagePublished` in transaction 5 | Live | Pass (E1, E2) |
| Is the emitter the L2 contract's EEZ proxy? | Event sender = `computeCrossChainProxyAddress(sender, 1)`; `authorizedProxies` names the sender | Live | Pass (E1, E2) |
| Did the L2 contract see the sequence the core returned? | L2 entry consumed for call hash `0x42358324…`; L1 `CallResult` returned `abi.encode(0)`; `nextSequence` now 1 | Live | Pass (E1, E2) |
| Does the published message sign into one the core accepts? | `SignPublishedMessage`, then `parseAndVerifyVM` | Live | Pass (E1, E3) |
| Is the signed body the one the event describes? | Rebuild from the post's receipt and block time with `cast` (above), compared with the signed copy | Live, static | Pass: same body and message id (E3 `step7-rebuild.txt`, rebuilt after the run) |
| Does the signer build the body the real guardians sign? | `test_fork_signerRebuildsTheBodyTheGuardiansSigned` on a mainnet fork (above) | Fork | Pass at `7584da3b` (45 passed, 0 skipped) |
| Did it settle? | Composer status; L2 block tags | Live | Posted at the run: `terminal`, `Committed`, L2 `safe` at the send's block. Final later: L2 `finalized` 686940 at 17:46:27 (E3) |
| Are the deployed contracts the reviewed sources? | Explorer exact-match verification, SHA-256 above | Live, static | Pass (E1, E2) |

Every result was read back from the chain; no independent replay of the L2 blocks was run.

## Operational changes

All transactions were sent from the shared test wallet 0 on the Lark staging network, as
authorized for this test. They added the stand-in core, the demo sender and two EEZ
proxies, and changed no existing contract's settings. The new contracts have no owner and hold no
funds, so nothing needs to be rolled back. The stand-in core accepts anything its test guardian
signs, so it must not be used outside tests.

## Open work and superseding evidence

| Unmet criterion / uncertainty | Impact | Next concrete check or action |
| --- | --- | --- |
| Closed: L2 `finalized` had not reached block 685140 when the run ended | – | Read at 17:46:27: L2 `finalized` 686940 (E3) |
| Real guardians signing an L2 message | Not possible on Lark, which has no Wormhole | Run on an EEZ L2 that settles on a network Wormhole watches |
| A receiver on Hydration | Nothing consumed the signed message | Build the Hydration receiver ([HYDRATION_SIDE.md](../../../bridge/HYDRATION_SIDE.md), H1–H7). The signed copy carries only the test guardian's signature, so only a receiver on a stand-in core that trusts that guardian accepts it, on a fresh Hydration test chain. On Hydration's real core, only a guardian-signed message passes |

## Corrections

Changed on 2026-12-14, after an independent check of this record against the chain and the
repository:

- **Findings, second bullet.** It said EEZ checks the L1 call's result against the value the L2
  entry returned before applying the call. EEZ runs the call first, then compares the rolling
  hash with the entry's proven one; the proofs tie the two values together.
- **Open work, last row.** It suggested relaying the test-signed copy to the Hydration receiver,
  which a receiver on Hydration's real core would reject.
- **Evidence.** The separate rebuild was cited as E3 but its output was not kept; it was run again
  and saved. The 16:32:47 block tags are marked as read live and not kept, and a later read shows
  the send's block finalized.
- **Smaller fixes:** the posting time, the post's two entries, the README version the run
  followed, the paths in the verified sources, the unidentified Lark revision, the authorization
  wording and the fork-test result.
- **Scripts changed after the run, by a review.** `SignPublishedMessage` now reads the emitter
  chain and the guardian set through public functions the tests call, and the block time through
  a cheatcode. `DeployWormholeSenderL2` lost a check that could not fail. `WormholeCores.sol`
  holds the core interface both scripts read. Their call shapes are unchanged: the run's commands
  still work, and with the run's test key the signer gives back the same signed copy, byte for
  byte.
