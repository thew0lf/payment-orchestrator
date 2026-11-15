use std::sync::Arc;

use token_vault::config::Config;
use token_vault::crypto::{KeyProvider, LocalKeyProvider};
use token_vault::forward::ReqwestSender;
use token_vault::kms::{AwsKms, KmsKeyProvider};
use token_vault::pb::vault::token_vault_service_server::TokenVaultServiceServer;
use token_vault::pg::PgStore;
use token_vault::rewrap;
use token_vault::service::Vault;
use token_vault::store::{CardStore, MemoryStore};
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
    let local_versions: Vec<String> = cfg.kek.iter().map(|(v, _)| v.clone()).collect();
    let local = (!cfg.kek.is_empty()).then(|| LocalKeyProvider::new(cfg.kek));
    let keys: Arc<dyn KeyProvider> = match (cfg.kms_key_id, local) {
        (Some(id), local) => Arc::new(KmsKeyProvider::new(
            Arc::new(AwsKms::from_env().await),
            id,
            local,
        )),
        (None, Some(local)) => Arc::new(local),
        (None, None) => unreachable!("config requires a key"),
    };
    // PostgreSQL when configured; otherwise records live in this process only (laptops and tests).
    let pg = match &cfg.database_url {
        Some(url) => {
            let ca = match &cfg.database_ca {
                Some(path) => Some(std::fs::read(path)?),
                None => None,
            };
            Some(Arc::new(
                PgStore::connect(url, cfg.database_pool, ca.as_deref()).await?,
            ))
        }
        None => None,
    };
    // `token-vault rewrap`: re-wrap data keys under the current KEK version, print the report, exit 1 if any record failed.
    if std::env::args().nth(1).as_deref() == Some("rewrap") {
        let pg = pg.ok_or("rewrap needs VAULT_DATABASE_URL")?;
        let batch = token_vault::config::env("VAULT_REWRAP_BATCH")
            .ok()
            .and_then(|s| s.parse().ok())
            .unwrap_or(500);
        let report = rewrap::run(&pg, keys.as_ref(), batch, None, &local_versions).await?;
        println!("{}", serde_json::to_string(&report)?);
        if report.failed > 0 {
            std::process::exit(1);
        }
        return Ok(());
    }
    let store: Arc<dyn CardStore> = match pg {
        Some(pg) => pg,
        None => Arc::new(MemoryStore::default()),
    };
    let vault = Vault {
        store,
        keys,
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
