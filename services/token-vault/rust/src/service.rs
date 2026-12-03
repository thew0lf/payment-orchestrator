//! gRPC implementation of `payorch.vault.v1.TokenVaultService`.

use std::collections::{HashMap, HashSet};
use std::sync::Arc;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use tonic::{Request, Response, Status};
use zeroize::Zeroizing;

use crate::audit::{audit, AuditRecord};
use crate::bins::BinTable;
use crate::crypto::{self, KeyProvider};
use crate::error::VaultError;
use crate::forward::{self, HttpSender, OutboundRequest};
use crate::pb::common::{
    CardBrand, CardFacts, PaymentMethodRef, PaymentMethodType, RequestContext, TokenScope,
};
use crate::pb::vault::token_vault_service_server::TokenVaultService;
use crate::pb::vault::*;
use crate::store::{CardRecord, CardStore};

/// Where the caller's identity comes from.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum CallerSource {
    /// The mesh sidecar terminates mTLS and appends an element for the verified client certificate
    /// to `x-forwarded-client-cert` (Envoy APPEND_FORWARD), keeping any value the client sent. So
    /// the vault accepts only a header with exactly one element, whose `By` is the vault's own
    /// identity `spiffe://<trust_domain>/ns/<namespace>/sa/<own>` and whose `URI` is
    /// `spiffe://<trust_domain>/ns/<namespace>/sa/<caller>`. Anything else is anonymous.
    Mesh {
        trust_domain: String,
        namespace: String,
        own: String,
    },
    /// `x-caller-id` as sent by the client. Only for a laptop without the mesh.
    Header,
}

impl Default for CallerSource {
    fn default() -> Self {
        CallerSource::Mesh {
            trust_domain: "cluster.local".into(),
            namespace: "payorch".into(),
            own: "token-vault".into(),
        }
    }
}

impl CallerSource {
    pub fn identify(&self, md: &tonic::metadata::MetadataMap) -> String {
        let found = match self {
            CallerSource::Header => md
                .get(CALLER_HEADER)
                .and_then(|v| v.to_str().ok())
                .map(str::to_string),
            CallerSource::Mesh {
                trust_domain,
                namespace,
                own,
            } => {
                let mut all = md.get_all(XFCC_HEADER).iter();
                match (all.next(), all.next()) {
                    (Some(v), None) => {
                        v.to_str().ok().and_then(xfcc_by_uri).and_then(|(by, uri)| {
                            let prefix = format!("spiffe://{trust_domain}/ns/{namespace}/sa/");
                            (by == format!("{prefix}{own}"))
                                .then(|| uri.strip_prefix(&prefix).map(str::to_string))
                                .flatten()
                        })
                    }
                    _ => None,
                }
            }
        };
        found
            .filter(|c| {
                !c.is_empty()
                    && c.chars()
                        .all(|ch| ch.is_ascii_alphanumeric() || ch == '-' || ch == '.')
            })
            .unwrap_or_else(|| "anonymous".into())
    }
}

/// `By` and `URI` of the only element in an `x-forwarded-client-cert` value, or None when the value
/// holds more than one element, or not exactly one of each key.
fn xfcc_by_uri(value: &str) -> Option<(String, String)> {
    let mut elements: Vec<Vec<(String, String)>> = vec![vec![]];
    let (mut key, mut val, mut in_key, mut quoted) = (String::new(), String::new(), true, false);
    let push = |elements: &mut Vec<Vec<(String, String)>>, key: &mut String, val: &mut String| {
        if !key.is_empty() {
            elements
                .last_mut()
                .unwrap()
                .push((std::mem::take(key), std::mem::take(val)));
        }
        key.clear();
        val.clear();
    };
    let mut chars = value.chars();
    while let Some(c) = chars.next() {
        match c {
            '\\' if quoted => val.extend(chars.next()),
            '"' if !in_key => quoted = !quoted,
            '=' if in_key => in_key = false,
            ';' if !quoted => {
                push(&mut elements, &mut key, &mut val);
                in_key = true;
            }
            ',' if !quoted => {
                push(&mut elements, &mut key, &mut val);
                elements.push(vec![]);
                in_key = true;
            }
            _ if in_key => key.push(c),
            _ => val.push(c),
        }
    }
    if quoted {
        return None;
    }
    push(&mut elements, &mut key, &mut val);
    if elements.len() != 1 {
        return None;
    }
    let only = |key: &str| {
        let mut found = elements[0]
            .iter()
            .filter(|(k, _)| k.trim().eq_ignore_ascii_case(key));
        match (found.next(), found.next()) {
            (Some((_, v)), None) => Some(v.trim().to_string()),
            _ => None,
        }
    };
    Some((only("By")?, only("URI")?))
}

