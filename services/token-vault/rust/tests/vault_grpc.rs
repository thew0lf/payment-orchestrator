//! End-to-end tests through a real gRPC server on a random port.

use std::collections::{HashMap, HashSet};
use std::sync::{Arc, Mutex};

use async_trait::async_trait;
use token_vault::crypto::LocalKeyProvider;
use token_vault::error::VaultError;
use token_vault::forward::{HttpSender, OutboundRequest, OutboundResponse};
use token_vault::pb::common::{RequestContext, TenantRef};
use token_vault::pb::vault::token_vault_service_client::TokenVaultServiceClient;
use token_vault::pb::vault::token_vault_service_server::TokenVaultServiceServer;
use token_vault::pb::vault::*;
use token_vault::service::{AccessPolicy, Vault};
use token_vault::store::MemoryStore;
use tonic::transport::Channel;
use tonic::Code;
use zeroize::Zeroizing;

/// Records what would have left the vault and answers like a processor that echoes the card.
#[derive(Default)]
struct FakeProcessor {
    seen: Mutex<Vec<(String, String, Vec<u8>)>>,
    time_out: bool,
}

#[async_trait]
impl HttpSender for FakeProcessor {
    async fn send(&self, req: OutboundRequest) -> Result<OutboundResponse, VaultError> {
        self.seen
            .lock()
            .unwrap()
            .push((req.method.clone(), req.url.to_string(), req.body.clone()));
        if self.time_out {
            return Ok(OutboundResponse {
                status: 0,
                headers: HashMap::new(),
                body: vec![],
                timed_out: true,
            });
        }
        let echo = format!(
            r#"{{"status":"approved","card":"{}"}}"#,
            String::from_utf8_lossy(&req.body)
                .split('"')
                .nth(3)
                .unwrap_or("")
        );
        Ok(OutboundResponse {
            status: 200,
            headers: HashMap::new(),
            body: echo.into_bytes(),
            timed_out: false,
        })
    }
}

fn set(v: &[&str]) -> HashSet<String> {
    v.iter().map(|s| s.to_string()).collect()
}

async fn start(
    http: Arc<FakeProcessor>,
    kek: Vec<(String, [u8; 32])>,
) -> TokenVaultServiceClient<Channel> {
    let vault = Vault {
        store: Arc::new(MemoryStore::default()),
        keys: Arc::new(LocalKeyProvider::new(kek)),
        http,
        fingerprint_key: Zeroizing::new(b"fingerprint-test-key".to_vec()),
        policy: AccessPolicy {
            callers: Default::default(),
            tokenize: set(&["hosted-fields"]),
            forward: set(&["connector-gateway"]),
            detokenize: set(&["break-glass"]),
            manage: set(&["connector-gateway"]),
            describe: set(&["connector-gateway"]),
            forward_hosts: HashMap::from([(
                "proc_sim".into(),
                vec!["api.processor.example".into()],
            )]),
        },
        bins: token_vault::bins::BinTable::parse("411111,GB,debit\n5,US,credit\n").unwrap(),
    };
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move {
        tonic::transport::Server::builder()
            .add_service(TokenVaultServiceServer::new(vault))
            .serve_with_incoming(tokio_stream::wrappers::TcpListenerStream::new(listener))
            .await
            .unwrap();
    });
    TokenVaultServiceClient::connect(format!("http://{addr}"))
        .await
        .unwrap()
}

fn ctx(tenant: &str) -> Option<RequestContext> {
    Some(RequestContext {
        tenant: Some(TenantRef {
            tenant_id: tenant.into(),
            brand_id: String::new(),
        }),
        ..Default::default()
    })
}

fn as_caller<T>(msg: T, caller: &str) -> tonic::Request<T> {
    let mut r = tonic::Request::new(msg);
    // What the mesh sidecar sets from the verified client certificate.
    let xfcc = format!(
        "By=spiffe://cluster.local/ns/payorch/sa/token-vault;Hash=00;URI=spiffe://cluster.local/ns/payorch/sa/{caller}"
    );
    r.metadata_mut()
        .insert("x-forwarded-client-cert", xfcc.parse().unwrap());
    r
}

fn kek() -> Vec<(String, [u8; 32])> {
    vec![("v1".into(), [9u8; 32])]
}

async fn tokenize(
    c: &mut TokenVaultServiceClient<Channel>,
    tenant: &str,
    customer: &str,
    pan: &str,
) -> TokenizeResponse {
    c.tokenize(as_caller(
        TokenizeRequest {
            context: ctx(tenant),
            pan: pan.into(),
            exp_month: 12,
            exp_year: 2030,
            cardholder_name: String::new(),
            customer_id: customer.into(),
        },
        "hosted-fields",
    ))
    .await
    .unwrap()
    .into_inner()
}

