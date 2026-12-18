//! Disposable local chain over a trusted RPC base. A candidate owns its
//! cache until execution and block finalization pass.

use std::{borrow::Cow, cell::Cell, collections::BTreeMap, rc::Rc, sync::Arc};

use alloy_consensus::transaction::TxHashRef;
use alloy_consensus::{Header, Transaction, TxLegacy, TxReceipt, Typed2718, proofs};
use alloy_eips::Decodable2718;
use alloy_primitives::{Address, B256, Bloom, Bytes, TxKind, U256};
use eez_evm::{EezEvmConfig, EezEvmTx, EezEvmTypes};
use eez_primitives::{EEZL2_ADDRESS, EezTxEnvelope, Receipt};
use eez_protocol::{
    l1_history::{HeaderChain, HeaderRules, WitnessHistory},
    l2::Schedule,
};
use evm2::{
    EvmFeatures, Inspector,
    evm::{CacheDB, Db, DynDatabase},
    interpreter::{Interpreter, Message, MessageResult},
};
use eyre::{Result, bail, ensure};
use reth_chainspec::ChainSpec;
use reth_evm::{BlockExecutor, BlockExecutorFactory, ConfigureEvm, NextBlockEnvAttributes};
use reth_evm_ethereum::EthBlockExecutionCtx;
use reth_primitives_traits::{Recovered, SignedTransaction};
use serde_json::{Value, json};

use crate::remote::{Remote, Rpc};

type Database = CacheDB<Db<Remote>>;

/// Parsed call fields, reusable across estimation attempts without JSON conversion.
#[derive(Clone, Debug)]
pub(crate) struct PreparedCall {
    pub(crate) caller: Address,
    pub(crate) tx: TxLegacy,
}

#[derive(Clone, Debug)]
pub(crate) struct LocalBlock {
    pub(crate) header: Header,
    pub(crate) tx: Option<Recovered<EezTxEnvelope>>,
    pub(crate) receipt: Option<Receipt>,
    pub(crate) contract: Option<Address>,
    pub(crate) cache: Option<Arc<evm2::evm::Cache>>,
}

#[derive(Clone, Debug)]
struct Snapshot {
    blocks: Vec<LocalBlock>,
    cache: evm2::evm::Cache,
}

pub(crate) struct Engine {
    pub(crate) remote: Remote,
    pub(crate) config: EezEvmConfig,
    pub(crate) db: Database,
    pub(crate) blocks: Vec<LocalBlock>,
    snapshots: BTreeMap<u64, Snapshot>,
    next_snapshot: u64,
}

/// A conservative boundary: even caught/reverted bridge probes require the
/// full Composer simulation. The observation survives EVM frame rollback.
#[derive(Clone)]
struct NoBridge(Rc<Cell<bool>>);
impl Inspector<EezEvmTypes> for NoBridge {
    fn inspector_config(&self) -> evm2::InspectorConfig {
        evm2::InspectorConfig::without_steps()
    }
    fn call(
        &mut self,
        _: &mut Interpreter<'_, '_, EezEvmTypes>,
        message: &mut Message<EezEvmTypes>,
    ) -> Option<MessageResult<EezEvmTypes>> {
        if message.call_target == EEZL2_ADDRESS || message.destination == EEZL2_ADDRESS {
            self.0.set(true);
        }
        None
    }
}