/// Who may do what. Caller ids are service account names (see [`CallerSource`]).
#[derive(Clone, Debug, Default)]
pub struct AccessPolicy {
    /// How the caller is identified.
    pub callers: CallerSource,
    pub tokenize: HashSet<String>,
    pub forward: HashSet<String>,
    pub detokenize: HashSet<String>,
    pub manage: HashSet<String>,
    /// Callers that may read card facts (DescribeToken); never the PAN.
    pub describe: HashSet<String>,
    /// Processor id to allowed hosts for Forward.
    pub forward_hosts: HashMap<String, Vec<String>>,
}

pub struct Vault {
    pub store: Arc<dyn CardStore>,
    pub keys: Arc<dyn KeyProvider>,
    pub http: Arc<dyn HttpSender>,
    pub fingerprint_key: Zeroizing<Vec<u8>>,
    pub policy: AccessPolicy,
    /// Issuing country and funding by BIN prefix.
    pub bins: BinTable,
}

const CALLER_HEADER: &str = "x-caller-id";
const XFCC_HEADER: &str = "x-forwarded-client-cert";

fn tenant(ctx: &Option<RequestContext>) -> Result<String, VaultError> {
    ctx.as_ref()
        .and_then(|c| c.tenant.as_ref())
        .map(|t| t.tenant_id.clone())
        .filter(|t| !t.is_empty())
        .ok_or_else(|| VaultError::InvalidRequest("tenant is required".into()))
}

fn allow(set: &HashSet<String>, who: &str, action: &'static str) -> Result<(), VaultError> {
    if set.contains(who) {
        Ok(())
    } else {
        Err(VaultError::Forbidden(who.to_string(), action))
    }
}

fn now() -> prost_types::Timestamp {
    let d = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default();
    prost_types::Timestamp {
        seconds: d.as_secs() as i64,
        nanos: d.subsec_nanos() as i32,
    }
}

fn brand_enum(brand: &str) -> i32 {
    (match brand {
        "visa" => CardBrand::Visa,
        "mastercard" => CardBrand::Mastercard,
        "amex" => CardBrand::Amex,
        "discover" => CardBrand::Discover,
        "jcb" => CardBrand::Jcb,
        "diners" => CardBrand::Diners,
        "unionpay" => CardBrand::Unionpay,
        _ => CardBrand::Unspecified,
    }) as i32
}

fn method_ref(bins: &BinTable, r: &CardRecord) -> PaymentMethodRef {
    let (issuer_country, funding) = bins.lookup(&r.bin);
    PaymentMethodRef {
        r#type: PaymentMethodType::Card as i32,
        token: r.token.clone(),
        token_scope: TokenScope::PlatformVault as i32,
        card: Some(CardFacts {
            brand: brand_enum(&r.brand),
            bin: r.bin.clone(),
            last4: r.last4.clone(),
            issuer_country,
            funding,
            exp_month: r.exp_month,
            exp_year: r.exp_year,
            fingerprint: r.fingerprint.clone(),
        }),
    }
}

fn validate_expiry(month: i32, year: i32) -> Result<(), VaultError> {
    if !(1..=12).contains(&month) || !(2000..=2100).contains(&year) {
        return Err(VaultError::InvalidRequest("invalid expiry".into()));
    }
    Ok(())
}

/// Card number and expiry are sealed together as `pan|mm|yyyy`.
fn card_plaintext(pan: &str, month: i32, year: i32) -> Zeroizing<Vec<u8>> {
    Zeroizing::new(format!("{pan}|{month}|{year}").into_bytes())
}

impl Vault {
    async fn seal_record(
        &self,
        token: &str,
        tenant_id: &str,
        customer_id: &str,
        pan: &str,
        month: i32,
        year: i32,
    ) -> Result<CardRecord, VaultError> {
        let data_key = crypto::new_data_key();
        let sealed_card = crypto::seal(
            &data_key,
            &card_plaintext(pan, month, year),
            token.as_bytes(),
        )?;
        let version = self.keys.current_version();
        let wrapped_key = self
            .keys
            .wrap(&version, &data_key, token.as_bytes())
            .await?;
        Ok(CardRecord {
            token: token.to_string(),
            tenant_id: tenant_id.to_string(),
            customer_id: customer_id.to_string(),
            sealed_card,
            wrapped_key,
            key_version: version,
            brand: crypto::brand(pan).to_string(),
            bin: pan[..6].to_string(),
            last4: pan[pan.len() - 4..].to_string(),
            exp_month: month,
            exp_year: year,
            fingerprint: crypto::fingerprint(&self.fingerprint_key, pan),
            created_at_unix: now().seconds,
            disabled: false,
        })
    }

