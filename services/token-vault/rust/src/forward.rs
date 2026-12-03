//! Forward: send a processor request with the card inserted, so the card leaves the vault only
//! inside a TLS session to an allow-listed processor host.

use std::collections::HashMap;
use std::time::Duration;

use async_trait::async_trait;
use url::Url;

use crate::error::VaultError;

/// Outbound HTTP request after placeholder substitution.
pub struct OutboundRequest {
    pub method: String,
    pub url: Url,
    pub headers: HashMap<String, String>,
    pub body: Vec<u8>,
    pub timeout: Duration,
}

/// Response from the processor.
pub struct OutboundResponse {
    pub status: u16,
    pub headers: HashMap<String, String>,
    pub body: Vec<u8>,
    pub timed_out: bool,
}

/// HTTP port, so tests can assert exactly what would have left the vault.
#[async_trait]
pub trait HttpSender: Send + Sync {
    async fn send(&self, req: OutboundRequest) -> Result<OutboundResponse, VaultError>;
}

/// Real sender over rustls. Redirects are refused: a redirect could move the card to a host that is
/// not on the allow list.
pub struct ReqwestSender {
    client: reqwest::Client,
}

impl ReqwestSender {
    pub fn new() -> Self {
        let client = reqwest::Client::builder()
            .redirect(reqwest::redirect::Policy::none())
            .https_only(true)
            .build()
            .expect("TLS client");
        Self { client }
    }
}

impl Default for ReqwestSender {
    fn default() -> Self {
        Self::new()
    }
}

#[async_trait]
impl HttpSender for ReqwestSender {
    async fn send(&self, req: OutboundRequest) -> Result<OutboundResponse, VaultError> {
        let method = reqwest::Method::from_bytes(req.method.as_bytes())
            .map_err(|e| VaultError::InvalidRequest(e.to_string()))?;
        let mut builder = self
            .client
            .request(method, req.url)
            .timeout(req.timeout)
            .body(req.body);
        for (k, v) in &req.headers {
            builder = builder.header(k, v);
        }
        match builder.send().await {
            Ok(resp) => {
                let status = resp.status().as_u16();
                let headers = resp
                    .headers()
                    .iter()
                    .filter_map(|(k, v)| v.to_str().ok().map(|v| (k.to_string(), v.to_string())))
                    .collect();
                let body = resp
                    .bytes()
                    .await
                    .map_err(|e| VaultError::Forward(e.to_string()))?
                    .to_vec();
                Ok(OutboundResponse {
                    status,
                    headers,
                    body,
                    timed_out: false,
                })
            }
            // A timeout is UNKNOWN for the caller: the processor may have acted.
            Err(e) if e.is_timeout() => Ok(OutboundResponse {
                status: 0,
                headers: HashMap::new(),
                body: Vec::new(),
                timed_out: true,
            }),
            Err(e) => Err(VaultError::Forward(e.without_url().to_string())),
        }
    }
}

/// Checks the destination against the processor's allow list: HTTPS, exact host, default port.
pub fn check_destination(
    allow: &HashMap<String, Vec<String>>,
    processor_id: &str,
    url: &str,
) -> Result<Url, VaultError> {
    let parsed =
        Url::parse(url).map_err(|_| VaultError::DestinationNotAllowed("unparseable url".into()))?;
    if parsed.scheme() != "https" {
        return Err(VaultError::DestinationNotAllowed("https required".into()));
    }
    if parsed.username() != "" || parsed.password().is_some() {
        return Err(VaultError::DestinationNotAllowed(
            "credentials in url".into(),
        ));
    }
    // Url drops the scheme's default port, so any port left is a non-default one.
    if parsed.port().is_some() {
        return Err(VaultError::DestinationNotAllowed("non-default port".into()));
    }
    let host = parsed.host_str().unwrap_or_default().to_ascii_lowercase();
    let hosts = allow
        .get(processor_id)
        .ok_or_else(|| VaultError::DestinationNotAllowed(format!("processor {processor_id}")))?;
    if !hosts.iter().any(|h| h.eq_ignore_ascii_case(&host)) {
        return Err(VaultError::DestinationNotAllowed(host));
    }
    Ok(parsed)
}

/// Replaces `{{pan}}`, `{{exp_month}}` and `{{exp_year}}` in the body template. Placeholders in
/// headers or the URL are refused, so the card can only travel in the TLS-protected body.
pub fn render(
    template: &[u8],
    pan: &str,
    exp_month: i32,
    exp_year: i32,
) -> Result<Vec<u8>, VaultError> {
    let text = std::str::from_utf8(template)
        .map_err(|_| VaultError::InvalidRequest("body template must be UTF-8".into()))?;
    if !text.contains("{{pan}}") {
        return Err(VaultError::InvalidRequest(
            "body template has no {{pan}} placeholder".into(),
        ));
    }
    if text.contains("{{cvv}}") {
        return Err(VaultError::InvalidRequest(
            "the vault never holds a CVV".into(),
        ));
    }
    Ok(text
        .replace("{{pan}}", pan)
        .replace("{{exp_month}}", &format!("{exp_month:02}"))
        .replace("{{exp_year}}", &exp_year.to_string())
        .into_bytes())
}

/// Removes any echo of the card number from a processor response before it leaves the vault.
pub fn redact(body: &[u8], pan: &str) -> Vec<u8> {
    match std::str::from_utf8(body) {
        Ok(text) if text.contains(pan) => {
            let masked = format!("{}{}", "*".repeat(pan.len() - 4), &pan[pan.len() - 4..]);
            text.replace(pan, &masked).into_bytes()
        }
        _ => body.to_vec(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn allow() -> HashMap<String, Vec<String>> {
        HashMap::from([(
            "proc_sim".to_string(),
            vec!["api.processor.example".to_string()],
        )])
    }

    #[test]
    fn destination_rules() {
        assert!(check_destination(
            &allow(),
            "proc_sim",
            "https://api.processor.example/v1/charges"
        )
        .is_ok());
        assert!(
            check_destination(&allow(), "proc_sim", "http://api.processor.example/v1").is_err()
        );
        assert!(check_destination(&allow(), "proc_sim", "https://evil.example/v1").is_err());
        assert!(check_destination(
            &allow(),
            "proc_sim",
            "https://api.processor.example:8443/v1"
        )
        .is_err());
        assert!(
            check_destination(&allow(), "proc_sim", "https://api.processor.example:443/v1").is_ok()
        );
        assert!(check_destination(
            &allow(),
            "proc_sim",
            "https://api.processor.example.evil.example/"
        )
        .is_err());
        assert!(check_destination(
            &allow(),
            "proc_sim",
            "https://user:pw@api.processor.example/"
        )
        .is_err());
        assert!(check_destination(&allow(), "other", "https://api.processor.example/").is_err());
    }

    #[test]
    fn render_and_redact() {
        let body = render(
            br#"{"card":"{{pan}}","exp":"{{exp_month}}/{{exp_year}}"}"#,
            "4111111111111111",
            3,
            2030,
        )
        .unwrap();
        assert_eq!(body, br#"{"card":"4111111111111111","exp":"03/2030"}"#);
        assert!(render(b"{}", "4111111111111111", 1, 2030).is_err());
        assert!(render(b"{{pan}} {{cvv}}", "4111111111111111", 1, 2030).is_err());
        let out = redact(br#"{"echo":"4111111111111111"}"#, "4111111111111111");
        assert_eq!(out, br#"{"echo":"************1111"}"#);
    }
}