impl Engine {
    pub(crate) fn new(remote: Remote, l1: Rpc, genesis: alloy_genesis::Genesis) -> Result<Self> {
        let spec = Arc::new(eez_evm::profile::chain_spec(genesis)?);
        let chain: U256 = remote.rpc.read("eth_chainId", json!([]))?;
        ensure!(
            chain == U256::from(spec.chain.id()),
            "source chain ID differs from supplied genesis"
        );
        let source_genesis = remote.rpc.header("0x0", false)?;
        ensure!(
            source_genesis.hash_slow() == spec.genesis_header().hash_slow(),
            "source genesis differs from supplied genesis"
        );
        let schedule = eez_evm::profile::schedule(spec.as_ref())?;
        schedule.validate_position(&remote.anchor)?;
        let l1_chain: U256 = l1.read("eth_chainId", json!([]))?;
        ensure!(
            l1_chain == U256::from(schedule.config().l1_reference.chain_id),
            "L1 context chain ID differs from source profile"
        );
        let mut db = CacheDB::new(Db::new(remote.clone()));
        // Preserve the source's actionable state/transport error before
        // the production history validator maps storage failures to its contract.
        db.get_account(&eez_protocol::l1_history::HISTORY_ADDRESS)?;
        // Reading inherited state requires the production validator, but not a
        // current L1 view. Replace the empty source before any block executes.
        let config = EezEvmConfig::new(spec)
            .with_l1_history(Arc::new(WitnessHistory(Arc::new(HeaderChain::default()))))?;
        config.evm_env(&remote.anchor)?;
        let origin = config.history_state(&mut db)?;
        let header = l1.header(&origin.endpoint_hash.to_string(), true)?;
        ensure!(
            header.number == origin.endpoint,
            "L1 context number differs from authenticated L2 history"
        );
        ensure!(
            header.mix_hash == remote.anchor.mix_hash,
            "fork PREVRANDAO differs from inherited L1 context"
        );
        // One exact header, authenticated by the proven L2 history endpoint.
        // No new L1 headers are imported during this app fork.
        let rules = HeaderRules {
            london_block: header.base_fee_per_gas.map(|_| 0),
            shanghai_time: header.withdrawals_root.map(|_| 0),
            cancun_time: header.blob_gas_used.map(|_| 0),
            prague_time: header.requests_hash.map(|_| 0),
            amsterdam_time: header.block_access_list_hash.map(|_| 0),
            unsupported_time: None,
        };
        let mut chain = HeaderChain::default();
        chain.append(&[alloy_rlp::encode(&header).into()], &rules, 1)?;
        let config = config.with_l1_history(Arc::new(WitnessHistory(Arc::new(chain))))?;
        Ok(Self {
            remote,
            config,
            db,
            blocks: Vec::new(),
            snapshots: BTreeMap::new(),
            next_snapshot: 1,
        })
    }

    pub(crate) fn head(&self) -> &Header {
        self.blocks
            .last()
            .map_or(&self.remote.anchor, |b| &b.header)
    }
    pub(crate) fn chain_spec(&self) -> &Arc<ChainSpec> {
        self.config.chain_spec()
    }
    fn schedule(&self) -> Result<Schedule> {
        Ok(eez_evm::profile::schedule(self.chain_spec().as_ref())?)
    }

    fn candidate(&self) -> Database {
        let mut db = CacheDB::new(Db::new(self.remote.clone()));
        db.cache = self.db.cache.clone();
        db
    }

    /// State queries are deliberately limited to retained local heads and the
    /// exact fork anchor. Other remote blocks are never substituted silently.
    pub(crate) fn find_header(&self, selector: &Value) -> Result<Option<&Header>> {
        if matches!(selector.as_str(), Some("latest" | "pending")) {
            return Ok(Some(self.head()));
        }
        ensure!(
            !matches!(selector.as_str(), Some("safe" | "finalized")),
            "local blocks have no L1 finality; use latest"
        );
        let (hash, number) = if let Some(object) = selector.as_object() {
            ensure!(
                object
                    .keys()
                    .all(|key| matches!(key.as_str(), "blockHash" | "requireCanonical")),
                "unsupported block selector field"
            );
            (
                Some(serde_json::from_value::<B256>(
                    object
                        .get("blockHash")
                        .cloned()
                        .ok_or_else(|| eyre::eyre!("missing blockHash"))?,
                )?),
                None,
            )
        } else {
            (
                None,
                Some(u64::try_from(serde_json::from_value::<U256>(
                    selector.clone(),
                )?)?),
            )
        };
        let matches = |header: &Header| {
            hash.map_or_else(
                || number == Some(header.number),
                |hash| hash == header.hash_slow(),
            )
        };
        if matches(&self.remote.anchor) {
            return Ok(Some(&self.remote.anchor));
        }
        Ok(self
            .blocks
            .iter()
            .find(|block| matches(&block.header))
            .map(|block| &block.header))
    }

    pub(crate) fn selected_header(&self, selector: &Value) -> Result<&Header> {
        self.find_header(selector)?
            .ok_or_else(|| eyre::eyre!("state outside retained fork history"))
    }

