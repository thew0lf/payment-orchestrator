//! Configuration from the environment.
//!
//! | Variable | Meaning |
//! |---|---|
//! | `VAULT_ADDR` | Listen address, default `0.0.0.0:50061` |
//! | `VAULT_KMS_KEY_ID` | KMS key ARN or alias; when set, new data keys are wrapped by KMS with the pod's role |
//! | `VAULT_KEK` | Comma list of `version:base64key` (32-byte keys). Last is current. Required without `VAULT_KMS_KEY_ID`; with it, opens records wrapped before the move to KMS |
//! | `VAULT_FINGERPRINT_KEY` | Base64 key for card fingerprints |
//! | `VAULT_TOKENIZE_CALLERS`, `VAULT_FORWARD_CALLERS`, `VAULT_DETOKENIZE_CALLERS`, `VAULT_MANAGE_CALLERS`, `VAULT_DESCRIBE_CALLERS` | Comma lists of caller ids |
//! | `VAULT_DATABASE_URL` | PostgreSQL URL of the vault's own database; empty keeps records in memory (laptops and tests) |
//! | `VAULT_DATABASE_CA` | Path of a PEM CA bundle; when set, database connections use TLS and trust only it |
//! | `VAULT_DATABASE_POOL` | Connections in the pool, default 8 |
//! | `VAULT_BIN_TABLE` | Path of a CSV of `prefix,country,funding` rows; empty means no issuing country or funding facts |
//! | `VAULT_FORWARD_HOSTS` | `processor=host1|host2;processor2=host` |

use std::collections::{HashMap, HashSet};

use base64::Engine;

use crate::bins::BinTable;
use crate::service::AccessPolicy;

pub struct Config {
    pub addr: String,
    pub kek: Vec<(String, [u8; 32])>,
    pub kms_key_id: Option<String>,
    pub database_url: Option<String>,
    pub database_ca: Option<String>,
    pub database_pool: usize,
    pub fingerprint_key: Vec<u8>,
    pub policy: AccessPolicy,
    pub bins: BinTable,
}

fn set(var: &str, default: &str) -> HashSet<String> {
    std::env::var(var)
        .unwrap_or_else(|_| default.into())
        .split(',')
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(String::from)
        .collect()
}

pub fn parse_kek(spec: &str) -> Result<Vec<(String, [u8; 32])>, String> {
    spec.split(',')
        .filter(|s| !s.trim().is_empty())
        .map(|entry| {
            let (version, b64) = entry
                .trim()
                .split_once(':')
                .ok_or("expected version:base64key")?;
            let bytes = base64::engine::general_purpose::STANDARD
                .decode(b64)
                .map_err(|e| e.to_string())?;
            let key: [u8; 32] = bytes.try_into().map_err(|_| "key must be 32 bytes")?;
            Ok((version.to_string(), key))
        })
        .collect()
}

pub fn parse_hosts(spec: &str) -> HashMap<String, Vec<String>> {
    spec.split(';')
        .filter_map(|e| e.split_once('='))
        .map(|(p, hosts)| {
            (
                p.trim().to_string(),
                hosts
                    .split('|')
                    .map(|h| h.trim().to_ascii_lowercase())
                    .filter(|h| !h.is_empty())
                    .collect(),
            )
        })
        .collect()
}

impl Config {
    pub fn from_env() -> Result<Self, String> {
        let kms_key_id = std::env::var("VAULT_KMS_KEY_ID")
            .ok()
            .filter(|s| !s.trim().is_empty());
        let kek = parse_kek(&std::env::var("VAULT_KEK").unwrap_or_default())?;
        if kek.is_empty() && kms_key_id.is_none() {
            return Err("VAULT_KEK or VAULT_KMS_KEY_ID is required".into());
        }
        let fingerprint_key = base64::engine::general_purpose::STANDARD
            .decode(
                std::env::var("VAULT_FINGERPRINT_KEY")
                    .map_err(|_| "VAULT_FINGERPRINT_KEY is required")?,
            )
            .map_err(|e| e.to_string())?;
        let bins = match std::env::var("VAULT_BIN_TABLE")
            .unwrap_or_default()
            .as_str()
        {
            "" => BinTable::default(),
            path => BinTable::parse(
                &std::fs::read_to_string(path).map_err(|e| format!("VAULT_BIN_TABLE: {e}"))?,
            )
            .map_err(|e| format!("VAULT_BIN_TABLE: {e}"))?,
        };
        Ok(Self {
            bins,
            kms_key_id,
            database_url: std::env::var("VAULT_DATABASE_URL")
                .ok()
                .filter(|s| !s.is_empty()),
            database_ca: std::env::var("VAULT_DATABASE_CA")
                .ok()
                .filter(|s| !s.is_empty()),
            database_pool: std::env::var("VAULT_DATABASE_POOL")
                .ok()
                .and_then(|s| s.parse().ok())
                .unwrap_or(8),
            addr: std::env::var("VAULT_ADDR").unwrap_or_else(|_| "0.0.0.0:50061".into()),
            kek,
            fingerprint_key,
            policy: AccessPolicy {
                tokenize: set("VAULT_TOKENIZE_CALLERS", "hosted-fields,connector-gateway"),
                forward: set("VAULT_FORWARD_CALLERS", "connector-gateway"),
                detokenize: set("VAULT_DETOKENIZE_CALLERS", ""),
                manage: set("VAULT_MANAGE_CALLERS", "connector-gateway"),
                describe: set("VAULT_DESCRIBE_CALLERS", "connector-gateway"),
                forward_hosts: parse_hosts(
                    &std::env::var("VAULT_FORWARD_HOSTS").unwrap_or_default(),
                ),
            },
        })
    }
}
