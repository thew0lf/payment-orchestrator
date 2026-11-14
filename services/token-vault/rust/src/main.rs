use std::sync::Arc;

use token_vault::config::Config;
use token_vault::crypto::LocalKeyProvider;
use token_vault::forward::ReqwestSender;
use token_vault::pb::vault::token_vault_service_server::TokenVaultServiceServer;
use token_vault::service::Vault;
use token_vault::store::MemoryStore;
use zeroize::Zeroizing;

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    tracing_subscriber::fmt()
        .json()
        .with_env_filter(
            tracing_subscriber::EnvFilter::from_default_env().add_directive("info".parse()?),
        )
        .init();
    let cfg = Config::from_env()?;
    let addr = cfg.addr.parse()?;
    // The in-memory store is for laptops and tests; it is per process and lost on restart, so the
    // Helm values run a single replica until the PostgreSQL store lands (backlog D5).
    let vault = Vault {
        store: Arc::new(MemoryStore::default()),
        keys: Arc::new(LocalKeyProvider::new(cfg.kek)),
        http: Arc::new(ReqwestSender::new()),
        fingerprint_key: Zeroizing::new(cfg.fingerprint_key),
        policy: cfg.policy,
        bins: cfg.bins,
    };
    let (mut reporter, health_service) = tonic_health::server::health_reporter();
    reporter
        .set_serving::<TokenVaultServiceServer<Vault>>()
        .await;
    tracing::info!(%addr, "token vault listening");
    tonic::transport::Server::builder()
        .add_service(TokenVaultServiceServer::new(vault))
        .add_service(health_service)
        .serve_with_shutdown(addr, shutdown())
        .await?;
    Ok(())
}

/// Resolves on SIGTERM (Kubernetes) or Ctrl-C, so in-flight calls finish before exit.
async fn shutdown() {
    #[cfg(unix)]
    {
        let mut term = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())
            .expect("install SIGTERM handler");
        tokio::select! {
            _ = term.recv() => {}
            _ = tokio::signal::ctrl_c() => {}
        }
    }
    #[cfg(not(unix))]
    {
        let _ = tokio::signal::ctrl_c().await;
    }
    tracing::info!("draining");
}
