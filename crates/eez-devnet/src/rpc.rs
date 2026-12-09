//! Application RPC parsing, dispatch and Ethereum JSON responses.
use crate::Request;
use crate::engine::{Engine, LocalBlock, Revert};
use alloy_consensus::{Transaction, TxReceipt, Typed2718, transaction::TxHashRef};
use alloy_primitives::{Address, B256, Bytes, U256};
use evm2::evm::DynDatabase;
use eyre::{Result, bail, ensure};
use jsonrpsee::{RpcModule, types::ErrorObjectOwned};
use serde::de::DeserializeOwned;
use serde_json::{Value, json};
use tokio::sync::mpsc;

fn argument<T: DeserializeOwned>(params: &[Value], index: usize) -> Result<T> {
    Ok(serde_json::from_value(
        params
            .get(index)
            .cloned()
            .ok_or_else(|| eyre::eyre!("missing argument {index}"))?,
    )?)
}

pub(crate) fn error(error: eyre::Report) -> ErrorObjectOwned {
    if let Some(revert) = error.downcast_ref::<Revert>() {
        return ErrorObjectOwned::owned(3, "execution reverted", Some(json!(revert.output)));
    }
    ErrorObjectOwned::owned(-32000, error.to_string(), None::<Value>)
}

fn transaction(block: &LocalBlock) -> Option<Value> {
    let tx = block.tx.as_ref()?;
    // Alloy's envelope JSON already supplies typed fee/signature fields.
    let mut value = serde_json::to_value(tx.inner()).ok()?;
    let object = value.as_object_mut()?;
    object.insert("hash".into(), json!(tx.tx_hash()));
    object.insert("from".into(), json!(tx.signer()));
    object.insert("blockHash".into(), json!(block.header.hash_slow()));
    object.insert("blockNumber".into(), json!(U256::from(block.header.number)));
    object.insert("transactionIndex".into(), json!(U256::ZERO));
    Some(value)
}

fn logs(block: &LocalBlock) -> Vec<Value> {
    block.receipt.as_ref().map_or_else(Vec::new, |receipt| {
        receipt.logs().iter().enumerate().map(|(index,log)| json!({
            "address":log.address,"topics":log.topics(),"data":log.data.data,
            "blockHash":block.header.hash_slow(),"blockNumber":U256::from(block.header.number),
            "transactionHash":block.tx.as_ref().map(TxHashRef::tx_hash),
            "transactionIndex":"0x0","logIndex":U256::from(index),"removed":false,
        })).collect()
    })
}

fn block(engine: &Engine, selector: &Value, full: bool) -> Result<Value> {
    let Some(header) = engine.find_header(selector)? else {
        return Ok(Value::Null);
    };
    let mut value = serde_json::to_value(header)?;
    let local = engine
        .blocks
        .iter()
        .find(|b| b.header.number == header.number);
    if local.is_none() {
        // The source body is display data only; execution uses pinned RPC state, never these transaction objects.
        let value: Value = engine
            .remote
            .rpc
            .read("eth_getBlockByHash", json!([header.hash_slow(), full]))?;
        let supplied: alloy_consensus::Header = serde_json::from_value(value.clone())?;
        ensure!(
            supplied.hash_slow() == header.hash_slow(),
            "source changed fork anchor header"
        );
        return Ok(value);
    }
    value["stateRoot"] = json!(B256::ZERO);
    value["hash"] = json!(header.hash_slow());
    value["transactions"] = json!(
        local
            .into_iter()
            .filter_map(|b| {
                if full {
                    transaction(b)
                } else {
                    b.tx.as_ref().map(|tx| json!(tx.tx_hash()))
                }
            })
            .collect::<Vec<_>>()
    );
    value["uncles"] = json!([]);
    value["withdrawals"] = json!([]);
    value["totalDifficulty"] = json!(U256::ZERO);
    Ok(value)
}

pub(crate) fn receipt(block: &LocalBlock) -> Option<Value> {
    let tx = block.tx.as_ref()?;
    let receipt = block.receipt.as_ref()?;
    let fee = tx
        .inner()
        .effective_gas_price(block.header.base_fee_per_gas);
    Some(json!({
        "transactionHash":tx.tx_hash(),"transactionIndex":"0x0",
        "blockHash":block.header.hash_slow(),"blockNumber":U256::from(block.header.number),
        "from":tx.signer(),"to":tx.inner().to(),"contractAddress":block.contract,
        "cumulativeGasUsed":U256::from(receipt.cumulative_gas_used()),
        "gasUsed":U256::from(receipt.cumulative_gas_used()),
        "effectiveGasPrice":U256::from(fee),"type":U256::from(tx.inner().ty()),
        "status":if receipt.status(){"0x1"}else{"0x0"},
        "logs":logs(block),"logsBloom":receipt.bloom(),
    }))
}

