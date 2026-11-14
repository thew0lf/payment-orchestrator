//! KEK in AWS KMS. Each data key is encrypted by KMS under the vault's key with the token as
//! encryption context, so a wrapped key opens only for its own record, and only for a caller whose
//! role the key policy allows (the vault's role, aws-pci-zone). The KEK never leaves KMS; KMS
//! keeps every backing key version, so automatic key rotation needs no re-wrap.
//!
//! Records wrapped by a local key (versions without the `kms:` prefix) still open when that key is
//! configured, so a store can move to KMS with the re-wrap job.

use std::sync::Arc;

use async_trait::async_trait;
use zeroize::{Zeroize, Zeroizing};

use crate::crypto::{KeyProvider, LocalKeyProvider, Sealed};
use crate::error::VaultError;

/// Prefix of key versions held in KMS.
pub const PREFIX: &str = "kms:";

/// The two KMS calls the vault makes.
#[async_trait]
pub trait Kms: Send + Sync {
    async fn encrypt(
        &self,
        key_id: &str,
        plaintext: &[u8],
        token: &str,
    ) -> Result<Vec<u8>, VaultError>;
    async fn decrypt(
        &self,
        key_id: &str,
        ciphertext: &[u8],
        token: &str,
    ) -> Result<Zeroizing<Vec<u8>>, VaultError>;
}

pub struct KmsKeyProvider {
    kms: Arc<dyn Kms>,
    key_id: String,
    local: Option<LocalKeyProvider>,
}

impl KmsKeyProvider {
    /// `key_id` is a key ARN or alias; `local` opens records from before the move to KMS.
    pub fn new(
        kms: Arc<dyn Kms>,
        key_id: impl Into<String>,
        local: Option<LocalKeyProvider>,
    ) -> Self {
        Self {
            kms,
            key_id: key_id.into(),
            local,
        }
    }

    fn local(&self, version: &str) -> Result<&LocalKeyProvider, VaultError> {
        self.local
            .as_ref()
            .ok_or_else(|| VaultError::Crypto(format!("no local key for version {version}")))
    }
}

fn token(aad: &[u8]) -> Result<&str, VaultError> {
    std::str::from_utf8(aad).map_err(|_| VaultError::Crypto("token is not text".into()))
}

#[async_trait]
impl KeyProvider for KmsKeyProvider {
    fn current_version(&self) -> String {
        format!("{PREFIX}{}", self.key_id)
    }

    async fn wrap(
        &self,
        version: &str,
        data_key: &[u8; 32],
        aad: &[u8],
    ) -> Result<Sealed, VaultError> {
        match version.strip_prefix(PREFIX) {
            Some(key_id) => Ok(Sealed {
                nonce: [0u8; 12],
                ciphertext: self.kms.encrypt(key_id, data_key, token(aad)?).await?,
            }),
            None => self.local(version)?.wrap(version, data_key, aad).await,
        }
    }

    async fn unwrap(
        &self,
        version: &str,
        sealed: &Sealed,
        aad: &[u8],
    ) -> Result<Zeroizing<[u8; 32]>, VaultError> {
        let Some(key_id) = version.strip_prefix(PREFIX) else {
            return self.local(version)?.unwrap(version, sealed, aad).await;
        };
        let mut plain = self
            .kms
            .decrypt(key_id, &sealed.ciphertext, token(aad)?)
            .await?;
        if plain.len() != 32 {
            plain.zeroize();
            return Err(VaultError::Crypto(
                "wrapped data key has the wrong length".into(),
            ));
        }
        let mut key = Zeroizing::new([0u8; 32]);
        key.copy_from_slice(&plain);
        Ok(key)
    }
}

/// AWS KMS through the SDK; credentials come from the pod's role (IRSA).
pub struct AwsKms {
    client: aws_sdk_kms::Client,
}

impl AwsKms {
    pub async fn from_env() -> Self {
        let cfg = aws_config::load_from_env().await;
        Self {
            client: aws_sdk_kms::Client::new(&cfg),
        }
    }
}

const CONTEXT_KEY: &str = "vault_token";