    /// Opens a record. The returned values are zeroized on drop.
    async fn open_record(
        &self,
        r: &CardRecord,
    ) -> Result<(Zeroizing<String>, i32, i32), VaultError> {
        let data_key = self
            .keys
            .unwrap(&r.key_version, &r.wrapped_key, r.token.as_bytes())
            .await?;
        let plain = Zeroizing::new(crypto::open(&data_key, &r.sealed_card, r.token.as_bytes())?);
        let text =
            std::str::from_utf8(&plain).map_err(|_| VaultError::Crypto("corrupt record".into()))?;
        let mut parts = text.splitn(3, '|');
        let pan = Zeroizing::new(parts.next().unwrap_or_default().to_string());
        let month = parts
            .next()
            .and_then(|m| m.parse().ok())
            .ok_or_else(|| VaultError::Crypto("corrupt record".into()))?;
        let year = parts
            .next()
            .and_then(|y| y.parse().ok())
            .ok_or_else(|| VaultError::Crypto("corrupt record".into()))?;
        Ok((pan, month, year))
    }
}

#[tonic::async_trait]
impl TokenVaultService for Vault {
    async fn tokenize(
        &self,
        request: Request<TokenizeRequest>,
    ) -> Result<Response<TokenizeResponse>, Status> {
        let who = self.policy.callers.identify(request.metadata());
        let req = request.into_inner();
        let result: Result<TokenizeResponse, VaultError> = async {
            allow(&self.policy.tokenize, &who, "tokenize")?;
            let tenant_id = tenant(&req.context)?;
            let pan = Zeroizing::new(
                req.pan
                    .chars()
                    .filter(|c| !c.is_whitespace())
                    .collect::<String>(),
            );
            if !crypto::luhn_valid(&pan) {
                return Err(VaultError::InvalidCard);
            }
            validate_expiry(req.exp_month, req.exp_year)?;
            let fp = crypto::fingerprint(&self.fingerprint_key, &pan);
            // Idempotent per customer and card: the same card returns the same token.
            if let Some(existing) = self
                .store
                .find_by_fingerprint(&tenant_id, &req.customer_id, &fp)
                .await?
            {
                if existing.exp_month == req.exp_month && existing.exp_year == req.exp_year {
                    return Ok(TokenizeResponse {
                        payment_method: Some(method_ref(&self.bins, &existing)),
                        created_at: Some(prost_types::Timestamp {
                            seconds: existing.created_at_unix,
                            nanos: 0,
                        }),
                        key_version: existing.key_version,
                    });
                }
            }
            let token = format!("vt_{}", ulid::Ulid::new().to_string().to_lowercase());
            let record = self
                .seal_record(
                    &token,
                    &tenant_id,
                    &req.customer_id,
                    &pan,
                    req.exp_month,
                    req.exp_year,
                )
                .await?;
            let response = TokenizeResponse {
                payment_method: Some(method_ref(&self.bins, &record)),
                created_at: Some(now()),
                key_version: record.key_version.clone(),
            };
            self.store.put(record).await?;
            Ok(response)
        }
        .await;
        let token = result
            .as_ref()
            .ok()
            .and_then(|r| r.payment_method.as_ref())
            .map(|p| p.token.clone())
            .unwrap_or_default();
        audit(AuditRecord::new("tokenize", &who, &token, &result));
        result.map(Response::new).map_err(Into::into)
    }

