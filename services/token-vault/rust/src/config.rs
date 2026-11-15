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

/// A setting from the environment, or else from a secret mounted as a file: the first
/// `<SECRETS_DIR>/<secret>/<NAME>` (SECRETS_DIR defaults to /run/secrets, where the Helm chart
/// mounts each Secret), with one trailing newline removed. The environment wins.
pub fn env(name: &str) -> Result<String, std::env::VarError> {
    if let Ok(v) = std::env::var(name) {
        return Ok(v);
    }
    let root = std::env::var("SECRETS_DIR").unwrap_or_else(|_| "/run/secrets".into());
    secret_file(std::path::Path::new(&root), name).ok_or(std::env::VarError::NotPresent)
}

pub fn secret_file(root: &std::path::Path, name: &str) -> Option<String> {
    if name.is_empty()
        || !name
            .chars()
            .all(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || c == '_')
    {
        return None;
    }
    let mut dirs: Vec<_> = std::fs::read_dir(root)
        .ok()?
        .flatten()
        .map(|e| e.path())
        .collect();
    dirs.sort();
    dirs.into_iter()
        .filter(|d| {
            !d.file_name()
                .is_some_and(|n| n.to_string_lossy().starts_with('.'))
        })
        .find_map(|d| std::fs::read_to_string(d.join(name)).ok())
        .map(|v| v.strip_suffix('\n').map(str::to_string).unwrap_or(v))
}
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
    env(var)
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
        let kms_key_id = env("VAULT_KMS_KEY_ID")
            .ok()
            .filter(|s| !s.trim().is_empty());
        let kek = parse_kek(&env("VAULT_KEK").unwrap_or_default())?;
        if kek.is_empty() && kms_key_id.is_none() {
            return Err("VAULT_KEK or VAULT_KMS_KEY_ID is required".into());
        }
        let fingerprint_key = base64::engine::general_purpose::STANDARD
            .decode(env("VAULT_FINGERPRINT_KEY").map_err(|_| "VAULT_FINGERPRINT_KEY is required")?)
            .map_err(|e| e.to_string())?;
        let bins = match env("VAULT_BIN_TABLE").unwrap_or_default().as_str() {
            "" => BinTable::default(),
            path => BinTable::parse(
                &std::fs::read_to_string(path).map_err(|e| format!("VAULT_BIN_TABLE: {e}"))?,
            )
            .map_err(|e| format!("VAULT_BIN_TABLE: {e}"))?,
        };
        Ok(Self {
            bins,
            kms_key_id,
            database_url: env("VAULT_DATABASE_URL").ok().filter(|s| !s.is_empty()),
            database_ca: env("VAULT_DATABASE_CA").ok().filter(|s| !s.is_empty()),
            database_pool: env("VAULT_DATABASE_POOL")
                .ok()
                .and_then(|s| s.parse().ok())
                .unwrap_or(8),
            addr: env("VAULT_ADDR").unwrap_or_else(|_| "0.0.0.0:50061".into()),
            kek,
            fingerprint_key,
            policy: AccessPolicy {
                tokenize: set("VAULT_TOKENIZE_CALLERS", "hosted-fields,connector-gateway"),
                forward: set("VAULT_FORWARD_CALLERS", "connector-gateway"),
                detokenize: set("VAULT_DETOKENIZE_CALLERS", ""),
                manage: set("VAULT_MANAGE_CALLERS", "connector-gateway"),
                describe: set("VAULT_DESCRIBE_CALLERS", "connector-gateway"),
                forward_hosts: parse_hosts(&env("VAULT_FORWARD_HOSTS").unwrap_or_default()),
            },
        })
    }
}

#[cfg(test)]
mod tests {
    use super::secret_file;

    #[test]
    fn secrets_are_read_from_mounted_files() {
        let root = std::env::temp_dir().join(format!("vault-secrets-{}", std::process::id()));
        std::fs::create_dir_all(root.join("token-vault-keys")).unwrap();
        std::fs::write(
            root.join("token-vault-keys/VAULT_DATABASE_URL"),
            "postgres://db/vault\n",
        )
        .unwrap();
        assert_eq!(
            secret_file(&root, "VAULT_DATABASE_URL").as_deref(),
            Some("postgres://db/vault")
        );
        assert_eq!(secret_file(&root, "VAULT_MISSING"), None);
        assert_eq!(secret_file(&root, "../etc/passwd"), None);
        std::fs::remove_dir_all(&root).unwrap();
    }
}
