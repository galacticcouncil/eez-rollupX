//! Stored-block tracing uses the recorded origin, never the producer's latest
//! origin choice. Live evidence is a bounded restart-local cache, not an archive.
use super::{
    Arc, B256, BlockId, BlockingTaskGuard, CacheDB, Converter, Db, DebugApi, EezEthApiBuilder,
    EezEvmConfig, EthApi, EthApiError, GethTrace, LoadBlock, LoadTransaction, OwnedSemaphorePermit,
    RpcNodeCore, RpcResult, SimulationApi, SpawnBlocking, StateProvider, StateProviderDatabase,
    StateProviderFactory, TraceExt, WitnessHistory, execution_error, internal, rpc,
};
use alloy_consensus::BlockHeader as _;
use alloy_eips::BlockNumberOrTag;
use alloy_rpc_types_trace::geth::{GethDebugTracingOptions, TraceResult};
use eez_l1::L1BlockRef;
use eez_primitives::{Block, EezTxEnvelope};
use reth_primitives_traits::RecoveredBlock;

pub(super) struct HistoricalContext {
    pub evm_config: EezEvmConfig,
    pub parent_hash: B256,
    pub block_hash: B256,
}

pub(super) fn module<N>(
    inner: EthApi<N, Converter>,
    settings: EezEthApiBuilder,
    trace_guard: BlockingTaskGuard,
) -> jsonrpsee::RpcModule<()>
where
    N: RpcNodeCore<Primitives = eez_primitives::EezPrimitives, Evm = EezEvmConfig>,
{
    HistoricalRpc {
        inner,
        settings,
        trace_guard,
    }
    .into_rpc()
    .remove_context()
}

#[rpc(server, namespace = "debug")]
trait Historical {
    #[method(name = "traceTransaction")]
    async fn trace_transaction(
        &self,
        tx_hash: B256,
        opts: Option<GethDebugTracingOptions>,
    ) -> RpcResult<GethTrace>;
    #[method(name = "traceBlockByHash")]
    async fn trace_block_by_hash(
        &self,
        block_hash: B256,
        opts: Option<GethDebugTracingOptions>,
    ) -> RpcResult<Vec<TraceResult>>;
    #[method(name = "traceBlockByNumber")]
    async fn trace_block_by_number(
        &self,
        block_number: BlockNumberOrTag,
        opts: Option<GethDebugTracingOptions>,
    ) -> RpcResult<Vec<TraceResult>>;
}

struct HistoricalRpc<N: RpcNodeCore> {
    inner: EthApi<N, Converter>,
    settings: EezEthApiBuilder,
    trace_guard: BlockingTaskGuard,
}

impl<N: RpcNodeCore<Primitives = eez_primitives::EezPrimitives, Evm = EezEvmConfig>>
    HistoricalRpc<N>
{
    async fn permit(&self) -> Result<Arc<OwnedSemaphorePermit>, EthApiError> {
        self.trace_guard
            .clone()
            .acquire_owned()
            .await
            .map(Arc::new)
            .map_err(|_| EthApiError::InternalEthError)
    }

    async fn prepare(
        &self,
        block: Arc<RecoveredBlock<Block>>,
        permit: Arc<OwnedSemaphorePermit>,
    ) -> Result<DebugApi<SimulationApi<N>>, EthApiError> {
        if block.number() == 0 {
            return Err(EthApiError::GenesisNotTraceable);
        }
        let (_, correlations) =
            self.settings.state.as_ref().ok_or_else(|| {
                internal("L1 derivation is not configured for historical tracing")
            })?;
        if !correlations.is_ready() {
            return Err(internal("L1 derivation is still validating/catching up"));
        }
        let (reader, rules) = self
            .settings
            .historical_l1
            .as_ref()
            .ok_or_else(|| internal("historical trace L1 source is not configured"))?;
        let schedule = eez_evm::profile::schedule(self.inner.evm_config().chain_spec())
            .map_err(execution_error)?;
        // All local state reads run on Reth's blocking pool. Keep the aggregate
        // trace lease in this worker too when its async caller is cancelled.
        let lease = Arc::clone(&permit);
        let io = self
            .inner
            .acquire_owned_blocking_io()
            .await
            .map_err(|_| EthApiError::InternalEthError)?;
        let read_block = Arc::clone(&block);
        let prior = self
            .inner
            .spawn_blocking_io(move |inner| {
                let (_lease, _io) = (lease, io);
                let state = inner
                    .provider()
                    .state_by_block_hash(read_block.parent_hash())?;
                let mut db = CacheDB::new(Db::new(StateProviderDatabase::new(
                    state.into_evm_state_provider(),
                )));
                inner
                    .evm_config()
                    .history_state(&mut db)
                    .map_err(execution_error)
            })
            .await?;
        let through = recorded_endpoint(prior, &block)?;
        // Authenticate the source and both boundaries. This snapshot is owned
        // only by this trace, and is never published to the live deriver.
        let source = reader
            .derivation_source(schedule)
            .await
            .map_err(execution_error)?;
        source
            .canonical_header(L1BlockRef {
                number: prior.endpoint,
                hash: prior.endpoint_hash,
            })
            .await
            .map_err(execution_error)?;
        let prepared = source
            .prepare_history_with_lease(prior.endpoint, through, *rules, permit.clone())
            .await
            .map_err(execution_error)?;
        let evm_config = self
            .inner
            .evm_config()
            .clone()
            .with_l1_history(Arc::new(WitnessHistory(prepared.chain())))
            .map_err(execution_error)?;
        let api = SimulationApi {
            inner: self.inner.clone(),
            context: None,
            historical: Some(Arc::new(HistoricalContext {
                evm_config,
                parent_hash: block.parent_hash(),
                block_hash: block.hash(),
            })),
            trace_permit: Some(permit),
        };
        Ok(DebugApi::new(
            api,
            self.trace_guard.clone(),
            self.inner.io_task_spawner(),
            futures_util::stream::empty(),
        ))
    }

    async fn block(
        &self,
        at: BlockId,
        opts: GethDebugTracingOptions,
    ) -> Result<Vec<TraceResult>, EthApiError> {
        let permit = self.permit().await?;
        let block = self
            .inner
            .recovered_block(at)
            .await?
            .ok_or(EthApiError::TracingBlockNotFound(at))?;
        let hash = block.hash();
        let debug = self.prepare(block, permit).await?;
        execute_block(debug, hash.into(), opts).await
    }
}

