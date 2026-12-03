//! Envelope encryption, card fingerprints and card number checks.
//!
//! Every stored card gets its own random 256-bit data key. The card is sealed with AES-256-GCM under
//! that data key, and the data key is sealed under the key-encryption key (KEK) held by a
//! [`KeyProvider`]. In production the provider is AWS KMS and the KEK never leaves it; in local
//! runs it is a key from the environment. Rotating the KEK changes the version that wraps new data
//! keys; cards are never re-encrypted.

use aes_gcm::aead::{Aead, KeyInit, Payload};
use aes_gcm::{Aes256Gcm, Nonce};
use hmac::{Hmac, Mac};
use rand::RngCore;
use sha2::Sha256;
use zeroize::{Zeroize, Zeroizing};

use crate::error::VaultError;

/// A sealed blob: nonce plus ciphertext with tag.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Sealed {
    pub nonce: [u8; 12],
    pub ciphertext: Vec<u8>,
}

/// Wraps and unwraps data keys: [`crate::kms::KmsKeyProvider`] in production, [`LocalKeyProvider`]
/// on laptops and in tests.
#[async_trait::async_trait]
pub trait KeyProvider: Send + Sync {
    /// Identifier of the key version used for new wraps; stored beside each record.
    fn current_version(&self) -> String;
    /// Seals a data key under the KEK version `version`.
    async fn wrap(
        &self,
        version: &str,
        data_key: &[u8; 32],
        aad: &[u8],
    ) -> Result<Sealed, VaultError>;
    /// Opens a data key sealed under `version`.
    async fn unwrap(
        &self,
        version: &str,
        sealed: &Sealed,
        aad: &[u8],
    ) -> Result<Zeroizing<[u8; 32]>, VaultError>;
}

/// A KEK held in process memory, for local runs and tests only. Supports several versions so
/// rotation can be exercised without a KMS.
pub struct LocalKeyProvider {
    keys: Vec<(String, Zeroizing<[u8; 32]>)>,
}

impl LocalKeyProvider {
    /// Builds a provider from `(version, 32-byte key)` pairs; the last one is current.
    pub fn new(keys: Vec<(String, [u8; 32])>) -> Self {
        assert!(!keys.is_empty(), "at least one key version is required");
        Self {
            keys: keys
                .into_iter()
                .map(|(v, k)| (v, Zeroizing::new(k)))
                .collect(),
        }
    }

    fn key(&self, version: &str) -> Result<&[u8; 32], VaultError> {
        self.keys
            .iter()
            .find(|(v, _)| v == version)
            .map(|(_, k)| &**k)
            .ok_or_else(|| VaultError::Crypto(format!("unknown key version {version}")))
    }
}

#[async_trait::async_trait]
impl KeyProvider for LocalKeyProvider {
    fn current_version(&self) -> String {
        self.keys.last().expect("non-empty").0.clone()
    }

    async fn wrap(
        &self,
        version: &str,
        data_key: &[u8; 32],
        aad: &[u8],
    ) -> Result<Sealed, VaultError> {
        seal(self.key(version)?, data_key, aad)
    }

    async fn unwrap(
        &self,
        version: &str,
        sealed: &Sealed,
        aad: &[u8],
    ) -> Result<Zeroizing<[u8; 32]>, VaultError> {
        let mut plain = open(self.key(version)?, sealed, aad)?;
        if plain.len() != 32 {
            plain.zeroize();
            return Err(VaultError::Crypto(
                "wrapped data key has the wrong length".into(),
            ));
        }
        let mut key = Zeroizing::new([0u8; 32]);
        key.copy_from_slice(&plain);
        plain.zeroize();
        Ok(key)
    }
}

/// Seals `plaintext` with AES-256-GCM under `key`, binding `aad` (the token) so a record cannot be
/// moved to another token.
pub fn seal(key: &[u8; 32], plaintext: &[u8], aad: &[u8]) -> Result<Sealed, VaultError> {
    let cipher = Aes256Gcm::new_from_slice(key).map_err(|e| VaultError::Crypto(e.to_string()))?;
    let mut nonce = [0u8; 12];
    rand::rngs::OsRng.fill_bytes(&mut nonce);
    let ciphertext = cipher
        .encrypt(
            Nonce::from_slice(&nonce),
            Payload {
                msg: plaintext,
                aad,
            },
        )
        .map_err(|_| VaultError::Crypto("encryption failed".into()))?;
    Ok(Sealed { nonce, ciphertext })
}

