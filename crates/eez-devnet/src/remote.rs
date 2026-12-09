//! Read-only, hash-pinned RPC state trusted for this disposable development fork.

use std::{
    collections::BTreeMap,
    sync::{Arc, Mutex},
    time::Duration,
};

use alloy_consensus::Header;
use alloy_primitives::{Address, B256, Bytes, U256, keccak256};
use evm2::{
    bytecode::Bytecode,
    evm::{AccountInfo, Database},
};
use eyre::{Result, bail, ensure};
use serde::de::DeserializeOwned;
use serde_json::{Value, json};

#[derive(Clone)]
pub(crate) struct Rpc {
    url: reqwest::Url,
    client: reqwest::Client,
    runtime: tokio::runtime::Handle,
}

impl std::fmt::Debug for Rpc {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        formatter.write_str("Rpc(<redacted endpoint>)")
    }
}

impl Rpc {
    pub(crate) fn new(url: &str) -> Result<Self> {
        let url = reqwest::Url::parse(url)?;
        ensure!(
            matches!(url.scheme(), "http" | "https"),
            "source must use HTTP(S)"
        );
        Ok(Self {
            url,
            client: reqwest::Client::builder()
                .timeout(Duration::from_secs(20))
                .redirect(reqwest::redirect::Policy::none())
                .build()?,
            runtime: tokio::runtime::Handle::current(),
        })
    }

    /// Only call from the single blocking owner. Redirects and writes are forbidden.
    pub(crate) fn read<T: DeserializeOwned>(&self, method: &str, params: Value) -> Result<T> {
        ensure!(
            matches!(
                method,
                "eth_chainId"
                    | "eth_getBlockByNumber"
                    | "eth_getBlockByHash"
                    | "eth_getBalance"
                    | "eth_getTransactionCount"
                    | "eth_getStorageAt"
                    | "eth_getCode"
            ),
            "source RPC method is not read-only"
        );
        self.runtime.block_on(async {
            let response = self.client.post(self.url.clone())
                .json(&json!({"jsonrpc":"2.0", "id":1, "method":method, "params":params}))
                .send().await.map_err(|_| eyre::eyre!("source transport failed"))?
                .error_for_status().map_err(|_| eyre::eyre!("source HTTP request failed"))?;
            // Bound cache/bytecode responses even when Content-Length is absent.
            let mut response = response;
            let mut bytes = Vec::new();
            while let Some(chunk) = response.chunk().await.map_err(|_|eyre::eyre!("source response transport failed"))? {
                ensure!(bytes.len() + chunk.len() <= 16 * 1024 * 1024, "source response exceeds 16 MiB");
                bytes.extend_from_slice(&chunk);
            }
            let value: Value = serde_json::from_slice(&bytes)?;
            if let Some(error) = value.get("error") {
                // Include only the standard code, never authenticated URLs or source diagnostics.
                bail!("source {method} failed (code {}); pinned historical state must remain available", error["code"]);
            }
            let result = value.get("result").ok_or_else(|| eyre::eyre!("source omitted result"))?;
            ensure!(!result.is_null(), "source {method} returned no result");
            Ok(serde_json::from_value(result.clone())?)
        })
    }

    pub(crate) fn header(&self, selector: &str, by_hash: bool) -> Result<Header> {
        let method = if by_hash {
            "eth_getBlockByHash"
        } else {
            "eth_getBlockByNumber"
        };
        let value: Value = self.read(method, json!([selector, false]))?;
        let header: Header = serde_json::from_value(value.clone())?;
        let hash: B256 = serde_json::from_value(value["hash"].clone())?;
        ensure!(header.hash_slow() == hash, "source header hash mismatch");
        if by_hash {
            ensure!(
                selector.parse::<B256>()? == hash,
                "source returned another block"
            );
        }
        Ok(header)
    }
}

#[derive(Default, Debug)]
struct RemoteCache {
    code: BTreeMap<B256, Bytecode>,
    accounts: BTreeMap<Address, Option<AccountInfo>>,
    slots: BTreeMap<(Address, U256), U256>,
    ancestors: BTreeMap<u64, Header>,
}

#[derive(Clone, Debug)]
pub(crate) struct Remote {
    pub(crate) rpc: Rpc,
    pub(crate) anchor: Header,
    cache: Arc<Mutex<RemoteCache>>,
}

#[derive(Debug, thiserror::Error)]
#[error("fork state unavailable: {0}")]
pub(crate) struct StateError(String);

impl From<eyre::Report> for StateError {
    fn from(error: eyre::Report) -> Self {
        Self(error.to_string())
    }
}

