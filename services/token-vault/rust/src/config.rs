//! Configuration from the environment.
//!
//! | Variable | Meaning |
//! |---|---|
//! | `VAULT_ADDR` | Listen address, default `0.0.0.0:50061` |
//! | `VAULT_KMS_KEY_ID` | KMS key ARN or alias; when set, new data keys are wrapped by KMS with the pod's role |
//! | `VAULT_KEK` | Comma list of `version:base64key` (32-byte keys). Last is current. Required without `VAULT_KMS_KEY_ID`; with it, opens records wrapped before the move to KMS |
//! | `VAULT_FINGERPRINT_KEY` | Base64 key for card fingerprints |
//! | `VAULT_TOKENIZE_CALLERS`, `VAULT_FORWARD_CALLERS`, `VAULT_DETOKENIZE_CALLERS`, `VAULT_MANAGE_CALLERS`, `VAULT_DESCRIBE_CALLERS` | Comma lists of caller ids (service account names) |
//! | `VAULT_CALLER_SOURCE` | `mesh` (default): the caller is the service account in the mesh client certificate; `header`: `x-caller-id`, for a laptop without the mesh, refused with `VAULT_KMS_KEY_ID` or `VAULT_DATABASE_URL` |
//! | `VAULT_TRUST_DOMAIN`, `VAULT_CALLER_NAMESPACE`, `VAULT_SERVICE_ACCOUNT` | The SPIFFE trust domain and namespace of callers and of the vault, and the vault's own service account; default `cluster.local`, `payorch`, `token-vault` |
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
    secret_file(&secrets_dir(), name).ok_or(std::env::VarError::NotPresent)
}

fn secrets_dir() -> std::path::PathBuf {
    std::env::var("SECRETS_DIR")
        .ok()
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| "/run/secrets".into())
        .into()
}

fn is_secret_name(name: &str) -> bool {
    name.starts_with(|c: char| c.is_ascii_uppercase())
        && name
            .chars()
            .all(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || c == '_')
}

fn secret_dirs(root: &std::path::Path) -> std::io::Result<Vec<std::path::PathBuf>> {
    let mut dirs = Vec::new();
    for entry in std::fs::read_dir(root)? {
        let path = entry?.path();
        let hidden = path
            .file_name()
            .is_some_and(|n| n.to_string_lossy().starts_with('.'));
        if !hidden && std::fs::metadata(&path)?.is_dir() {
            dirs.push(path);
        }
    }
    dirs.sort();
    Ok(dirs)
}

/// Fails if a mounted secret exists but cannot be read, so an unreadable file never reads as
/// "not set". A missing SECRETS_DIR is not an error.
pub fn check_secret_files(root: &std::path::Path) -> Result<(), String> {
    let dirs = match secret_dirs(root) {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(()),
        r => r.map_err(|e| format!("{}: {e}", root.display()))?,
    };
    for d in dirs {
        for entry in std::fs::read_dir(&d).map_err(|e| format!("{}: {e}", d.display()))? {
            let path = entry.map_err(|e| format!("{}: {e}", d.display()))?.path();
            if path
                .file_name()
                .is_some_and(|n| is_secret_name(&n.to_string_lossy()))
            {
                std::fs::read_to_string(&path).map_err(|e| format!("{}: {e}", path.display()))?;
            }
        }
    }
    Ok(())
}

/// The first `<root>/<secret>/<name>` file, with one trailing newline removed.
pub fn secret_file(root: &std::path::Path, name: &str) -> Option<String> {
    if !is_secret_name(name) {
        return None;
    }
    secret_dirs(root)
        .ok()?
        .into_iter()
        .find_map(|d| std::fs::read_to_string(d.join(name)).ok())
        .map(|v| v.strip_suffix('\n').map(str::to_string).unwrap_or(v))
}
use crate::service::{AccessPolicy, CallerSource};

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
        check_secret_files(&secrets_dir())?;
        let kms_key_id = env("VAULT_KMS_KEY_ID")
            .ok()
            .filter(|s| !s.trim().is_empty());
        let kek = parse_kek(&env("VAULT_KEK").unwrap_or_default())?;
        let has_kms = kms_key_id.is_some();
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
                callers: match env("VAULT_CALLER_SOURCE").unwrap_or_default().as_str() {
                    "" | "mesh" => CallerSource::Mesh {
                        trust_domain: env("VAULT_TRUST_DOMAIN")
                            .ok()
                            .filter(|s| !s.is_empty())
                            .unwrap_or_else(|| "cluster.local".into()),
                        namespace: env("VAULT_CALLER_NAMESPACE")
                            .ok()
                            .filter(|s| !s.is_empty())
                            .unwrap_or_else(|| "payorch".into()),
                        own: env("VAULT_SERVICE_ACCOUNT")
                            .ok()
                            .filter(|s| !s.is_empty())
                            .unwrap_or_else(|| "token-vault".into()),
                    },
                    // A laptop only: refused next to a real key store or database.
                    "header" if has_kms || env("VAULT_DATABASE_URL").is_ok_and(|s| !s.is_empty()) => {
                        return Err("VAULT_CALLER_SOURCE=header is refused with VAULT_KMS_KEY_ID or VAULT_DATABASE_URL".into())
                    }
                    "header" => CallerSource::Header,
                    other => {
                        return Err(format!(
                            "VAULT_CALLER_SOURCE must be mesh or header, not {other:?}"
                        ))
                    }
                },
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
    use super::{check_secret_files, secret_file};

    #[test]
    fn secrets_are_read_from_mounted_files() {
        use std::os::unix::fs::symlink;
        let root = std::env::temp_dir().join(format!("vault-secrets-{}", std::process::id()));
        // The layout Kubernetes writes: KEY -> ..data/KEY, ..data -> ..<timestamp>/.
        let secret = root.join("token-vault-keys");
        std::fs::create_dir_all(secret.join("..2026_11_15")).unwrap();
        std::fs::write(
            secret.join("..2026_11_15/VAULT_DATABASE_URL"),
            "postgres://db/vault\n",
        )
        .unwrap();
        symlink("..2026_11_15", secret.join("..data")).unwrap();
        symlink(
            "..data/VAULT_DATABASE_URL",
            secret.join("VAULT_DATABASE_URL"),
        )
        .unwrap();
        std::fs::create_dir_all(root.join(".hidden")).unwrap();
        std::fs::write(root.join(".hidden/VAULT_ADDR"), "x").unwrap();
        assert_eq!(
            secret_file(&root, "VAULT_DATABASE_URL").as_deref(),
            Some("postgres://db/vault")
        );
        assert_eq!(secret_file(&root, "VAULT_ADDR"), None);
        assert_eq!(secret_file(&root, "VAULT_MISSING"), None);
        assert_eq!(secret_file(&root, "../etc/passwd"), None);
        assert_eq!(secret_file(&root, "_X"), None);
        assert!(check_secret_files(&root).is_ok());
        assert!(check_secret_files(&root.join("absent")).is_ok());
        // A file that exists but cannot be read fails the check instead of reading as unset.
        let bad = secret.join("..2026_11_15/VAULT_FINGERPRINT_KEY");
        std::fs::write(&bad, [0xff, 0xfe]).unwrap();
        symlink(
            "..data/VAULT_FINGERPRINT_KEY",
            secret.join("VAULT_FINGERPRINT_KEY"),
        )
        .unwrap();
        assert!(check_secret_files(&root).is_err());
        std::fs::remove_dir_all(&root).unwrap();
    }
}