pub(crate) fn dispatch(engine: &mut Engine, method: &str, params: &[Value]) -> Result<Value> {
    let (min, max) = match method {
        "eth_getBalance"
        | "eth_getTransactionCount"
        | "eth_getCode"
        | "eth_call"
        | "eth_estimateGas" => (1, 2),
        "eth_getStorageAt" => (2, 3),
        "eth_getBlockByNumber" | "eth_getBlockByHash" | "devnet_setBalance" => (2, 2),
        "eth_sendRawTransaction"
        | "eth_getTransactionReceipt"
        | "eth_getTransactionByHash"
        | "eth_getLogs"
        | "evm_revert" => (1, 1),
        _ => (0, 0),
    };
    ensure!(
        params.len() >= min && params.len() <= max,
        "unexpected argument count; state overrides are unsupported"
    );
    let selector = || params.get(1).cloned().unwrap_or(json!("latest"));
    match method {
        "web3_clientVersion" => Ok(json!(concat!("eez-devnet/", env!("CARGO_PKG_VERSION")))),
        "eth_chainId" => Ok(json!(U256::from(engine.chain_spec().chain.id()))),
        "net_version" => Ok(json!(engine.chain_spec().chain.id().to_string())),
        "net_listening" => Ok(json!(true)),
        "eth_syncing" => Ok(json!(false)),
        "eth_accounts" => Ok(json!([])),
        "eth_blockNumber" => Ok(json!(U256::from(engine.head().number))),
        "eth_gasPrice" => Ok(json!(
            U256::from(engine.head().base_fee_per_gas.unwrap_or_default())
                + U256::from(1_000_000_000)
        )),
        "eth_maxPriorityFeePerGas" => Ok(json!(U256::from(1_000_000_000))),
        "eth_getBalance" | "eth_getTransactionCount" | "eth_getCode" => {
            let address: Address = argument(params, 0)?;
            let mut db = engine.state(&selector())?;
            let info = db.get_account(&address)?.unwrap_or_default();
            match method {
                "eth_getBalance" => Ok(json!(info.balance)),
                "eth_getTransactionCount" => Ok(json!(U256::from(info.nonce))),
                _ => Ok(json!(
                    db.get_code_by_hash(&info.code_hash)?.original_bytes()
                )),
            }
        }
        "eth_getStorageAt" => {
            let mut db = engine.state(params.get(2).unwrap_or(&json!("latest")))?;
            let slot: U256 = argument(params, 1)?;
            Ok(json!(B256::from(
                db.get_storage(&argument(params, 0)?, &slot)?
            )))
        }
        "eth_call" => {
            let request = engine.prepare_call(&argument::<Value>(params, 0)?, &selector())?;
            Ok(json!(engine.call(&request, &selector())?))
        }
        "eth_estimateGas" => {
            let mut request = engine.prepare_call(&argument::<Value>(params, 0)?, &selector())?;
            engine.call(&request, &selector())?;
            let mut high = request.tx.gas_limit;
            let mut low = 20_999;
            // Every returned bound was actually executed successfully. Keep the
            // high bound on non-monotonic gas-sensitive contracts.
            while high.saturating_sub(low) > high / 100 + 1 {
                let middle = low + (high - low) / 2;
                request.tx.gas_limit = middle;
                if engine.call(&request, &selector()).is_ok() {
                    high = middle;
                } else {
                    low = middle;
                }
            }
            Ok(json!(U256::from(high)))
        }
        "eth_sendRawTransaction" => Ok(json!(
            engine.mine(Some(argument::<Bytes>(params, 0)?), None)?
        )),
        "eth_getTransactionReceipt" | "eth_getTransactionByHash" => {
            let hash: B256 = argument(params, 0)?;
            let local = engine
                .blocks
                .iter()
                .find(|b| b.tx.as_ref().is_some_and(|tx| *tx.tx_hash() == hash));
            Ok(local
                .and_then(|b| {
                    if method == "eth_getTransactionReceipt" {
                        receipt(b)
                    } else {
                        transaction(b)
                    }
                })
                .unwrap_or(Value::Null))
        }
        "eth_getBlockByNumber" => {
            block(engine, &argument::<Value>(params, 0)?, argument(params, 1)?)
        }
        "eth_getBlockByHash" => block(
            engine,
            &json!({"blockHash":argument::<B256>(params,0)?}),
            argument(params, 1)?,
        ),
        "eth_getLogs" => {
            let filter: Value = argument(params, 0)?;
            ensure!(
                filter.get("blockHash").is_none()
                    || (filter.get("fromBlock").is_none() && filter.get("toBlock").is_none()),
                "conflicting log block selectors"
            );
            let number = |value: Option<&Value>, default: u64| -> Result<u64> {
                match value {
                    None => Ok(default),
                    Some(v) if matches!(v.as_str(), Some("latest" | "pending")) => {
                        Ok(engine.head().number)
                    }
                    Some(v) => Ok(u64::try_from(serde_json::from_value::<U256>(v.clone())?)?),
                }
            };
            let from = number(filter.get("fromBlock"), engine.head().number)?;
            let to = number(filter.get("toBlock"), engine.head().number)?;
            ensure!(
                from > engine.remote.anchor.number || filter.get("blockHash").is_some(),
                "logs are available only for locally produced blocks"
            );
            let addresses: Option<Vec<Address>> = filter
                .get("address")
                .map(|v| {
                    if v.is_array() {
                        serde_json::from_value(v.clone())
                    } else {
                        serde_json::from_value(v.clone()).map(|a| vec![a])
                    }
                })
                .transpose()?;
            let topics: Vec<Value> = filter
                .get("topics")
                .cloned()
                .map(serde_json::from_value)
                .transpose()?
                .unwrap_or_default();
            ensure!(topics.len() <= 4, "at most four topic positions");
            let mut output = Vec::new();
            for block in &engine.blocks {
                if let Some(hash) = filter.get("blockHash") {
                    if *hash != json!(block.header.hash_slow()) {
                        continue;
                    }
                } else if block.header.number < from || block.header.number > to {
                    continue;
                }
                for log in logs(block) {
                    if addresses.as_ref().is_some_and(|addresses| {
                        !addresses.iter().any(|a| json!(a) == log["address"])
                    }) {
                        continue;
                    }
                    if topics.iter().enumerate().any(|(i, want)| {
                        !want.is_null()
                            && (log["topics"][i].is_null()
                                || if let Some(want) = want.as_array() {
                                    !want.contains(&log["topics"][i])
                                } else {
                                    *want != log["topics"][i]
                                })
                    }) {
                        continue;
                    }
                    output.push(log);
                }
            }
            Ok(json!(output))
        }
        "evm_mine" => {
            ensure!(
                params.is_empty(),
                "custom timestamps are not supported; EEZ uses its genesis schedule"
            );
            engine.mine(None, None)?;
            Ok(json!("0x0"))
        }
        "evm_snapshot" => Ok(json!(U256::from(engine.snapshot()?))),
        "evm_revert" => Ok(json!(
            engine.revert(u64::try_from(argument::<U256>(params, 0)?)?)
        )),
        "devnet_setBalance" => {
            engine.mine(None, Some((argument(params, 0)?, argument(params, 1)?)))?;
            Ok(json!(true))
        }
        "devnet_reset" => {
            ensure!(
                params.is_empty(),
                "reset retains the exact pinned source; restart to choose another source"
            );
            engine.reset();
            Ok(json!(true))
        }
        "devnet_info" => Ok(json!({
            "mode":"l2-fork","sourceChainId":engine.chain_spec().chain.id(),
            "forkBlockNumber":U256::from(engine.remote.anchor.number),"forkBlockHash":engine.remote.anchor.hash_slow(),
            "forkStateRoot":engine.remote.anchor.state_root,"localBlocks":engine.blocks.len(),
            "stateVerified":false,"localStateRoots":false,"settlement":false,"historyImports":false,"writes":"local-memory-only",
        })),
        _ => bail!("unsupported fork RPC method"),
    }
}