    pub(crate) fn state(&self, selector: &Value) -> Result<Database> {
        let header = self.selected_header(selector)?;
        let mut db = CacheDB::new(Db::new(self.remote.clone()));
        if let Some(block) = self
            .blocks
            .iter()
            .find(|block| block.header.number == header.number)
        {
            db.cache = block
                .cache
                .as_ref()
                .ok_or_else(|| {
                    eyre::eyre!(
                        "local state was pruned; only the last 32 local states are retained"
                    )
                })?
                .as_ref()
                .clone();
        }
        Ok(db)
    }

    pub(crate) fn mine(
        &mut self,
        raw: Option<Bytes>,
        balance: Option<(Address, U256)>,
    ) -> Result<Option<B256>> {
        let tx = raw
            .map(|raw| {
                let tx = EezTxEnvelope::decode_2718_exact(&raw)?;
                ensure!(
                    matches!(tx.ty(), 0..=2),
                    "fork accepts signed ordinary legacy/2930/1559 transactions only"
                );
                ensure!(
                    tx.chain_id() == Some(self.chain_spec().chain.id()),
                    "signed transaction chain ID differs from fork"
                );
                ensure!(
                    tx.to() != Some(EEZL2_ADDRESS),
                    "cross-chain execution requires localnet or Lark"
                );
                let tx = tx
                    .try_into_recovered()
                    .map_err(|_| eyre::eyre!("invalid transaction signature"))?;
                if let Some(roles) = hydration_node::protocol_roles(self.chain_spec().as_ref())? {
                    ensure!(
                        hydration_node::block_rule_violation(
                            Some(roles),
                            [(tx.signer(), tx.inner())]
                        )
                        .is_none(),
                        "invalid Hydration transaction prefix"
                    );
                }
                Ok::<_, eyre::Report>(tx)
            })
            .transpose()?;
        ensure!(
            self.blocks.len() < 1024,
            "fork limit is 1024 local blocks; reset or restart the fork"
        );
        let parent = self.head().clone();
        let (_, timestamp) = self.schedule()?.next(&parent)?;
        let attributes = NextBlockEnvAttributes {
            timestamp,
            suggested_fee_recipient: parent.beneficiary,
            prev_randao: parent.mix_hash,
            gas_limit: parent.gas_limit,
            parent_beacon_block_root: Some(B256::ZERO),
            withdrawals: Some(Default::default()),
            extra_data: Bytes::from_static(b"eez-devnet"),
            slot_number: None,
        };
        let env = self.config.next_evm_env(&parent, &attributes)?;
        let mut db = self.candidate();
        if let Some((address, balance)) = balance {
            ensure!(
                address != eez_primitives::SYSTEM_ADDRESS && address != EEZL2_ADDRESS,
                "cannot fund reserved protocol accounts"
            );
            let mut info = db.get_account(&address)?.unwrap_or_default();
            info.balance = balance;
            db.insert_account_info(&address, info);
        }
        let bridge = Rc::new(Cell::new(false));
        let mut evm = self.config.evm_with_env(&mut db, env.clone());
        evm.set_inspector(NoBridge(bridge.clone()));
        let context = EthBlockExecutionCtx {
            tx_count_hint: Some(usize::from(tx.is_some())),
            parent_hash: parent.hash_slow(),
            parent_beacon_block_root: Some(B256::ZERO),
            ommers: &[],
            withdrawals: Some(Cow::Borrowed(&[])),
            extra_data: attributes.extra_data.clone(),
            slot_number: None,
        };
        let mut executor = self
            .config
            .block_executor_factory()
            .create_executor(evm, context);
        executor.apply_pre_execution_changes()?;
        let mut contract = None;
        if let Some(tx) = &tx {
            executor.execute_transaction_with_result_closure(tx.clone(), |result| {
                contract = result.created_address;
            })?;
        }
        let output = executor.finish()?;
        ensure!(
            !bridge.get(),
            "cross-chain execution requires localnet or Lark; local changes discarded"
        );
        // The block executor owns its transaction overlay. Publish its complete
        // final state only into this disposable candidate cache.
        for (address, account) in output.state.state() {
            if account.was_destroyed() {
                db.cache.storage.entry(*address).or_default().wipe();
            }
            db.cache.accounts.insert(*address, account.info.clone());
            for (slot, value) in &account.storage {
                db.insert_account_storage(address, slot, &value.present_value());
            }
        }
        db.cache.contracts.extend(output.state.contracts.clone());
        // Local app blocks are development identifiers, not consensus commitments.
        let state_root = B256::ZERO;
        let receipts: Vec<_> = output
            .receipts
            .iter()
            .map(TxReceipt::with_bloom_ref)
            .collect();
        let transactions: Vec<_> = tx.iter().map(|tx| tx.inner().clone()).collect();
        let mut header = parent;
        header.parent_hash = header.hash_slow();
        header.number += 1;
        header.timestamp = timestamp;
        header.state_root = state_root;
        header.transactions_root = proofs::calculate_transaction_root(&transactions);
        header.receipts_root = proofs::calculate_receipt_root(&receipts);
        header.logs_bloom = receipts.iter().fold(Bloom::ZERO, |b, r| b | r.bloom_ref());
        header.gas_used = output.gas_used;
        header.base_fee_per_gas = Some(env.block.basefee.to::<u64>());
        header.extra_data = attributes.extra_data;
        eez_protocol::l2::validate_header(&header)?;
        let hash = tx.as_ref().map(|tx| *tx.tx_hash());
        db.cache
            .block_hashes
            .insert(U256::from(header.number), header.hash_slow());
        println!(
            "[fork] block={} tx={} gas={}",
            header.number,
            hash.map_or_else(|| "empty".into(), |h| h.to_string()),
            header.gas_used
        );
        self.blocks.push(LocalBlock {
            header,
            tx,
            receipt: output.receipts.first().cloned(),
            contract,
            cache: Some(Arc::new(db.cache.clone())),
        });
        if self.blocks.len() > 32 {
            let index = self.blocks.len() - 33;
            self.blocks[index].cache = None;
        }
        self.db = db;
        Ok(hash)
    }