#[tokio::test]
async fn tokenize_returns_facts_never_the_card_and_is_idempotent() {
    let mut c = start(Arc::default(), kek()).await;
    let a = tokenize(&mut c, "ten_1", "cus_1", "4111 1111 1111 1111").await;
    let pm = a.payment_method.unwrap();
    let card = pm.card.clone().unwrap();
    assert!(pm.token.starts_with("vt_"));
    assert_eq!((card.bin.as_str(), card.last4.as_str()), ("411111", "1111"));
    assert!(!format!("{pm:?}{card:?}").contains("4111111111111111"));
    let b = tokenize(&mut c, "ten_1", "cus_1", "4111111111111111").await;
    assert_eq!(
        b.payment_method.unwrap().token,
        pm.token,
        "same card, same customer, same token"
    );
}

#[tokio::test]
async fn tokenize_rejects_bad_cards_and_unknown_callers() {
    let mut c = start(Arc::default(), kek()).await;
    let bad = c
        .tokenize(as_caller(
            TokenizeRequest {
                context: ctx("ten_1"),
                pan: "4111111111111112".into(),
                exp_month: 1,
                exp_year: 2030,
                ..Default::default()
            },
            "hosted-fields",
        ))
        .await;
    assert_eq!(bad.unwrap_err().code(), Code::InvalidArgument);
    let who = c
        .tokenize(as_caller(
            TokenizeRequest {
                context: ctx("ten_1"),
                pan: "4111111111111111".into(),
                exp_month: 1,
                exp_year: 2030,
                ..Default::default()
            },
            "connector-gateway",
        ))
        .await;
    assert_eq!(
        who.unwrap_err().code(),
        Code::PermissionDenied,
        "the core may never touch the vault"
    );
}

#[tokio::test]
async fn forward_inserts_the_card_only_for_allowed_hosts_and_redacts_echoes() {
    let http = Arc::new(FakeProcessor::default());
    let mut c = start(http.clone(), kek()).await;
    let token = tokenize(&mut c, "ten_1", "cus_1", "5555555555554444")
        .await
        .payment_method
        .unwrap()
        .token;
    let fwd = |url: &str| ForwardRequest {
        context: ctx("ten_1"),
        token: token.clone(),
        processor_id: "proc_sim".into(),
        url: url.into(),
        method: "post".into(),
        headers: HashMap::from([("content-type".into(), "application/json".into())]),
        body_template: br#"{"card":"{{pan}}","exp":"{{exp_month}}/{{exp_year}}"}"#.to_vec(),
        timeout_ms: 2000,
    };
    let ok = c
        .forward(as_caller(
            fwd("https://api.processor.example/charges"),
            "connector-gateway",
        ))
        .await
        .unwrap()
        .into_inner();
    assert_eq!(ok.status_code, 200);
    let body = String::from_utf8(ok.body).unwrap();
    assert!(
        !body.contains("5555555555554444") && body.contains("4444"),
        "echo redacted: {body}"
    );
    let seen = http.seen.lock().unwrap().clone();
    assert_eq!(seen.len(), 1);
    assert_eq!(seen[0].0, "POST");
    assert!(
        String::from_utf8_lossy(&seen[0].2).contains("5555555555554444"),
        "card inserted into the outbound body"
    );

    let evil = c
        .forward(as_caller(
            fwd("https://evil.example/charges"),
            "connector-gateway",
        ))
        .await;
    assert_eq!(evil.unwrap_err().code(), Code::PermissionDenied);
    let wrong_caller = c
        .forward(as_caller(
            fwd("https://api.processor.example/charges"),
            "risk-scoring",
        ))
        .await;
    assert_eq!(wrong_caller.unwrap_err().code(), Code::PermissionDenied);
    let other_tenant = c
        .forward(as_caller(
            ForwardRequest {
                context: ctx("ten_2"),
                ..fwd("https://api.processor.example/charges")
            },
            "connector-gateway",
        ))
        .await;
    assert_eq!(
        other_tenant.unwrap_err().code(),
        Code::NotFound,
        "tokens are tenant scoped"
    );
    assert_eq!(
        http.seen.lock().unwrap().len(),
        1,
        "nothing else left the vault"
    );
}

#[tokio::test]
async fn forward_timeout_is_reported_not_hidden() {
    let http = Arc::new(FakeProcessor {
        time_out: true,
        ..Default::default()
    });
    let mut c = start(http, kek()).await;
    let token = tokenize(&mut c, "ten_1", "cus_1", "4111111111111111")
        .await
        .payment_method
        .unwrap()
        .token;
    let r = c
        .forward(as_caller(
            ForwardRequest {
                context: ctx("ten_1"),
                token,
                processor_id: "proc_sim".into(),
                url: "https://api.processor.example/x".into(),
                body_template: b"{{pan}}".to_vec(),
                ..Default::default()
            },
            "connector-gateway",
        ))
        .await
        .unwrap()
        .into_inner();
    assert!(r.timed_out, "caller must treat this as UNKNOWN");
}

