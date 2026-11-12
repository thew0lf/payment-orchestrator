//! Storage for sealed card records. The record holds no plaintext: the card is sealed under its
//! data key, the data key is sealed under the KEK, and only non-sensitive facts are clear.

use std::collections::HashMap;
use std::sync::RwLock;

use async_trait::async_trait;

use crate::crypto::Sealed;
use crate::error::VaultError;

/// One stored card.
#[derive(Clone, Debug)]
pub struct CardRecord {
    pub token: String,
    pub tenant_id: String,
    pub customer_id: String,
    /// Card number and expiry, sealed under the data key, AAD = token.
    pub sealed_card: Sealed,
    /// Data key sealed under the KEK, AAD = token.
    pub wrapped_key: Sealed,
    pub key_version: String,
    pub brand: String,
    pub bin: String,
    pub last4: String,
    pub exp_month: i32,
    pub exp_year: i32,
    pub fingerprint: String,
    pub created_at_unix: i64,
    pub disabled: bool,
}

/// Persistence port. The production adapter is PostgreSQL in the vault zone's own database.
#[async_trait]
pub trait CardStore: Send + Sync {
    async fn put(&self, record: CardRecord) -> Result<(), VaultError>;
    async fn get(&self, tenant_id: &str, token: &str) -> Result<CardRecord, VaultError>;
    async fn delete(&self, tenant_id: &str, token: &str) -> Result<(), VaultError>;
    /// Finds an existing live token for the same card and customer, so tokenizing twice is idempotent.
    async fn find_by_fingerprint(
        &self,
        tenant_id: &str,
        customer_id: &str,
        fingerprint: &str,
    ) -> Result<Option<CardRecord>, VaultError>;
}

/// In-memory store for local runs and tests.
#[derive(Default)]
pub struct MemoryStore {
    records: RwLock<HashMap<(String, String), CardRecord>>,
}

#[async_trait]
impl CardStore for MemoryStore {
    async fn put(&self, record: CardRecord) -> Result<(), VaultError> {
        self.records
            .write()
            .map_err(|_| VaultError::Storage("lock poisoned".into()))?
            .insert((record.tenant_id.clone(), record.token.clone()), record);
        Ok(())
    }

    async fn get(&self, tenant_id: &str, token: &str) -> Result<CardRecord, VaultError> {
        self.records
            .read()
            .map_err(|_| VaultError::Storage("lock poisoned".into()))?
            .get(&(tenant_id.to_string(), token.to_string()))
            .cloned()
            .ok_or(VaultError::NotFound)
    }

    async fn delete(&self, tenant_id: &str, token: &str) -> Result<(), VaultError> {
        self.records
            .write()
            .map_err(|_| VaultError::Storage("lock poisoned".into()))?
            .remove(&(tenant_id.to_string(), token.to_string()))
            .map(|_| ())
            .ok_or(VaultError::NotFound)
    }

    async fn find_by_fingerprint(
        &self,
        tenant_id: &str,
        customer_id: &str,
        fingerprint: &str,
    ) -> Result<Option<CardRecord>, VaultError> {
        Ok(self
            .records
            .read()
            .map_err(|_| VaultError::Storage("lock poisoned".into()))?
            .values()
            .find(|r| {
                r.tenant_id == tenant_id
                    && r.customer_id == customer_id
                    && r.fingerprint == fingerprint
                    && !r.disabled
            })
            .cloned())
    }
}
