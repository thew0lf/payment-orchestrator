//! PostgreSQL store for sealed card records, in the vault zone's own database in the PCI subnets.
//! Rows hold only ciphertext, the wrapped data key and non-sensitive card facts; the database
//! itself is encrypted at rest under the PCI zone KMS key (aws-pci-zone, Aurora). Connections use
//! TLS when a CA bundle is configured.

use async_trait::async_trait;
use deadpool_postgres::{Manager, ManagerConfig, Pool, RecyclingMethod};
use tokio_postgres::{NoTls, Row};

use crate::crypto::Sealed;
use crate::error::VaultError;
use crate::store::{CardRecord, CardStore};

/// Creates the table on startup; safe to run on every start.
pub const SCHEMA: &str = "
create table if not exists vault_cards (
    tenant_id      text        not null,
    token          text        not null,
    customer_id    text        not null,
    card_nonce     bytea       not null,
    card           bytea       not null,
    key_nonce      bytea       not null,
    wrapped_key    bytea       not null,
    key_version    text        not null,
    brand          text        not null,
    bin            text        not null,
    last4          text        not null,
    exp_month      integer     not null,
    exp_year       integer     not null,
    fingerprint    text        not null,
    created_at     timestamptz not null default now(),
    disabled       boolean     not null default false,
    primary key (tenant_id, token)
);
create index if not exists vault_cards_fingerprint on vault_cards (tenant_id, customer_id, fingerprint) where not disabled;
create index if not exists vault_cards_key_version on vault_cards (key_version, tenant_id, token);
";

/// TLS that trusts only the certificates in `ca_pem`. The provider is chosen explicitly because
/// more than one rustls crypto provider is compiled in.
pub fn tls_config(ca_pem: &[u8]) -> Result<rustls::ClientConfig, VaultError> {
    let mut roots = rustls::RootCertStore::empty();
    for cert in rustls_pemfile::certs(&mut &ca_pem[..]) {
        roots.add(cert.map_err(storage)?).map_err(storage)?;
    }
    if roots.is_empty() {
        return Err(VaultError::Storage(
            "the CA bundle holds no certificates".into(),
        ));
    }
    Ok(
        rustls::ClientConfig::builder_with_provider(std::sync::Arc::new(
            rustls::crypto::ring::default_provider(),
        ))
        .with_safe_default_protocol_versions()
        .map_err(storage)?
        .with_root_certificates(roots)
        .with_no_client_auth(),
    )
}

pub struct PgStore {
    pool: Pool,
}

fn storage(e: impl std::fmt::Display) -> VaultError {
    VaultError::Storage(e.to_string())
}

impl PgStore {
    /// Connects with a pool of `size` connections and creates the schema. `ca_pem`, when given,
    /// turns on TLS and trusts only those certificates.
    pub async fn connect(
        url: &str,
        size: usize,
        ca_pem: Option<&[u8]>,
    ) -> Result<Self, VaultError> {
        let pg: tokio_postgres::Config = url.parse().map_err(storage)?;
        let mc = ManagerConfig {
            recycling_method: RecyclingMethod::Fast,
        };
        let manager = match ca_pem {
            Some(pem) => Manager::from_config(
                pg,
                tokio_postgres_rustls::MakeRustlsConnect::new(tls_config(pem)?),
                mc,
            ),
            None => Manager::from_config(pg, NoTls, mc),
        };
        let pool = Pool::builder(manager)
            .max_size(size)
            .build()
            .map_err(storage)?;
        pool.get()
            .await
            .map_err(storage)?
            .batch_execute(SCHEMA)
            .await
            .map_err(storage)?;
        Ok(Self { pool })
    }

    async fn client(&self) -> Result<deadpool_postgres::Object, VaultError> {
        self.pool.get().await.map_err(storage)
    }

    /// Up to `limit` records wrapped under any version other than `version`, after `after`
    /// (tenant, token) in key order: the re-wrap job's batches.
    pub async fn not_under(
        &self,
        version: &str,
        after: Option<(&str, &str)>,
        limit: i64,
    ) -> Result<Vec<CardRecord>, VaultError> {
        let (t, k) = after.unwrap_or(("", ""));
        let rows = self
            .client()
            .await?
            .query(
                "select * from vault_cards where key_version <> $1 and (tenant_id, token) > ($2, $3) order by tenant_id, token limit $4",
                &[&version, &t, &k, &limit],
            )
            .await
            .map_err(storage)?;
        rows.iter().map(record).collect()
    }

    /// How many records each key version wraps.
    pub async fn versions(&self) -> Result<Vec<(String, i64)>, VaultError> {
        let rows = self
            .client()
            .await?
            .query("select key_version, count(*) from vault_cards group by key_version order by key_version", &[])
            .await
            .map_err(storage)?;
        Ok(rows.iter().map(|r| (r.get(0), r.get(1))).collect())
    }

