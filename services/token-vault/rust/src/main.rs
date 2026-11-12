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
    let vault = Vault {
        store: Arc::new(MemoryStore::default()),
        keys: Arc::new(LocalKeyProvider::new(cfg.kek)),
        http: Arc::new(ReqwestSender::new()),
        fingerprint_key: Zeroizing::new(cfg.fingerprint_key),
        policy: cfg.policy,
    };
    let (mut reporter, health_service) = tonic_health::server::health_reporter();
    reporter
        .set_serving::<TokenVaultServiceServer<Vault>>()
        .await;
    tracing::info!(%addr, "token vault listening");
    tonic::transport::Server::builder()
        .add_service(TokenVaultServiceServer::new(vault))
        .add_service(health_service)
        .serve_with_shutdown(addr, async {
            let _ = tokio::signal::ctrl_c().await;
        })
        .await?;
    Ok(())
}
