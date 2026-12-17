//! Deterministic RPC source with independently built complete-state tries.
//! Execution assertions cover the real EEZ block executor, not a stock EVM.

use super::*;
use alloy_consensus::{Header, SignableTransaction, TxLegacy};
use alloy_eips::Encodable2718;
use alloy_genesis::GenesisAccount;
use alloy_network::TxSignerSync;
use alloy_primitives::{Address, B256, Bytes, U256};
use alloy_primitives::{TxKind, address, bytes, keccak256};
use alloy_signer_local::PrivateKeySigner;
use eez_primitives::{EEZL2_ADDRESS, EezTxEnvelope};
use evm2::evm::DynDatabase;
use jsonrpsee::RpcModule;
use reth_trie_common::{HashBuilder, Nibbles, TrieAccount};
use serde_json::json;
use std::{
    collections::BTreeMap,
    sync::{Arc, Mutex},
};

const USER: Address = address!("f39fd6e51aad88f6f4ce6ab8827279cfffb92266");
const APP: Address = Address::repeat_byte(0x33);
const COUNTER: Address = address!("0000000000000000000000000000000000000800");
const RECIPIENT: Address = Address::repeat_byte(0x44);

fn trie(mut leaves: Vec<(B256, Vec<u8>)>) -> B256 {
    leaves.sort_unstable_by_key(|(key, _)| *key);
    let mut builder = HashBuilder::default();
    for (key, value) in leaves {
        builder.add_leaf(Nibbles::unpack(key), &value);
    }
    builder.root()
}

fn complete(accounts: &BTreeMap<Address, GenesisAccount>) -> B256 {
    let mut leaves = Vec::new();
    for (address, account) in accounts {
        if account.nonce.unwrap_or_default() == 0
            && account.balance.is_zero()
            && account.code.as_ref().is_none_or(|c| c.is_empty())
        {
            continue;
        }
        let root = trie(
            account
                .storage
                .iter()
                .flat_map(|s| s.iter())
                .filter(|(_, v)| !v.is_zero())
                .map(|(k, v)| (keccak256(k), alloy_rlp::encode(U256::from_be_bytes(v.0))))
                .collect(),
        );
        leaves.push((
            keccak256(address),
            alloy_rlp::encode(TrieAccount {
                nonce: account.nonce.unwrap_or_default(),
                balance: account.balance,
                code_hash: keccak256(account.code.as_ref().map_or(&[][..], |code| code.as_ref())),
                storage_root: root,
            }),
        ));
    }
    trie(leaves)
}

#[derive(Clone)]
struct Source {
    genesis: alloy_genesis::Genesis,
    genesis_header: Header,
    anchor: Header,
    l1: Header,
    accounts: BTreeMap<Address, GenesisAccount>,
    calls: Arc<Mutex<Vec<(String, Value)>>>,
    corrupt: Arc<Mutex<Option<&'static str>>>,
}

impl Source {
    fn new() -> Self {
        let l1 = Header {
            timestamp: 100,
            mix_hash: B256::repeat_byte(9),
            ..Default::default()
        };
        let mut genesis: alloy_genesis::Genesis =
            serde_json::from_slice(include_bytes!("../../../genesis.dev.json")).unwrap();
        genesis.timestamp = 104;
        genesis.mix_hash = l1.mix_hash;
        genesis.config.extra_fields.insert("rollupX".into(),json!({
            "feeCollector":Address::repeat_byte(0x77),"blockIntervalSeconds":1,
            "syncIntervalBlocks":4,"historyUpdateOffset":2,
            "l1Reference":{"chainId":1337,"number":0,"hash":l1.hash_slow(),"timestamp":100,"prevRandao":l1.mix_hash},
        }));
        genesis.config.extra_fields.insert("hydration".into(),json!({
            "rulesVersion":1,"oracleUpdater":Address::repeat_byte(0x88),"peplKeeper":Address::repeat_byte(0x99),
        }));
        genesis.alloc.insert(
            COUNTER,
            GenesisAccount {
                nonce: Some(1),
                ..Default::default()
            },
        );
        let genesis_header = eez_evm::profile::chain_spec(genesis.clone())
            .unwrap()
            .genesis_header()
            .clone();
        let mut accounts = genesis.alloc.clone();
        accounts.get_mut(&COUNTER).unwrap().storage =
            Some([(B256::ZERO, B256::from(U256::from(777)))].into());
        accounts.insert(
            APP,
            GenesisAccount {
                nonce: Some(1),
                code: Some(bytes!("60005460005260206000f3")),
                storage: Some([(B256::ZERO, B256::from(U256::from(99)))].into()),
                ..Default::default()
            },
        );
        let root = complete(&accounts);
        let anchor = Header {
            number: 100,
            timestamp: 204,
            state_root: root,
            ..genesis_header.clone()
        };
        Self {
            genesis,
            genesis_header,
            anchor,
            l1,
            accounts,
            calls: Default::default(),
            corrupt: Default::default(),
        }
    }