#[tokio::test]
async fn detokenize_needs_an_allowed_caller_and_a_reason() {
    let mut c = start(Arc::default(), kek()).await;
    let token = tokenize(&mut c, "ten_1", "cus_1", "4111111111111111")
        .await
        .payment_method
        .unwrap()
        .token;
    let denied = c
        .detokenize(as_caller(
            DetokenizeRequest {
                context: ctx("ten_1"),
                token: token.clone(),
                reason: "debug".into(),
            },
            "connector-gateway",
        ))
        .await;
    assert_eq!(denied.unwrap_err().code(), Code::PermissionDenied);
    let no_reason = c
        .detokenize(as_caller(
            DetokenizeRequest {
                context: ctx("ten_1"),
                token: token.clone(),
                reason: " ".into(),
            },
            "break-glass",
        ))
        .await;
    assert_eq!(no_reason.unwrap_err().code(), Code::InvalidArgument);
    let ok = c
        .detokenize(as_caller(
            DetokenizeRequest {
                context: ctx("ten_1"),
                token,
                reason: "INC-42 chargeback evidence".into(),
            },
            "break-glass",
        ))
        .await
        .unwrap()
        .into_inner();
    assert_eq!(
        (ok.pan.as_str(), ok.exp_month, ok.exp_year),
        ("4111111111111111", 12, 2030)
    );
}

#[tokio::test]
async fn account_updater_keeps_the_token_and_closed_accounts_disable_it() {
    let http = Arc::new(FakeProcessor::default());
    let mut c = start(http.clone(), kek()).await;
    let token = tokenize(&mut c, "ten_1", "cus_1", "4111111111111111")
        .await
        .payment_method
        .unwrap()
        .token;
    let up = c
        .update_card(as_caller(
            UpdateCardRequest {
                context: ctx("ten_1"),
                token: token.clone(),
                new_pan: "4012888888881881".into(),
                new_exp_month: 6,
                new_exp_year: 2031,
                updater_code: "NEW_ACCOUNT".into(),
            },
            "connector-gateway",
        ))
        .await
        .unwrap()
        .into_inner();
    let pm = up.payment_method.unwrap();
    assert_eq!(pm.token, token);
    assert_eq!(pm.card.unwrap().last4, "1881");
    let closed = c
        .update_card(as_caller(
            UpdateCardRequest {
                context: ctx("ten_1"),
                token: token.clone(),
                updater_code: "ACCOUNT_CLOSED".into(),
                ..Default::default()
            },
            "connector-gateway",
        ))
        .await
        .unwrap()
        .into_inner();
    assert!(closed.disabled);
    let blocked = c
        .forward(as_caller(
            ForwardRequest {
                context: ctx("ten_1"),
                token,
                processor_id: "proc_sim".into(),
                url: "https://api.processor.example/x".into(),
                body_template: b"{{pan}}".to_vec(),
                ..Default::default()
            },
            "connector-gateway",
        ))
        .await;
    assert_eq!(blocked.unwrap_err().code(), Code::InvalidArgument);
    assert!(http.seen.lock().unwrap().is_empty());
}

#[tokio::test]
async fn delete_erases() {
    let mut c = start(Arc::default(), kek()).await;
    let token = tokenize(&mut c, "ten_1", "cus_1", "4111111111111111")
        .await
        .payment_method
        .unwrap()
        .token;
    c.delete(as_caller(
        DeleteRequest {
            context: ctx("ten_1"),
            token: token.clone(),
        },
        "connector-gateway",
    ))
    .await
    .unwrap();
    let gone = c
        .detokenize(as_caller(
            DetokenizeRequest {
                context: ctx("ten_1"),
                token,
                reason: "check".into(),
            },
            "break-glass",
        ))
        .await;
    assert_eq!(gone.unwrap_err().code(), Code::NotFound);
}

#[tokio::test]
async fn describe_token_returns_card_facts_to_allowed_callers_only() {
    let mut c = start(Arc::default(), kek()).await;
    let t = tokenize(&mut c, "ten_1", "cus_1", "4111111111111111").await;
    let token = t.payment_method.unwrap().token;
    let facts = c
        .describe_token(as_caller(
            DescribeTokenRequest {
                context: ctx("ten_1"),
                token: token.clone(),
            },
            "connector-gateway",
        ))
        .await
        .unwrap()
        .into_inner();
    let card = facts.payment_method.unwrap().card.unwrap();
    assert_eq!((card.bin.as_str(), card.last4.as_str()), ("411111", "1111"));
    assert_eq!(
        (card.issuer_country.as_str(), card.funding.as_str()),
        ("GB", "debit")
    );
    assert!(!card.fingerprint.is_empty());
    assert!(!format!("{card:?}").contains("4111111111111111"));
    let refused = c
        .describe_token(as_caller(
            DescribeTokenRequest {
                context: ctx("ten_1"),
                token: token.clone(),
            },
            "hosted-fields",
        ))
        .await
        .unwrap_err();
    assert_eq!(refused.code(), tonic::Code::PermissionDenied);
    let other_tenant = c
        .describe_token(as_caller(
            DescribeTokenRequest {
                context: ctx("ten_2"),
                token,
            },
            "connector-gateway",
        ))
        .await
        .unwrap_err();
    assert_eq!(other_tenant.code(), tonic::Code::NotFound);
}
