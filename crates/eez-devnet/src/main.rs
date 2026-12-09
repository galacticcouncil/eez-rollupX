//! Native, disposable L2-only application fork. No P2P, Composer, signer or
//! settlement tasks are started. Ctrl+C closes the foreground RPC server.

mod engine;
mod remote;
mod rpc;
#[cfg(test)]
mod tests;

use std::{
    net::{IpAddr, Ipv4Addr, SocketAddr},
    path::PathBuf,
};

use clap::Parser;
use engine::Engine;
use eyre::Result;
use jsonrpsee::{server::ServerBuilder, types::ErrorObjectOwned};
use remote::{Remote, Rpc};
#[cfg(test)]
use rpc::receipt;
use rpc::{dispatch, error};
use serde_json::Value;
use tokio::sync::mpsc;

#[derive(Parser)]
#[command(
    version,
    about = "Disposable native L2 fork using EEZ/Hydration execution"
)]
struct Args {
    /// Read-only source L2 RPC. Must support historical state reads at the anchor.
    #[arg(long)]
    fork_url: String,
    /// Read-only L1 RPC, used once to authenticate the inherited L1 context.
    #[arg(long)]
    l1_url: String,
    /// Exact public genesis of the source L2, including config.rollupX/hydration.
    #[arg(long)]
    chain_config: PathBuf,
    /// Source block number (hex), hash, or safe/finalized/latest; pinned at startup.
    #[arg(long, default_value = "safe")]
    fork_block: String,
    /// Loopback only: this server exposes local state-editing methods.
    #[arg(long, default_value_t = 19400)]
    port: u16,
}

struct Request {
    method: &'static str,
    params: Vec<Value>,
    reply: tokio::sync::oneshot::Sender<Result<Value, ErrorObjectOwned>>,
}

#[tokio::main]
async fn main() -> Result<()> {
    run(Args::parse(), tokio::signal::ctrl_c(), |_| {}).await
}

/// A single foreground instance. Tests use the same server and shutdown path
/// with an ephemeral loopback port and an explicit readiness notification.
async fn run(
    args: Args,
    shutdown: impl std::future::Future<Output = std::io::Result<()>>,
    ready: impl FnOnce(SocketAddr),
) -> Result<()> {
    let genesis: alloy_genesis::Genesis =
        serde_json::from_slice(&std::fs::read(args.chain_config)?)?;
    let rpc = Rpc::new(&args.fork_url)?;
    let l1 = Rpc::new(&args.l1_url)?;
    let (sender, mut receiver) = mpsc::channel::<Request>(8);
    let (ready_send, ready_recv) = tokio::sync::oneshot::channel();
    // One bounded blocking owner serializes all local mutations and all remote
    // reads. Disconnect/timeout never releases ownership of running EVM work.
    let worker = tokio::task::spawn_blocking(move || {
        let initialized = (|| {
            let anchor = rpc.header(&args.fork_block, args.fork_block.len() == 66)?;
            println!(
                "[fork] source block={} hash={}; checking profile and pinned state",
                anchor.number,
                anchor.hash_slow()
            );
            Engine::new(Remote::new(rpc, anchor), l1, genesis)
        })();
        let mut engine = match initialized {
            Ok(engine) => engine,
            Err(error) => {
                let _ = ready_send.send(Err(error));
                return;
            }
        };
        println!(
            "[fork] pinned chain={} block={} hash={}",
            engine.chain_spec().chain.id(),
            engine.head().number,
            engine.head().hash_slow()
        );
        let _ = ready_send.send(Ok(()));
        while let Some(request) = receiver.blocking_recv() {
            if request.reply.is_closed() {
                continue;
            }
            let response = dispatch(&mut engine, request.method, &request.params).map_err(error);
            let _ = request.reply.send(response);
        }
    });
    ready_recv.await??;
    let server = ServerBuilder::default()
        .set_config(
            jsonrpsee::server::ServerConfig::builder()
                .max_connections(32)
                .max_request_body_size(1024 * 1024)
                .max_response_body_size(16 * 1024 * 1024)
                .build(),
        )
        .build(SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), args.port))
        .await?;
    let module = rpc::module(sender)?;
    let address = server.local_addr()?;
    let handle = server.start(module);
    println!(
        "[fork] RPC http://127.0.0.1:{} (local memory only; Ctrl+C to stop)",
        address.port()
    );
    ready(address);
    shutdown.await?;
    handle.stop()?;
    handle.stopped().await;
    // Dropping the server drops its last sender; drain/cancel queued work and
    // join the sole blocking owner before process shutdown.
    worker.await?;
    Ok(())
}