    fn respond(&self, method: &str, params: Value, l1: bool) -> Result<Value, ErrorObjectOwned> {
        self.calls
            .lock()
            .unwrap()
            .push((method.into(), params.clone()));
        let error = || ErrorObjectOwned::owned(-32000, "fixture source failure", None::<Value>);
        let header = |h: &Header| {
            let mut value = serde_json::to_value(h).unwrap();
            value["hash"] = json!(h.hash_slow());
            value
        };
        match method {
            "eth_chainId" => Ok(json!(U256::from(if l1 {
                1337
            } else {
                self.genesis.config.chain_id
            }))),
            "eth_getBlockByNumber" => Ok(header(if l1 {
                &self.l1
            } else if params[0] == "0x0" {
                &self.genesis_header
            } else {
                &self.anchor
            })),
            "eth_getBlockByHash" => {
                let expected = if l1 { &self.l1 } else { &self.anchor };
                if params[0] != json!(expected.hash_slow()) {
                    return Err(error());
                }
                Ok(header(expected))
            }
            "eth_getBalance" | "eth_getTransactionCount" | "eth_getStorageAt" => {
                assert_eq!(
                    params[if method == "eth_getStorageAt" { 2 } else { 1 }],
                    json!({"blockHash":self.anchor.hash_slow(),"requireCanonical":true})
                );
                if *self.corrupt.lock().unwrap() == Some("unavailable") {
                    return Err(error());
                }
                let address: Address = serde_json::from_value(params[0].clone()).unwrap();
                let account = self.accounts.get(&address);
                Ok(match method {
                    "eth_getBalance" => json!(account.map_or(U256::ZERO, |a| a.balance)),
                    "eth_getTransactionCount" => json!(U256::from(
                        account.and_then(|a| a.nonce).unwrap_or_default()
                    )),
                    _ => {
                        let slot: B256 = serde_json::from_value(params[1].clone()).unwrap();
                        json!(
                            account
                                .and_then(|a| a.storage.as_ref())
                                .and_then(|s| s.get(&slot))
                                .copied()
                                .unwrap_or_default()
                        )
                    }
                })
            }
            "eth_getCode" => {
                assert_eq!(
                    params[1],
                    json!({"blockHash":self.anchor.hash_slow(),"requireCanonical":true})
                );
                let address: Address = serde_json::from_value(params[0].clone()).unwrap();
                if *self.corrupt.lock().unwrap() == Some("code") {
                    return Ok(json!(bytes!("ff")));
                }
                Ok(json!(
                    self.accounts
                        .get(&address)
                        .and_then(|a| a.code.clone())
                        .unwrap_or_default()
                ))
            }
            _ => panic!("source received forbidden method {method}"),
        }
    }

    async fn server(&self, l1: bool) -> (String, jsonrpsee::server::ServerHandle) {
        let server = ServerBuilder::default().build("127.0.0.1:0").await.unwrap();
        let address = server.local_addr().unwrap();
        let mut module = RpcModule::new(self.clone());
        for method in [
            "eth_chainId",
            "eth_getBlockByNumber",
            "eth_getBlockByHash",
            "eth_getBalance",
            "eth_getTransactionCount",
            "eth_getStorageAt",
            "eth_getCode",
        ] {
            module
                .register_method(method, move |params, context, _| {
                    context.respond(method, params.parse::<Value>()?, l1)
                })
                .unwrap();
        }
        (format!("http://{address}"), server.start(module))
    }
}

