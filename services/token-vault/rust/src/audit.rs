//! One structured audit line per vault call. Never contains card data: only the action, the caller,
//! the token, the outcome and a short detail such as the processor id or the stated reason.

use serde::Serialize;

use crate::error::VaultError;

#[derive(Serialize)]
pub struct AuditRecord {
    pub event: &'static str,
    pub action: &'static str,
    pub caller: String,
    pub token: String,
    pub outcome: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub detail: Option<String>,
}

impl AuditRecord {
    pub fn new<T>(
        action: &'static str,
        caller: &str,
        token: &str,
        result: &Result<T, VaultError>,
    ) -> Self {
        Self {
            event: "vault.audit",
            action,
            caller: caller.to_string(),
            token: token.to_string(),
            outcome: if result.is_ok() {
                "allowed"
            } else {
                "denied_or_failed"
            },
            error: result.as_ref().err().map(|e| e.to_string()),
            detail: None,
        }
    }

    pub fn with_detail(mut self, detail: &str) -> Self {
        let d: String = detail.chars().take(120).collect();
        self.detail = if d.is_empty() { None } else { Some(d) };
        self
    }
}

/// Written as its own JSON line on stdout, not inside a tracing message, so the log shipper reads
/// the fields directly and routes `vault.audit` records to the audit log group.
pub fn audit(record: AuditRecord) {
    println!("{}", serde_json::to_string(&record).unwrap_or_default());
}
