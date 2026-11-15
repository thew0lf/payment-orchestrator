//! Re-wraps data keys under the current KEK version, in batches, and reports what is left under
//! each version. Run as `token-vault rewrap`.
//!
//! Only the wrapped data key changes; card ciphertext is never touched. Each record is updated only
//! if the row still holds exactly the wrapped key the job read, so a card re-sealed or changed
//! meanwhile is left alone, and the job can be stopped and started again at any point: a later run
//! picks up the records still under an old version. A `VAULT_KEK` version, other than the current
//! one, with no records left when the run ends is reported as retired. Moving records from environment keys to KMS is the same run with
//! `VAULT_KMS_KEY_ID` set, since the KMS key is then the current version.

use serde::Serialize;

use crate::crypto::KeyProvider;
use crate::error::VaultError;
use crate::pg::PgStore;

#[derive(Debug, Default, Serialize, PartialEq)]
pub struct Report {
    pub current: String,
    pub rewrapped: u64,
    /// Records another writer changed while the job held them; picked up by a later run.
    pub skipped: u64,
    /// Records that could not be opened (their version's key is not configured).
    pub failed: u64,
    /// Records per version after the run.
    pub versions: Vec<(String, i64)>,
    /// `VAULT_KEK` versions, other than the current one, with no records left when the run ended.
    pub retired: Vec<String>,
}

/// Runs batches of `batch` records until none are left under an old version, or `max_batches`
/// have run. Logs one progress line per batch.
pub async fn run(
    store: &PgStore,
    keys: &dyn KeyProvider,
    batch: i64,
    max_batches: Option<u64>,
    retired_before: &[String],
) -> Result<Report, VaultError> {
    let current = keys.current_version();
    let mut report = Report {
        current: current.clone(),
        ..Default::default()
    };
    let mut cursor: Option<(String, String)> = None;
    let mut batches = 0u64;
    loop {
        if max_batches.is_some_and(|m| batches >= m) {
            break;
        }
        let page = store
            .not_under(
                &current,
                cursor.as_ref().map(|(t, k)| (t.as_str(), k.as_str())),
                batch,
            )
            .await?;
        if page.is_empty() {
            break;
        }
        for record in &page {
            let opened = keys
                .unwrap(
                    &record.key_version,
                    &record.wrapped_key,
                    record.token.as_bytes(),
                )
                .await;
            let data_key = match opened {
                Ok(k) => k,
                Err(e) => {
                    report.failed += 1;
                    tracing::warn!(token = %record.token, version = %record.key_version, error = %e, "rewrap: record not opened");
                    continue;
                }
            };
            let mut moved = record.clone();
            moved.wrapped_key = keys
                .wrap(&current, &data_key, record.token.as_bytes())
                .await?;
            moved.key_version = current.clone();
            if store.rewrap(&moved, record).await? {
                report.rewrapped += 1;
            } else {
                report.skipped += 1;
            }
        }
        let last = page.last().expect("non-empty page");
        cursor = Some((last.tenant_id.clone(), last.token.clone()));
        batches += 1;
        tracing::info!(
            batch = batches,
            rewrapped = report.rewrapped,
            skipped = report.skipped,
            failed = report.failed,
            "rewrap progress"
        );
    }
    report.versions = store.versions().await?;
    report.retired = retired_before
        .iter()
        .filter(|v| **v != current && !report.versions.iter().any(|(have, n)| have == *v && *n > 0))
        .cloned()
        .collect();
    Ok(report)
}