#[async_trait]
impl Kms for AwsKms {
    async fn encrypt(
        &self,
        key_id: &str,
        plaintext: &[u8],
        token: &str,
    ) -> Result<Vec<u8>, VaultError> {
        let out = self
            .client
            .encrypt()
            .key_id(key_id)
            .plaintext(aws_sdk_kms::primitives::Blob::new(plaintext))
            .encryption_context(CONTEXT_KEY, token)
            .send()
            .await
            .map_err(|e| {
                VaultError::Crypto(format!(
                    "kms encrypt: {}",
                    aws_sdk_kms::error::DisplayErrorContext(e)
                ))
            })?;
        out.ciphertext_blob
            .map(|b| b.into_inner())
            .ok_or_else(|| VaultError::Crypto("kms encrypt returned no ciphertext".into()))
    }

    async fn decrypt(
        &self,
        key_id: &str,
        ciphertext: &[u8],
        token: &str,
    ) -> Result<Zeroizing<Vec<u8>>, VaultError> {
        let out = self
            .client
            .decrypt()
            .key_id(key_id)
            .ciphertext_blob(aws_sdk_kms::primitives::Blob::new(ciphertext))
            .encryption_context(CONTEXT_KEY, token)
            .send()
            .await
            .map_err(|e| {
                VaultError::Crypto(format!(
                    "kms decrypt: {}",
                    aws_sdk_kms::error::DisplayErrorContext(e)
                ))
            })?;
        out.plaintext
            .map(|b| Zeroizing::new(b.into_inner()))
            .ok_or_else(|| VaultError::Crypto("kms decrypt returned no plaintext".into()))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::crypto::{new_data_key, open, seal};
    use std::sync::Mutex;

    /// A stand-in for KMS: seals with its own key and refuses a different token or key id.
    struct FakeKms {
        key: [u8; 32],
        calls: Mutex<Vec<String>>,
    }

    #[async_trait]
    impl Kms for FakeKms {
        async fn encrypt(
            &self,
            key_id: &str,
            plaintext: &[u8],
            token: &str,
        ) -> Result<Vec<u8>, VaultError> {
            self.calls.lock().unwrap().push(format!("encrypt {key_id}"));
            let s = seal(&self.key, plaintext, format!("{key_id}|{token}").as_bytes())?;
            Ok([s.nonce.to_vec(), s.ciphertext].concat())
        }
        async fn decrypt(
            &self,
            key_id: &str,
            ciphertext: &[u8],
            token: &str,
        ) -> Result<Zeroizing<Vec<u8>>, VaultError> {
            self.calls.lock().unwrap().push(format!("decrypt {key_id}"));
            let mut nonce = [0u8; 12];
            nonce.copy_from_slice(&ciphertext[..12]);
            let s = Sealed {
                nonce,
                ciphertext: ciphertext[12..].to_vec(),
            };
            Ok(Zeroizing::new(open(
                &self.key,
                &s,
                format!("{key_id}|{token}").as_bytes(),
            )?))
        }
    }

    fn fake() -> Arc<FakeKms> {
        Arc::new(FakeKms {
            key: [7u8; 32],
            calls: Mutex::new(vec![]),
        })
    }

    #[tokio::test]
    async fn new_wraps_go_to_kms_and_open_only_for_their_token() {
        let kms = fake();
        let p = KmsKeyProvider::new(kms.clone(), "alias/payorch-vault", None);
        assert_eq!(p.current_version(), "kms:alias/payorch-vault");
        let dk = new_data_key();
        let sealed = p.wrap(&p.current_version(), &dk, b"vt_1").await.unwrap();
        assert_eq!(
            *p.unwrap(&p.current_version(), &sealed, b"vt_1")
                .await
                .unwrap(),
            *dk
        );
        assert!(p
            .unwrap(&p.current_version(), &sealed, b"vt_2")
            .await
            .is_err());
        assert_eq!(kms.calls.lock().unwrap().len(), 3);
    }

    #[tokio::test]
    async fn local_versions_still_open_when_the_local_key_is_configured() {
        let local = LocalKeyProvider::new(vec![("v1".into(), [9u8; 32])]);
        let dk = new_data_key();
        let old = local.wrap("v1", &dk, b"vt_1").await.unwrap();
        let with = KmsKeyProvider::new(
            fake(),
            "alias/k",
            Some(LocalKeyProvider::new(vec![("v1".into(), [9u8; 32])])),
        );
        assert_eq!(*with.unwrap("v1", &old, b"vt_1").await.unwrap(), *dk);
        let without = KmsKeyProvider::new(fake(), "alias/k", None);
        assert!(without.unwrap("v1", &old, b"vt_1").await.is_err());
    }
}