    async fn forward(
        &self,
        request: Request<ForwardRequest>,
    ) -> Result<Response<ForwardResponse>, Status> {
        let who = self.policy.callers.identify(request.metadata());
        let req = request.into_inner();
        let result: Result<ForwardResponse, VaultError> = async {
            allow(&self.policy.forward, &who, "forward")?;
            let tenant_id = tenant(&req.context)?;
            let url = forward::check_destination(
                &self.policy.forward_hosts,
                &req.processor_id,
                &req.url,
            )?;
            for (k, v) in &req.headers {
                if v.contains("{{") || k.contains("{{") {
                    return Err(VaultError::InvalidRequest(
                        "placeholders are allowed only in the body".into(),
                    ));
                }
            }
            let record = self.store.get(&tenant_id, &req.token).await?;
            if record.disabled {
                return Err(VaultError::InvalidRequest("token is disabled".into()));
            }
            let (pan, month, year) = self.open_record(&record).await?;
            let body = Zeroizing::new(forward::render(&req.body_template, &pan, month, year)?);
            let timeout = Duration::from_millis(if req.timeout_ms > 0 {
                req.timeout_ms as u64
            } else {
                15_000
            });
            let method = if req.method.is_empty() {
                "POST".to_string()
            } else {
                req.method.to_ascii_uppercase()
            };
            let resp = self
                .http
                .send(OutboundRequest {
                    method,
                    url,
                    headers: req.headers.clone(),
                    body: body.to_vec(),
                    timeout,
                })
                .await?;
            Ok(ForwardResponse {
                status_code: i32::from(resp.status),
                headers: resp.headers,
                body: forward::redact(&resp.body, &pan),
                timed_out: resp.timed_out,
            })
        }
        .await;
        audit(
            AuditRecord::new("forward", &who, &req.token, &result).with_detail(&req.processor_id),
        );
        result.map(Response::new).map_err(Into::into)
    }

    async fn detokenize(
        &self,
        request: Request<DetokenizeRequest>,
    ) -> Result<Response<DetokenizeResponse>, Status> {
        let who = self.policy.callers.identify(request.metadata());
        let req = request.into_inner();
        let result: Result<DetokenizeResponse, VaultError> = async {
            allow(&self.policy.detokenize, &who, "detokenize")?;
            if req.reason.trim().is_empty() {
                return Err(VaultError::InvalidRequest(
                    "a reason is required and is audited".into(),
                ));
            }
            let tenant_id = tenant(&req.context)?;
            let record = self.store.get(&tenant_id, &req.token).await?;
            let (pan, month, year) = self.open_record(&record).await?;
            Ok(DetokenizeResponse {
                pan: pan.to_string(),
                exp_month: month,
                exp_year: year,
            })
        }
        .await;
        audit(AuditRecord::new("detokenize", &who, &req.token, &result).with_detail(&req.reason));
        result.map(Response::new).map_err(Into::into)
    }

    async fn delete(
        &self,
        request: Request<DeleteRequest>,
    ) -> Result<Response<DeleteResponse>, Status> {
        let who = self.policy.callers.identify(request.metadata());
        let req = request.into_inner();
        let result: Result<DeleteResponse, VaultError> = async {
            allow(&self.policy.manage, &who, "delete")?;
            let tenant_id = tenant(&req.context)?;
            self.store.delete(&tenant_id, &req.token).await?;
            Ok(DeleteResponse {
                deleted_at: Some(now()),
            })
        }
        .await;
        audit(AuditRecord::new("delete", &who, &req.token, &result));
        result.map(Response::new).map_err(Into::into)
    }

    async fn update_card(
        &self,
        request: Request<UpdateCardRequest>,
    ) -> Result<Response<UpdateCardResponse>, Status> {
        let who = self.policy.callers.identify(request.metadata());
        let req = request.into_inner();
        let result: Result<UpdateCardResponse, VaultError> = async {
            allow(&self.policy.manage, &who, "update_card")?;
            let tenant_id = tenant(&req.context)?;
            let mut record = self.store.get(&tenant_id, &req.token).await?;
            // Account updater "closed" codes disable the token; nothing else changes.
            if matches!(
                req.updater_code.as_str(),
                "ACCOUNT_CLOSED" | "CONTACT_CARDHOLDER"
            ) {
                record.disabled = true;
                let response = UpdateCardResponse {
                    payment_method: Some(method_ref(&self.bins, &record)),
                    disabled: true,
                };
                self.store.put(record).await?;
                return Ok(response);
            }
            let (old_pan, old_month, old_year) = self.open_record(&record).await?;
            let pan = if req.new_pan.is_empty() {
                old_pan.to_string()
            } else {
                req.new_pan.clone()
            };
            let month = if req.new_exp_month == 0 {
                old_month
            } else {
                req.new_exp_month
            };
            let year = if req.new_exp_year == 0 {
                old_year
            } else {
                req.new_exp_year
            };
            if !crypto::luhn_valid(&pan) {
                return Err(VaultError::InvalidCard);
            }
            validate_expiry(month, year)?;
            // The token stays the same, so subscriptions keep working; the record is re-sealed with a new data key.
            let updated = self
                .seal_record(
                    &record.token,
                    &tenant_id,
                    &record.customer_id,
                    &pan,
                    month,
                    year,
                )
                .await?;
            let response = UpdateCardResponse {
                payment_method: Some(method_ref(&self.bins, &updated)),
                disabled: false,
            };
            self.store.put(updated).await?;
            Ok(response)
        }
        .await;
        audit(
            AuditRecord::new("update_card", &who, &req.token, &result)
                .with_detail(&req.updater_code),
        );
        result.map(Response::new).map_err(Into::into)
    }