/// A recorded import determines the exact required evidence range; omission
/// retains the authenticated parent. Never search for a newer producer origin.
fn recorded_endpoint(
    prior: eez_protocol::l1_history::HistoryState,
    block: &RecoveredBlock<Block>,
) -> Result<L1BlockRef, EthApiError> {
    if let Some(EezTxEnvelope::History(tx)) = block.body().transactions.first() {
        tx.validate().map_err(execution_error)?;
        let last = tx
            .blocks
            .last()
            .ok_or_else(|| internal("empty recorded history import"))?;
        if last.number < prior.endpoint {
            return Err(internal("recorded history origin regresses"));
        }
        Ok(L1BlockRef {
            number: last.number,
            hash: last.block_hash,
        })
    } else {
        Ok(L1BlockRef {
            number: prior.endpoint,
            hash: prior.endpoint_hash,
        })
    }
}

#[jsonrpsee::core::async_trait]
impl<N: RpcNodeCore<Primitives = eez_primitives::EezPrimitives, Evm = EezEvmConfig>>
    HistoricalServer for HistoricalRpc<N>
{
    async fn trace_transaction(
        &self,
        tx_hash: B256,
        opts: Option<GethDebugTracingOptions>,
    ) -> RpcResult<GethTrace> {
        let permit = self.permit().await?;
        let (_, block, _) = self
            .inner
            .transaction_and_block_and_maybe_bal(tx_hash)
            .await?
            .ok_or(EthApiError::TracingTransactionNotFound)?;
        let debug = self.prepare(block, permit).await?;
        Ok(execute_transaction(debug, tx_hash, opts.unwrap_or_default()).await?)
    }
    async fn trace_block_by_hash(
        &self,
        block_hash: B256,
        opts: Option<GethDebugTracingOptions>,
    ) -> RpcResult<Vec<TraceResult>> {
        Ok(self
            .block(block_hash.into(), opts.unwrap_or_default())
            .await?)
    }
    async fn trace_block_by_number(
        &self,
        block_number: BlockNumberOrTag,
        opts: Option<GethDebugTracingOptions>,
    ) -> RpcResult<Vec<TraceResult>> {
        Ok(self
            .block(block_number.into(), opts.unwrap_or_default())
            .await?)
    }
}

#[expect(
    clippy::manual_async_fn,
    reason = "prove Send before the async_trait boundary"
)]
fn execute_block<Eth: TraceExt>(
    debug: DebugApi<Eth>,
    at: BlockId,
    opts: GethDebugTracingOptions,
) -> impl std::future::Future<Output = Result<Vec<TraceResult>, Eth::Error>> + Send {
    async move { debug.debug_trace_block(at, opts).await }
}

#[expect(
    clippy::manual_async_fn,
    reason = "prove Send before the async_trait boundary"
)]
fn execute_transaction<Eth: TraceExt>(
    debug: DebugApi<Eth>,
    hash: B256,
    opts: GethDebugTracingOptions,
) -> impl std::future::Future<Output = Result<GethTrace, Eth::Error>> + Send {
    async move { debug.debug_trace_transaction(hash, opts).await }
}