fn signed(engine: &Engine, nonce: u64, to: TxKind, input: Bytes, value: u64) -> Bytes {
    let signer: PrivateKeySigner =
        "ac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
            .parse()
            .unwrap();
    let mut tx = TxLegacy {
        chain_id: Some(engine.chain_spec().chain.id()),
        nonce,
        gas_price: engine
            .head()
            .next_block_base_fee(eez_protocol::l2::BASE_FEE_PARAMS)
            .unwrap()
            .into(),
        gas_limit: 500_000,
        to,
        input,
        value: U256::from(value),
    };
    let signature = signer.sign_transaction_sync(&mut tx).unwrap();
    EezTxEnvelope::from(tx.into_signed(signature))
        .encoded_2718()
        .into()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn inherited_state_real_hydration_execution_local_blocks_and_reset() {
    let source = Source::new();
    let (url, server) = source.server(false).await;
    let (l1, l1_server) = source.server(true).await;
    let rpc = Rpc::new(&url).unwrap();
    let l1 = Rpc::new(&l1).unwrap();
    let copy = source.clone();
    tokio::task::spawn_blocking(move || {
        let mut engine = Engine::new(
            Remote::new(rpc, copy.anchor.clone()),
            l1,
            copy.genesis.clone(),
        )
        .unwrap();
        let call = |to: Address, input: Bytes| json!({"to":to,"data":input});
        assert_eq!(
            dispatch(
                &mut engine,
                "eth_call",
                &[call(APP, Bytes::new()), json!("latest")]
            )
            .unwrap(),
            json!(B256::from(U256::from(99)))
        );
        assert_eq!(
            dispatch(
                &mut engine,
                "eth_call",
                &[call(COUNTER, bytes!("6d4ce63c")), json!("latest")]
            )
            .unwrap(),
            json!(B256::from(U256::from(777)))
        );
        assert!(engine.blocks.is_empty());
        // Queries share selection, while missing blocks retain their RPC null
        // response and missing execution state remains an explicit error.
        assert!(engine.find_header(&json!("0x65")).unwrap().is_none());
        assert!(engine.selected_header(&json!("0x65")).is_err());
        assert_eq!(
            dispatch(
                &mut engine,
                "eth_getBlockByNumber",
                &[json!("0x65"), json!(false)]
            )
            .unwrap(),
            Value::Null
        );
        assert_eq!(
            engine
                .selected_header(&json!({"blockHash":copy.anchor.hash_slow()}))
                .unwrap(),
            &copy.anchor
        );
        let nonce = copy.accounts[&USER].nonce.unwrap_or_default();
        let snapshot = engine.snapshot().unwrap();
        let raw = signed(&engine, nonce, TxKind::Call(RECIPIENT), Bytes::new(), 7);
        let hash = engine.mine(Some(raw), None).unwrap().unwrap();
        assert_eq!(
            engine.db.get_account(&RECIPIENT).unwrap().unwrap().balance,
            U256::from(7)
        );
        assert_eq!(
            engine.db.get_account(&USER).unwrap().unwrap().nonce,
            nonce + 1
        );
        assert_eq!(
            receipt(engine.blocks.last().unwrap()).unwrap()["gasUsed"],
            "0x5208"
        );
        assert_eq!(
            dispatch(&mut engine, "eth_getTransactionReceipt", &[json!(hash)]).unwrap()["status"],
            "0x1"
        );
        let raw = signed(
            &engine,
            nonce + 1,
            TxKind::Call(COUNTER),
            bytes!("d09de08a"),
            0,
        );
        engine.mine(Some(raw), None).unwrap();
        assert_eq!(
            engine.db.get_storage(&COUNTER, &U256::ZERO).unwrap(),
            U256::from(778)
        );
        // A newly deployed contract persists code/storage across local blocks.
        let raw = signed(
            &engine,
            nonce + 2,
            TxKind::Create,
            bytes!("6063600055600b6011600039600b6000f360005460005260206000f3"),
            0,
        );
        engine.mine(Some(raw), None).unwrap();
        let address = engine.blocks.last().unwrap().contract.unwrap();
        assert_eq!(
            dispatch(
                &mut engine,
                "eth_call",
                &[call(address, Bytes::new()), json!("latest")]
            )
            .unwrap(),
            json!(B256::from(U256::from(99)))
        );
        // Estimate must work without changing balances, nonce or head.
        let head = engine.head().clone();
        let gas = dispatch(
            &mut engine,
            "eth_estimateGas",
            &[json!({"from":USER,"to":RECIPIENT,"value":"0x1"})],
        )
        .unwrap();
        assert!(serde_json::from_value::<U256>(gas).unwrap() >= U256::from(21_000));
        assert_eq!(engine.head(), &head);
        assert!(engine.revert(snapshot));
        assert!(engine.blocks.is_empty());
        assert_eq!(
            engine.db.get_storage(&COUNTER, &U256::ZERO).unwrap(),
            U256::from(777)
        );
        engine
            .mine(None, Some((RECIPIENT, U256::from(123))))
            .unwrap();
        engine.reset();
        assert_eq!(engine.head(), &copy.anchor);
        assert_eq!(engine.db.get_account(&RECIPIENT).unwrap(), None);
        assert!(
            dispatch(
                &mut engine,
                "eth_call",
                &[call(EEZL2_ADDRESS, Bytes::new())]
            )
            .unwrap_err()
            .to_string()
            .contains("cross-chain")
        );
    })
    .await
    .unwrap();
    server.stop().unwrap();
    l1_server.stop().unwrap();
    assert!(
        source
            .calls
            .lock()
            .unwrap()
            .iter()
            .all(|(m, _)| m != "eth_sendRawTransaction" && m != "eth_getProof")
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn failed_admission_nested_bridge_and_missing_source_never_commit() {
    let mut source = Source::new();
    // Contract catches the bridge call's failure and returns successfully.
    // The local fork still refuses the whole operation before publishing it.
    let mut code = hex_code("6000600060006000600073");
    code.extend_from_slice(EEZL2_ADDRESS.as_slice());
    code.extend_from_slice(&hex_code("5af15000"));
    source.accounts.get_mut(&APP).unwrap().code = Some(code.into());
    source.anchor.state_root = complete(&source.accounts);
    let (url, server) = source.server(false).await;
    let (l1, l1_server) = source.server(true).await;
    let rpc = Rpc::new(&url).unwrap();
    let l1 = Rpc::new(&l1).unwrap();
    let copy = source.clone();
    tokio::task::spawn_blocking(move || {
        let mut engine = Engine::new(
            Remote::new(rpc, copy.anchor.clone()),
            l1,
            copy.genesis.clone(),
        )
        .unwrap();
        let nonce = copy.accounts[&USER].nonce.unwrap_or_default();
        let before = engine.head().clone();
        let raw = signed(&engine, nonce + 9, TxKind::Call(RECIPIENT), Bytes::new(), 0);
        assert!(
            engine
                .mine(Some(raw), None)
                .unwrap_err()
                .to_string()
                .contains("nonce")
        );
        let raw = signed(&engine, nonce, TxKind::Call(APP), Bytes::new(), 0);
        assert!(
            engine
                .mine(Some(raw), None)
                .unwrap_err()
                .to_string()
                .contains("cross-chain")
        );
        assert!(
            dispatch(&mut engine, "eth_call", &[json!({"to": APP})])
                .unwrap_err()
                .to_string()
                .contains("cross-chain")
        );
        *copy.corrupt.lock().unwrap() = Some("unavailable");
        let raw = signed(
            &engine,
            nonce,
            TxKind::Call(Address::repeat_byte(0x55)),
            Bytes::new(),
            0,
        );
        assert!(engine.mine(Some(raw), None).is_err());
        assert_eq!(engine.head(), &before);
        assert!(engine.blocks.is_empty());
        *copy.corrupt.lock().unwrap() = None;
        assert_eq!(engine.db.get_account(&USER).unwrap().unwrap().nonce, nonce);
        // A genuine EVM revert is an included failed receipt, with nonce/gas
        // effects. An admission/source failure above is not a failed receipt.
        let raw = signed(
            &engine,
            nonce,
            TxKind::Create,
            bytes!("6005600c60003960056000f360006000fd"),
            0,
        );
        engine.mine(Some(raw), None).unwrap();
        let target = engine.blocks.last().unwrap().contract.unwrap();
        let raw = signed(&engine, nonce + 1, TxKind::Call(target), Bytes::new(), 0);
        engine.mine(Some(raw), None).unwrap();
        assert_eq!(
            receipt(engine.blocks.last().unwrap()).unwrap()["status"],
            "0x0"
        );
        assert_eq!(
            engine.db.get_account(&USER).unwrap().unwrap().nonce,
            nonce + 2
        );
        assert!(
            dispatch(
                &mut engine,
                "eth_call",
                &[json!({"to": RECIPIENT}), json!("latest"), json!({})]
            )
            .is_err()
        );
    })
    .await
    .unwrap();
    server.stop().unwrap();
    l1_server.stop().unwrap();
}

fn hex_code(code: &str) -> Vec<u8> {
    code.parse::<Bytes>().unwrap().to_vec()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn http_server_signed_transaction_snapshot_and_clean_shutdown() {
    let source = Source::new();
    let (url, source_server) = source.server(false).await;
    let (l1, l1_server) = source.server(true).await;
    let directory = tempfile::tempdir().unwrap();
    let genesis = directory.path().join("genesis.json");
    std::fs::write(&genesis, serde_json::to_vec(&source.genesis).unwrap()).unwrap();
    let (ready_send, ready_recv) = tokio::sync::oneshot::channel();
    let (stop_send, stop_recv) = tokio::sync::oneshot::channel();
    let server = tokio::spawn(run(
        Args {
            fork_url: url,
            l1_url: l1,
            chain_config: genesis,
            fork_block: "safe".into(),
            port: 0,
        },
        async {
            stop_recv.await.unwrap();
            Ok(())
        },
        move |address| {
            ready_send.send(address).unwrap();
        },
    ));
    let address = tokio::time::timeout(std::time::Duration::from_secs(10), ready_recv)
        .await
        .unwrap()
        .unwrap();
    let client = reqwest::Client::new();
    for params in [
        None,
        Some(Value::Null),
        Some(json!([])),
        Some(json!({})),
        Some(json!([1])),
    ] {
        let mut payload = json!({"jsonrpc":"2.0","id":1,"method":"eth_chainId"});
        if let Some(params) = &params {
            payload["params"] = params.clone();
        }
        let response: Value = client
            .post(format!("http://{address}"))
            .json(&payload)
            .send()
            .await
            .unwrap()
            .json()
            .await
            .unwrap();
        if params
            .as_ref()
            .is_none_or(|p| p.is_null() || *p == json!([]))
        {
            assert_eq!(
                response["result"],
                json!(U256::from(source.genesis.config.chain_id)),
                "{response}"
            );
        } else {
            assert!(
                response.get("error").is_some(),
                "unexpectedly accepted {payload}"
            );
        }
    }
    let rpc = async |method: &str, params: Value| -> Value {
        let value: Value = client
            .post(format!("http://{address}"))
            .json(&json!({"jsonrpc":"2.0","id":1,"method":method,"params":params}))
            .send()
            .await
            .unwrap()
            .json()
            .await
            .unwrap();
        assert!(value.get("error").is_none(), "{method}: {value}");
        value["result"].clone()
    };
    assert_eq!(
        rpc("eth_chainId", json!([])).await,
        json!(U256::from(source.genesis.config.chain_id))
    );
    let snapshot = rpc("evm_snapshot", json!([])).await;
    let signer: PrivateKeySigner =
        "ac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
            .parse()
            .unwrap();
    let mut tx = alloy_consensus::TxEip1559 {
        chain_id: source.genesis.config.chain_id,
        nonce: 0,
        gas_limit: 100_000,
        max_fee_per_gas: 2_000_000_000,
        max_priority_fee_per_gas: 100_000_000,
        to: TxKind::Call(RECIPIENT),
        value: U256::from(5),
        ..Default::default()
    };
    let signature = signer.sign_transaction_sync(&mut tx).unwrap();
    let envelope = EezTxEnvelope::from(tx.into_signed(signature));
    let hash = rpc(
        "eth_sendRawTransaction",
        json!([Bytes::from(envelope.encoded_2718())]),
    )
    .await;
    let receipt = rpc("eth_getTransactionReceipt", json!([hash])).await;
    assert_eq!(receipt["status"], "0x1");
    assert_eq!(receipt["type"], "0x2");
    let block = rpc("eth_getBlockByNumber", json!(["latest", true])).await;
    assert_eq!(block["transactions"][0]["hash"], hash);
    assert_eq!(
        rpc("eth_getBalance", json!([RECIPIENT, "latest"])).await,
        "0x5"
    );
    assert_eq!(rpc("evm_revert", json!([snapshot])).await, true);
    assert_eq!(rpc("eth_blockNumber", json!([])).await, "0x64");
    assert_eq!(
        rpc("eth_getTransactionReceipt", json!([hash])).await,
        Value::Null
    );
    stop_send.send(()).unwrap();
    tokio::time::timeout(std::time::Duration::from_secs(5), server)
        .await
        .unwrap()
        .unwrap()
        .unwrap();
    source_server.stop().unwrap();
    l1_server.stop().unwrap();
    assert!(
        source
            .calls
            .lock()
            .unwrap()
            .iter()
            .all(|(m, _)| m != "eth_sendRawTransaction" && m != "eth_getProof")
    );
}