    pub(crate) fn prepare_call(&self, request: &Value, selector: &Value) -> Result<PreparedCall> {
        ensure!(request.is_object(), "call must be an object");
        ensure!(
            request
                .as_object()
                .is_some_and(|object| object.keys().all(|key| matches!(
                    key.as_str(),
                    "from"
                        | "to"
                        | "input"
                        | "data"
                        | "value"
                        | "gas"
                        | "nonce"
                        | "gasPrice"
                        | "maxFeePerGas"
                        | "maxPriorityFeePerGas"
                        | "chainId"
                        | "type"
                ))),
            "unsupported call field (state overrides, access lists and authorizations are unavailable)"
        );
        let header = self.selected_header(selector)?.clone();
        let mut db = self.state(selector)?;
        let from: Address = request
            .get("from")
            .cloned()
            .map(serde_json::from_value)
            .transpose()?
            .unwrap_or_default();
        let to: Option<Address> = request
            .get("to")
            .filter(|v| !v.is_null())
            .cloned()
            .map(serde_json::from_value)
            .transpose()?;
        ensure!(
            to != Some(EEZL2_ADDRESS),
            "cross-chain execution requires localnet or Lark"
        );
        ensure!(
            request.get("accessList").is_none() && request.get("authorizationList").is_none(),
            "call access/authorization lists are not supported"
        );
        if let (Some(data), Some(input)) = (request.get("data"), request.get("input")) {
            ensure!(data == input, "conflicting data and input");
        }
        let input: Bytes = request
            .get("input")
            .or_else(|| request.get("data"))
            .cloned()
            .map(serde_json::from_value)
            .transpose()?
            .unwrap_or_default();
        let gas: U256 = request
            .get("gas")
            .cloned()
            .map(serde_json::from_value)
            .transpose()?
            .unwrap_or(U256::from(
                header
                    .gas_limit
                    .min(alloy_eips::eip7825::MAX_TX_GAS_LIMIT_OSAKA),
            ));
        let gas = u64::try_from(gas)?;
        ensure!(gas <= header.gas_limit, "call gas exceeds block budget");
        let value: U256 = request
            .get("value")
            .cloned()
            .map(serde_json::from_value)
            .transpose()?
            .unwrap_or_default();
        let quantity = |field: &str| -> Result<Option<U256>> {
            Ok(request
                .get(field)
                .cloned()
                .map(serde_json::from_value)
                .transpose()?)
        };
        if let Some(chain_id) = quantity("chainId")? {
            ensure!(
                chain_id == U256::from(self.chain_spec().chain.id()),
                "call chain ID differs from fork"
            );
        }
        if let Some(ty) = quantity("type")? {
            ensure!(ty <= U256::from(2), "unsupported call type");
        }
        let price = quantity("gasPrice")?;
        let cap = quantity("maxFeePerGas")?;
        let tip = quantity("maxPriorityFeePerGas")?;
        ensure!(
            price.is_none() || (cap.is_none() && tip.is_none()),
            "conflicting call fee fields"
        );
        ensure!(
            tip.is_none() || cap.is_some(),
            "priority fee requires maxFeePerGas"
        );
        ensure!(
            tip.zip(cap).is_none_or(|(tip, cap)| tip <= cap),
            "priority fee exceeds fee cap"
        );
        let gas_price = price.unwrap_or_else(|| {
            cap.map_or(U256::ZERO, |cap| {
                cap.min(
                    U256::from(header.base_fee_per_gas.unwrap_or_default())
                        .saturating_add(tip.unwrap_or_default()),
                )
            })
        });
        let nonce = quantity("nonce")?
            .map(u64::try_from)
            .transpose()?
            .unwrap_or(db.get_account(&from)?.map_or(0, |info| info.nonce));
        let tx = TxLegacy {
            chain_id: Some(self.chain_spec().chain.id()),
            nonce,
            gas_price: u128::try_from(gas_price)?,
            gas_limit: gas,
            to: to.map_or(TxKind::Create, TxKind::Call),
            input,
            value,
        };
        Ok(PreparedCall { caller: from, tx })
    }