    async fn describe_token(
        &self,
        request: Request<DescribeTokenRequest>,
    ) -> Result<Response<DescribeTokenResponse>, Status> {
        let who = self.policy.callers.identify(request.metadata());
        let req = request.into_inner();
        let result: Result<DescribeTokenResponse, VaultError> = async {
            allow(&self.policy.describe, &who, "describe_token")?;
            let tenant_id = tenant(&req.context)?;
            let record = self.store.get(&tenant_id, &req.token).await?;
            Ok(DescribeTokenResponse {
                payment_method: Some(method_ref(&self.bins, &record)),
                disabled: record.disabled,
            })
        }
        .await;
        audit(AuditRecord::new(
            "describe_token",
            &who,
            &req.token,
            &result,
        ));
        result.map(Response::new).map_err(Into::into)
    }
}

#[cfg(test)]
mod caller_tests {
    use super::*;

    fn md(pairs: &[(&'static str, &str)]) -> tonic::metadata::MetadataMap {
        let mut m = tonic::metadata::MetadataMap::new();
        for (k, v) in pairs {
            m.insert(*k, v.parse().unwrap());
        }
        m
    }

    const BY: &str = "By=spiffe://cluster.local/ns/payorch/sa/token-vault;Hash=ab12";

    #[test]
    fn mesh_identity_is_the_service_account_in_the_client_certificate() {
        let mesh = CallerSource::default();
        let ok =
            format!("{BY};Subject=\"\";URI=spiffe://cluster.local/ns/payorch/sa/connector-gateway");
        assert_eq!(
            mesh.identify(&md(&[("x-forwarded-client-cert", &ok)])),
            "connector-gateway"
        );
        // Two header entries are refused even when each holds one element.
        let mut two = md(&[("x-forwarded-client-cert", &ok)]);
        two.append("x-forwarded-client-cert", ok.parse().unwrap());
        assert_eq!(mesh.identify(&two), "anonymous");
        // The client-supplied header means nothing in mesh mode.
        assert_eq!(
            mesh.identify(&md(&[("x-caller-id", "connector-gateway")])),
            "anonymous"
        );
        for bad in [
            format!("{BY};URI=spiffe://cluster.local/ns/other/sa/connector-gateway"),
            format!("{BY};URI=spiffe://evil.example/ns/payorch/sa/connector-gateway"),
            format!("{BY};URI=spiffe://cluster.local/ns/payorch/sa/connector-gateway/x"),
            format!("{BY};URI=spiffe://cluster.local/ns/payorch/sa/a,{BY};URI=spiffe://cluster.local/ns/payorch/sa/b"),
            format!("{BY};URI=spiffe://cluster.local/ns/payorch/sa/a;URI=spiffe://cluster.local/ns/payorch/sa/b"),
            format!("{BY};Subject=\"CN=x;URI=spiffe://cluster.local/ns/payorch/sa/connector-gateway\""),
            format!("{BY};Subject=\"unterminated;URI=spiffe://cluster.local/ns/payorch/sa/connector-gateway"),
            BY.to_string(),
            "Hash=00;URI=spiffe://cluster.local/ns/payorch/sa/connector-gateway".to_string(),
            "By=spiffe://cluster.local/ns/payorch/sa/other;URI=spiffe://cluster.local/ns/payorch/sa/connector-gateway".to_string(),
            // A client-sent value ahead of the element the sidecar appends.
            format!("{BY};URI=spiffe://cluster.local/ns/payorch/sa/connector-gateway,{BY};URI=spiffe://cluster.local/ns/payorch/sa/router"),
            format!("{BY};Subject=\"x,{BY};URI=spiffe://cluster.local/ns/payorch/sa/router"),
        ] {
            assert_eq!(mesh.identify(&md(&[("x-forwarded-client-cert", &bad)])), "anonymous", "{bad}");
        }
    }

    #[test]
    fn header_mode_reads_the_caller_header() {
        assert_eq!(
            CallerSource::Header.identify(&md(&[("x-caller-id", "connector-gateway")])),
            "connector-gateway"
        );
        assert_eq!(CallerSource::Header.identify(&md(&[])), "anonymous");
    }
}