/// Opens a sealed blob. Any tampering with nonce, ciphertext or `aad` fails authentication.
pub fn open(key: &[u8; 32], sealed: &Sealed, aad: &[u8]) -> Result<Vec<u8>, VaultError> {
    let cipher = Aes256Gcm::new_from_slice(key).map_err(|e| VaultError::Crypto(e.to_string()))?;
    cipher
        .decrypt(
            Nonce::from_slice(&sealed.nonce),
            Payload {
                msg: &sealed.ciphertext,
                aad,
            },
        )
        .map_err(|_| VaultError::Crypto("authentication failed".into()))
}

/// A fresh random data key.
pub fn new_data_key() -> Zeroizing<[u8; 32]> {
    let mut key = Zeroizing::new([0u8; 32]);
    rand::rngs::OsRng.fill_bytes(&mut *key);
    key
}

/// Keyed fingerprint of a card number. Stable per card, useless without the fingerprint key, so it
/// can leave the vault for sticky routing and velocity checks.
pub fn fingerprint(fingerprint_key: &[u8], pan: &str) -> String {
    let mut mac = <Hmac<Sha256> as Mac>::new_from_slice(fingerprint_key)
        .expect("HMAC accepts any key length");
    mac.update(pan.as_bytes());
    format!("fp_{}", hex::encode(&mac.finalize().into_bytes()[..16]))
}

/// Luhn check. Rejects obvious typos before anything is stored.
pub fn luhn_valid(pan: &str) -> bool {
    if !(12..=19).contains(&pan.len()) || !pan.bytes().all(|b| b.is_ascii_digit()) {
        return false;
    }
    let sum: u32 = pan
        .bytes()
        .rev()
        .enumerate()
        .map(|(i, b)| {
            let d = u32::from(b - b'0');
            if i % 2 == 1 {
                let x = d * 2;
                if x > 9 {
                    x - 9
                } else {
                    x
                }
            } else {
                d
            }
        })
        .sum();
    sum.is_multiple_of(10)
}

/// Card brand from the leading digits. Enough for routing; the processor's BIN table is authoritative.
pub fn brand(pan: &str) -> &'static str {
    let two: u32 = pan.get(..2).and_then(|s| s.parse().ok()).unwrap_or(0);
    let four: u32 = pan.get(..4).and_then(|s| s.parse().ok()).unwrap_or(0);
    let six: u32 = pan.get(..6).and_then(|s| s.parse().ok()).unwrap_or(0);
    match () {
        _ if pan.starts_with('4') => "visa",
        _ if (51..=55).contains(&two) || (222100..=272099).contains(&six) => "mastercard",
        _ if two == 34 || two == 37 => "amex",
        _ if four == 6011 || two == 65 || (644..=649).contains(&(four / 10)) => "discover",
        _ if (3528..=3589).contains(&four) => "jcb",
        _ if two == 36 || two == 38 || (300..=305).contains(&(four / 10)) => "diners",
        _ if two == 62 => "unionpay",
        _ => "unknown",
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn seal_and_open_round_trip_and_bind_aad() {
        let key = [7u8; 32];
        let sealed = seal(&key, b"4111111111111111", b"tok_a").unwrap();
        assert_eq!(open(&key, &sealed, b"tok_a").unwrap(), b"4111111111111111");
        assert!(
            open(&key, &sealed, b"tok_b").is_err(),
            "record must not open under another token"
        );
        let mut tampered = sealed.clone();
        tampered.ciphertext[0] ^= 1;
        assert!(open(&key, &tampered, b"tok_a").is_err());
    }

    #[test]
    fn luhn_and_brand() {
        assert!(luhn_valid("4111111111111111"));
        assert!(!luhn_valid("4111111111111112"));
        assert!(!luhn_valid("4111-1111-1111-1111"));
        assert_eq!(brand("4111111111111111"), "visa");
        assert_eq!(brand("5555555555554444"), "mastercard");
        assert_eq!(brand("2223003122003222"), "mastercard");
        assert_eq!(brand("378282246310005"), "amex");
        assert_eq!(brand("6011111111111117"), "discover");
    }

    #[test]
    fn fingerprint_is_stable_and_keyed() {
        let a = fingerprint(b"k1", "4111111111111111");
        assert_eq!(a, fingerprint(b"k1", "4111111111111111"));
        assert_ne!(a, fingerprint(b"k2", "4111111111111111"));
        assert!(!a.contains("4111"));
    }

    #[tokio::test]
    async fn key_rotation_keeps_old_versions_readable() {
        let p = LocalKeyProvider::new(vec![("v1".into(), [1u8; 32]), ("v2".into(), [2u8; 32])]);
        assert_eq!(p.current_version(), "v2");
        let dk = new_data_key();
        let wrapped_v1 = p.wrap("v1", &dk, b"t").await.unwrap();
        assert_eq!(*p.unwrap("v1", &wrapped_v1, b"t").await.unwrap(), *dk);
        assert!(p.unwrap("v2", &wrapped_v1, b"t").await.is_err());
    }
}