    pub(crate) fn call(&self, request: &PreparedCall, selector: &Value) -> Result<Bytes> {
        let header = self.selected_header(selector)?;
        let mut db = self.state(selector)?;
        let mut env = self.config.evm_env(header)?;
        eez_evm::disable_fee_charging(&mut env.version);
        env.version
            .features
            .remove(EvmFeatures::NONCE_CHECK | EvmFeatures::EIP3607 | EvmFeatures::BASE_FEE_CHECK);
        let bridge = Rc::new(Cell::new(false));
        let mut evm = self.config.evm_with_env(&mut db, env);
        evm.set_inspector(NoBridge(bridge.clone()));
        let tx = EezEvmTx::Ethereum(evm2::ethereum::TxEnvelope::Legacy(request.tx.clone()));
        let result = evm
            .transact(&Recovered::new_unchecked(tx, request.caller))?
            .result;
        ensure!(
            !bridge.get(),
            "cross-chain execution requires localnet or Lark"
        );
        if !result.is_success() {
            bail!(Revert {
                output: result.output
            });
        }
        Ok(result.output)
    }

    pub(crate) fn snapshot(&mut self) -> Result<u64> {
        ensure!(self.snapshots.len() < 16, "at most 16 live snapshots");
        let id = self.next_snapshot;
        self.next_snapshot = id
            .checked_add(1)
            .ok_or_else(|| eyre::eyre!("snapshot ID overflow"))?;
        self.snapshots.insert(
            id,
            Snapshot {
                blocks: self.blocks.clone(),
                cache: self.db.cache.clone(),
            },
        );
        Ok(id)
    }

    pub(crate) fn revert(&mut self, id: u64) -> bool {
        let Some(snapshot) = self.snapshots.remove(&id) else {
            return false;
        };
        self.blocks = snapshot.blocks;
        self.db.cache = snapshot.cache;
        self.snapshots.retain(|key, _| *key < id);
        true
    }

    pub(crate) fn reset(&mut self) {
        self.blocks.clear();
        self.snapshots.clear();
        self.db.cache = Default::default();
    }
}

#[derive(Debug, thiserror::Error)]
#[error("execution reverted")]
pub(crate) struct Revert {
    pub(crate) output: Bytes,
}