/// Register the application RPC surface against its single execution owner.
pub(crate) fn module(sender: mpsc::Sender<Request>) -> Result<RpcModule<mpsc::Sender<Request>>> {
    let mut module = RpcModule::new(sender);
    for method in [
        "web3_clientVersion",
        "eth_chainId",
        "net_version",
        "net_listening",
        "eth_syncing",
        "eth_accounts",
        "eth_blockNumber",
        "eth_gasPrice",
        "eth_maxPriorityFeePerGas",
        "eth_getBalance",
        "eth_getTransactionCount",
        "eth_getCode",
        "eth_getStorageAt",
        "eth_call",
        "eth_estimateGas",
        "eth_sendRawTransaction",
        "eth_getTransactionReceipt",
        "eth_getTransactionByHash",
        "eth_getBlockByNumber",
        "eth_getBlockByHash",
        "eth_getLogs",
        "evm_mine",
        "evm_snapshot",
        "evm_revert",
        "devnet_setBalance",
        "devnet_reset",
        "devnet_info",
    ] {
        module.register_async_method(method, move |params, sender, _| async move {
            // Ethereum clients omit params or send null for zero-argument methods.
            let params = params.parse::<Option<Vec<Value>>>()?.unwrap_or_default();
            let (reply, receiver) = tokio::sync::oneshot::channel();
            sender
                .try_send(Request {
                    method,
                    params,
                    reply,
                })
                .map_err(|_| {
                    ErrorObjectOwned::owned(-32005, "fork request queue full", None::<Value>)
                })?;
            receiver.await.map_err(|_| {
                ErrorObjectOwned::owned(-32603, "fork worker stopped", None::<Value>)
            })?
        })?;
    }
    Ok(module)
}