    /// Replaces a record's wrapped key only if the row still holds exactly the wrapped key it was
    /// read with (`old`), so any concurrent change wins and the job leaves that record alone.
    pub async fn rewrap(&self, r: &CardRecord, old: &CardRecord) -> Result<bool, VaultError> {
        let n = self
            .client()
            .await?
            .execute(
                "update vault_cards set key_nonce = $1, wrapped_key = $2, key_version = $3
                 where tenant_id = $4 and token = $5 and key_version = $6 and key_nonce = $7 and wrapped_key = $8",
                &[
                    &r.wrapped_key.nonce.as_slice(),
                    &r.wrapped_key.ciphertext,
                    &r.key_version,
                    &r.tenant_id,
                    &r.token,
                    &old.key_version,
                    &old.wrapped_key.nonce.as_slice(),
                    &old.wrapped_key.ciphertext,
                ],
            )
            .await
            .map_err(storage)?;
        Ok(n == 1)
    }
}

fn sealed(nonce: &[u8], ciphertext: Vec<u8>) -> Result<Sealed, VaultError> {
    Ok(Sealed {
        nonce: nonce
            .try_into()
            .map_err(|_| VaultError::Storage("bad nonce length".into()))?,
        ciphertext,
    })
}

fn record(r: &Row) -> Result<CardRecord, VaultError> {
    let created: std::time::SystemTime = r.get("created_at");
    Ok(CardRecord {
        token: r.get("token"),
        tenant_id: r.get("tenant_id"),
        customer_id: r.get("customer_id"),
        sealed_card: sealed(r.get::<_, &[u8]>("card_nonce"), r.get("card"))?,
        wrapped_key: sealed(r.get::<_, &[u8]>("key_nonce"), r.get("wrapped_key"))?,
        key_version: r.get("key_version"),
        brand: r.get("brand"),
        bin: r.get("bin"),
        last4: r.get("last4"),
        exp_month: r.get("exp_month"),
        exp_year: r.get("exp_year"),
        fingerprint: r.get("fingerprint"),
        created_at_unix: created
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs() as i64)
            .unwrap_or(0),
        disabled: r.get("disabled"),
    })
}

#[async_trait]
impl CardStore for PgStore {
    async fn put(&self, c: CardRecord) -> Result<(), VaultError> {
        let created =
            std::time::UNIX_EPOCH + std::time::Duration::from_secs(c.created_at_unix.max(0) as u64);
        self.client()
            .await?
            .execute(
                "insert into vault_cards (tenant_id, token, customer_id, card_nonce, card, key_nonce, wrapped_key, key_version, brand, bin, last4, exp_month, exp_year, fingerprint, created_at, disabled)
                 values ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16)
                 on conflict (tenant_id, token) do update set customer_id = excluded.customer_id, card_nonce = excluded.card_nonce, card = excluded.card,
                   key_nonce = excluded.key_nonce, wrapped_key = excluded.wrapped_key, key_version = excluded.key_version, brand = excluded.brand,
                   bin = excluded.bin, last4 = excluded.last4, exp_month = excluded.exp_month, exp_year = excluded.exp_year,
                   fingerprint = excluded.fingerprint, disabled = excluded.disabled",
                &[
                    &c.tenant_id, &c.token, &c.customer_id, &c.sealed_card.nonce.as_slice(), &c.sealed_card.ciphertext,
                    &c.wrapped_key.nonce.as_slice(), &c.wrapped_key.ciphertext, &c.key_version, &c.brand, &c.bin, &c.last4,
                    &c.exp_month, &c.exp_year, &c.fingerprint, &created, &c.disabled,
                ],
            )
            .await
            .map_err(storage)?;
        Ok(())
    }

    async fn get(&self, tenant_id: &str, token: &str) -> Result<CardRecord, VaultError> {
        let row = self
            .client()
            .await?
            .query_opt(
                "select * from vault_cards where tenant_id = $1 and token = $2",
                &[&tenant_id, &token],
            )
            .await
            .map_err(storage)?
            .ok_or(VaultError::NotFound)?;
        record(&row)
    }

    async fn delete(&self, tenant_id: &str, token: &str) -> Result<(), VaultError> {
        let n = self
            .client()
            .await?
            .execute(
                "delete from vault_cards where tenant_id = $1 and token = $2",
                &[&tenant_id, &token],
            )
            .await
            .map_err(storage)?;
        if n == 0 {
            return Err(VaultError::NotFound);
        }
        Ok(())
    }

    async fn find_by_fingerprint(
        &self,
        tenant_id: &str,
        customer_id: &str,
        fingerprint: &str,
    ) -> Result<Option<CardRecord>, VaultError> {
        let row = self
            .client()
            .await?
            .query_opt(
                "select * from vault_cards where tenant_id = $1 and customer_id = $2 and fingerprint = $3 and not disabled order by created_at limit 1",
                &[&tenant_id, &customer_id, &fingerprint],
            )
            .await
            .map_err(storage)?;
        row.as_ref().map(record).transpose()
    }
}