impl Remote {
    pub(crate) fn new(rpc: Rpc, anchor: Header) -> Self {
        let mut cache = RemoteCache::default();
        cache.ancestors.insert(anchor.number, anchor.clone());
        Self {
            rpc,
            anchor,
            cache: Arc::new(Mutex::new(cache)),
        }
    }

    pub(crate) fn selector(&self) -> Value {
        json!({"blockHash":self.anchor.hash_slow(), "requireCanonical":true})
    }

    pub(crate) fn account(&mut self, address: Address) -> Result<Option<AccountInfo>> {
        if let Some(info) = self
            .cache
            .lock()
            .map_err(|_| eyre::eyre!("fork cache lock poisoned"))?
            .accounts
            .get(&address)
        {
            return Ok(info.clone());
        }
        let balance: U256 = self
            .rpc
            .read("eth_getBalance", json!([address, self.selector()]))?;
        let nonce: U256 = self
            .rpc
            .read("eth_getTransactionCount", json!([address, self.selector()]))?;
        let bytes: Bytes = self
            .rpc
            .read("eth_getCode", json!([address, self.selector()]))?;
        let code_hash = keccak256(&bytes);
        let info = if balance.is_zero() && nonce.is_zero() && bytes.is_empty() {
            None
        } else {
            Some(AccountInfo {
                balance,
                nonce: u64::try_from(nonce)?,
                code_hash,
                ..Default::default()
            })
        };
        let mut cache = self
            .cache
            .lock()
            .map_err(|_| eyre::eyre!("fork cache lock poisoned"))?;
        cache.code.insert(code_hash, Bytecode::from_stored(bytes));
        cache.accounts.insert(address, info.clone());
        Ok(info)
    }

    pub(crate) fn storage(&mut self, address: Address, slot: U256) -> Result<U256> {
        if let Some(value) = self
            .cache
            .lock()
            .map_err(|_| eyre::eyre!("fork cache lock poisoned"))?
            .slots
            .get(&(address, slot))
        {
            return Ok(*value);
        }
        let value: B256 = self.rpc.read(
            "eth_getStorageAt",
            json!([address, B256::from(slot), self.selector()]),
        )?;
        let value = U256::from_be_bytes(value.0);
        self.cache
            .lock()
            .map_err(|_| eyre::eyre!("fork cache lock poisoned"))?
            .slots
            .insert((address, slot), value);
        Ok(value)
    }

    pub(crate) fn code(&mut self, hash: B256) -> Result<Bytecode> {
        if hash == keccak256([]) {
            return Ok(Bytecode::default());
        }
        self.cache
            .lock()
            .map_err(|_| eyre::eyre!("fork cache lock poisoned"))?
            .code
            .get(&hash)
            .cloned()
            .ok_or_else(|| eyre::eyre!("code was not loaded with its account"))
    }

    pub(crate) fn ancestor(&mut self, number: u64) -> Result<B256> {
        ensure!(
            number <= self.anchor.number,
            "remote ancestor is newer than fork"
        );
        ensure!(
            self.anchor.number - number <= 256,
            "remote ancestor outside BLOCKHASH window"
        );
        let mut child = {
            let cache = self
                .cache
                .lock()
                .map_err(|_| eyre::eyre!("fork cache lock poisoned"))?;
            if let Some(header) = cache.ancestors.get(&number) {
                return Ok(header.hash_slow());
            }
            cache
                .ancestors
                .range(number..)
                .next()
                .map(|(_, h)| h.clone())
                .ok_or_else(|| eyre::eyre!("missing fork ancestry"))?
        };
        while child.number > number {
            let parent = self.rpc.header(&child.parent_hash.to_string(), true)?;
            ensure!(
                parent.number.checked_add(1) == Some(child.number),
                "nonconsecutive source ancestry"
            );
            self.cache
                .lock()
                .map_err(|_| eyre::eyre!("fork cache lock poisoned"))?
                .ancestors
                .insert(parent.number, parent.clone());
            child = parent;
        }
        Ok(child.hash_slow())
    }
}

impl Database for Remote {
    type Error = StateError;
    fn get_account(&mut self, address: &Address) -> Result<Option<AccountInfo>, Self::Error> {
        Ok(self.account(*address)?)
    }
    fn get_code_by_hash(&mut self, hash: &B256) -> Result<Bytecode, Self::Error> {
        Ok(self.code(*hash)?)
    }
    fn get_storage(&mut self, address: &Address, slot: &U256) -> Result<U256, Self::Error> {
        Ok(self.storage(*address, *slot)?)
    }
    fn get_block_hash(&mut self, number: &U256) -> Result<B256, Self::Error> {
        let number =
            u64::try_from(*number).map_err(|_| StateError("block number exceeds uint64".into()))?;
        Ok(self.ancestor(number)?)
    }
}
