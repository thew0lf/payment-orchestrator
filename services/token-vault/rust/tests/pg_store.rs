//! The PostgreSQL store against a real database: VAULT_TEST_DATABASE_URL, for example
//! postgres://payorch@localhost:5433/vault_test. Skipped when it is not set.

use token_vault::crypto::Sealed;
use token_vault::error::VaultError;
use token_vault::pg::PgStore;
use token_vault::store::{CardRecord, CardStore};

/// The tests share one table; the re-wrap test works on every row, so they take turns.
static TABLE: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());

fn record(tenant: &str, token: &str, customer: &str, fp: &str, version: &str) -> CardRecord {
    CardRecord {
        token: token.into(),
        tenant_id: tenant.into(),
        customer_id: customer.into(),
        sealed_card: Sealed {
            nonce: [1; 12],
            ciphertext: vec![9, 9, 9],
        },
        wrapped_key: Sealed {
            nonce: [2; 12],
            ciphertext: vec![8, 8],
        },
        key_version: version.into(),
        brand: "visa".into(),
        bin: "411111".into(),
        last4: "1111".into(),
        exp_month: 12,
        exp_year: 2030,
        fingerprint: fp.into(),
        created_at_unix: 1_800_000_000,
        disabled: false,
    }
}

#[tokio::test]
async fn records_round_trip_and_stay_per_tenant() {
    let Ok(url) = std::env::var("VAULT_TEST_DATABASE_URL") else {
        eprintln!("VAULT_TEST_DATABASE_URL not set; skipped");
        return;
    };
    let _turn = TABLE.lock().await;
    let store = PgStore::connect(&url, 2, None).await.unwrap();
    let run = format!("{}", std::process::id());
    let (t1, t2) = (format!("ten_a_{run}"), format!("ten_b_{run}"));
    store
        .put(record(&t1, "vt_1", "cus_1", "fp_1", "v1"))
        .await
        .unwrap();
    store
        .put(record(&t1, "vt_2", "cus_1", "fp_2", "v2"))
        .await
        .unwrap();

    let got = store.get(&t1, "vt_1").await.unwrap();
    assert_eq!(
        (got.sealed_card.nonce, got.sealed_card.ciphertext.clone()),
        ([1; 12], vec![9, 9, 9])
    );
    assert_eq!(
        (got.wrapped_key.ciphertext.clone(), got.key_version.as_str()),
        (vec![8, 8], "v1")
    );
    assert_eq!(got.created_at_unix, 1_800_000_000);
    assert!(matches!(
        store.get(&t2, "vt_1").await,
        Err(VaultError::NotFound)
    ));

    assert_eq!(
        store
            .find_by_fingerprint(&t1, "cus_1", "fp_1")
            .await
            .unwrap()
            .unwrap()
            .token,
        "vt_1"
    );
    let mut closed = got.clone();
    closed.disabled = true;
    store.put(closed).await.unwrap();
    assert!(store
        .find_by_fingerprint(&t1, "cus_1", "fp_1")
        .await
        .unwrap()
        .is_none());

    // The re-wrap job's queries: records not under v2, and a guarded update.
    let old = store.not_under("v2", None, 100).await.unwrap();
    assert!(old.iter().any(|r| r.tenant_id == t1 && r.token == "vt_1"));
    assert!(!old.iter().any(|r| r.tenant_id == t1 && r.token == "vt_2"));
    let mut moved = store.get(&t1, "vt_1").await.unwrap();
    moved.key_version = "v2".into();
    moved.wrapped_key = Sealed {
        nonce: [3; 12],
        ciphertext: vec![7],
    };
    let before = store.get(&t1, "vt_1").await.unwrap();
    assert!(store.rewrap(&moved, &before).await.unwrap());
    assert!(!store.rewrap(&moved, &before).await.unwrap());
    assert_eq!(
        store.get(&t1, "vt_1").await.unwrap().wrapped_key.ciphertext,
        vec![7]
    );

    store.delete(&t1, "vt_1").await.unwrap();
    store.delete(&t1, "vt_2").await.unwrap();
    assert!(matches!(
        store.delete(&t1, "vt_1").await,
        Err(VaultError::NotFound)
    ));
}

#[test]
fn tls_trusts_only_the_given_bundle() {
    let pem = include_bytes!("test-ca.pem");
    assert!(token_vault::pg::tls_config(pem).is_ok());
    assert!(token_vault::pg::tls_config(b"not a certificate").is_err());
}

#[tokio::test]
async fn rewrap_moves_every_record_to_the_current_version_and_resumes() {
    use token_vault::crypto::{new_data_key, seal, KeyProvider, LocalKeyProvider};
    let Ok(url) = std::env::var("VAULT_TEST_DATABASE_URL") else {
        eprintln!("VAULT_TEST_DATABASE_URL not set; skipped");
        return;
    };
    let _turn = TABLE.lock().await;
    let store = PgStore::connect(&url, 2, None).await.unwrap();
    // A clean table: the job works on every record in it.
    for (t, k) in store
        .not_under("", None, 10_000)
        .await
        .unwrap()
        .iter()
        .map(|r| (r.tenant_id.clone(), r.token.clone()))
    {
        store.delete(&t, &k).await.unwrap();
    }
    let old = LocalKeyProvider::new(vec![("v1".into(), [1; 32])]);
    let tenant = format!("ten_rw_{}", std::process::id());
    let mut keys = Vec::new();
    for i in 0..5 {
        let token = format!("vt_{i}");
        let dk = new_data_key();
        let mut r = record(&tenant, &token, "cus_1", &format!("fp_{i}"), "v1");
        r.sealed_card = seal(&dk, b"4111111111111111|12|2030", token.as_bytes()).unwrap();
        r.wrapped_key = old.wrap("v1", &dk, token.as_bytes()).await.unwrap();
        store.put(r).await.unwrap();
        keys.push((token, dk));
    }
    let both = LocalKeyProvider::new(vec![("v1".into(), [1; 32]), ("v2".into(), [2; 32])]);
    let versions = vec!["v1".to_string(), "v2".to_string()];

    // Stopped after one batch of two, then run again to the end.
    let first = token_vault::rewrap::run(&store, &both, 2, Some(1), &versions)
        .await
        .unwrap();
    assert_eq!(first.rewrapped, 2);
    assert!(first.retired.is_empty());
    let rest = token_vault::rewrap::run(&store, &both, 2, None, &versions)
        .await
        .unwrap();
    assert_eq!((rest.rewrapped, rest.failed), (3, 0));
    assert_eq!(rest.versions, vec![("v2".to_string(), 5)]);
    assert_eq!(rest.retired, vec!["v1".to_string()]);

    // Each data key still opens, now under v2 only.
    let v2_only = LocalKeyProvider::new(vec![("v2".into(), [2; 32])]);
    for (token, dk) in &keys {
        let r = store.get(&tenant, token).await.unwrap();
        assert_eq!(r.key_version, "v2");
        assert_eq!(
            *v2_only
                .unwrap("v2", &r.wrapped_key, token.as_bytes())
                .await
                .unwrap(),
            **dk
        );
        store.delete(&tenant, token).await.unwrap();
    }
}
