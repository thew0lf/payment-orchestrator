"""Point-in-time training set for the risk model.

Each row is one payment with its features as the online service computed them at decision time:
velocity windows count only events at or before the payment (the payment itself included, as the
online service records before it counts), and nothing after the training cutoff is read at all.
A payment is labeled only once it has matured: created at least `maturity_days` before the cutoff,
so chargebacks had time to arrive. Its label is 1 when a fraud label was reported by the cutoff.

Columns match `risk_scoring.features.FEATURES`, in order, plus payment_id, tenant_id, created_at and
label. Changing the layout means a new model version, as it does online.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from pyspark.sql import DataFrame, Window
from pyspark.sql import functions as F

from .archive import field

FEATURES = [
    "log_amount_usd", "is_initial", "is_trial", "is_rebill", "country_mismatch", "prepaid",
    "velocity_card_1h", "velocity_email_24h", "distinct_cards_email_24h", "hour_of_day",
    "avs_match", "avs_no_match", "avs_partial", "cvv_no_match", "three_ds_authenticated", "three_ds_failed", "network_token", "wallet",
]
AVS_MATCH = ["Y", "X", "D", "M"]
AVS_NO_MATCH = ["N"]
AVS_PARTIAL = ["A", "Z", "W"]
# Equal to the online service's table; tests/test_jobs.py checks both.
USD_RATES = {"USD": 1.0, "EUR": 1.08, "GBP": 1.27, "CAD": 0.73, "BRL": 0.18, "JPY": 0.0067}
MINOR_DIGITS = {"JPY": 0}
FRAUD_LABELS = ["LABEL_CHARGEBACK_FRAUD", "LABEL_FRAUD_REPORT"]
HOUR, DAY = 3_600_000, 86_400_000


def build(events: DataFrame, labels: DataFrame, cutoff: datetime, maturity_days: int = 120) -> DataFrame:
    """`labels` has payment_id, label (risk.v1 Label name) and occurred_at."""
    seen = events.where(F.col("occurred_at") <= F.lit(cutoff))
    p = seen.where(F.col("event_type") == "payment.created").select(
        "tenant_id", "occurred_at", "ts_ms",
        field("$.payment_id").alias("payment_id"),
        field("$.amount.amount_minor", "long").alias("amount_minor"),
        F.coalesce(field("$.amount.currency"), F.lit("USD")).alias("currency"),
        field("$.fraud_signals.fingerprint").alias("fingerprint"),
        field("$.fraud_signals.email_hash").alias("email_hash"),
        field("$.fraud_signals.issuer_country").alias("issuer_country"),
        field("$.fraud_signals.billing_country").alias("billing_country"),
        F.coalesce(field("$.fraud_signals.funding"), F.lit("unknown")).alias("funding"),
        F.coalesce(field("$.fraud_signals.attempt_kind"), F.lit("initial")).alias("attempt_kind"),
        F.upper(F.coalesce(field("$.fraud_signals.avs_result"), F.lit(""))).alias("avs_result"),
        F.upper(F.coalesce(field("$.fraud_signals.cvv_result"), F.lit(""))).alias("cvv_result"),
        F.coalesce(field("$.fraud_signals.three_ds"), F.lit("")).alias("three_ds"),
        F.coalesce(field("$.fraud_signals.network_token", "boolean"), F.lit(False)).alias("network_token"),
        F.coalesce(field("$.fraud_signals.wallet"), F.lit("")).alias("wallet"),
    )
    rate = F.create_map(*[x for k, v in USD_RATES.items() for x in (F.lit(k), F.lit(v))])
    digits = F.coalesce(F.create_map(*[x for k, v in MINOR_DIGITS.items() for x in (F.lit(k), F.lit(v))])[F.col("currency")], F.lit(2))
    usd = F.col("amount_minor") / F.pow(F.lit(10), digits) * F.coalesce(rate[F.col("currency")], F.lit(1.0))

    def window(key: str, span: int) -> Window:
        return Window.partitionBy("tenant_id", key).orderBy("ts_ms").rangeBetween(-span, 0)

    card_1h = F.when(F.col("fingerprint").isNotNull(), F.count("*").over(window("fingerprint", HOUR))).otherwise(0)
    email_24h = F.when(F.col("email_hash").isNotNull(), F.count("*").over(window("email_hash", DAY))).otherwise(0)
    distinct_24h = F.when(F.col("email_hash").isNotNull(), F.size(F.collect_set("fingerprint").over(window("email_hash", DAY)))).otherwise(0)

    feats = p.select(
        "payment_id", "tenant_id", F.col("occurred_at").alias("created_at"),
        F.log1p(usd).alias("log_amount_usd"),
        (F.col("attempt_kind") == "initial").cast("double").alias("is_initial"),
        (F.col("attempt_kind") == "trial").cast("double").alias("is_trial"),
        (F.col("attempt_kind") == "rebill").cast("double").alias("is_rebill"),
        (F.col("issuer_country").isNotNull() & F.col("billing_country").isNotNull() & (F.upper("issuer_country") != F.upper("billing_country"))).cast("double").alias("country_mismatch"),
        (F.col("funding") == "prepaid").cast("double").alias("prepaid"),
        card_1h.cast("double").alias("velocity_card_1h"),
        email_24h.cast("double").alias("velocity_email_24h"),
        distinct_24h.cast("double").alias("distinct_cards_email_24h"),
        F.hour("occurred_at").cast("double").alias("hour_of_day"),
        F.col("avs_result").isin(AVS_MATCH).cast("double").alias("avs_match"),
        F.col("avs_result").isin(AVS_NO_MATCH).cast("double").alias("avs_no_match"),
        F.col("avs_result").isin(AVS_PARTIAL).cast("double").alias("avs_partial"),
        (F.col("cvv_result") == "N").cast("double").alias("cvv_no_match"),
        (F.col("three_ds") == "authenticated").cast("double").alias("three_ds_authenticated"),
        F.col("three_ds").isin("failed", "rejected").cast("double").alias("three_ds_failed"),
        F.col("network_token").cast("double").alias("network_token"),
        (F.col("wallet") != "").cast("double").alias("wallet"),
    )
    known = labels.where((F.col("occurred_at") <= F.lit(cutoff)) & F.col("label").isin(FRAUD_LABELS)).select("payment_id").distinct().withColumn("fraud", F.lit(1))
    matured = feats.where(F.col("created_at") <= F.lit(cutoff - timedelta(days=maturity_days)))
    return matured.join(known, "payment_id", "left").select(
        "payment_id", "tenant_id", "created_at", *FEATURES, F.coalesce("fraud", F.lit(0)).alias("label"),
    )
