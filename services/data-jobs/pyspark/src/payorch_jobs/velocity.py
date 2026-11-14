"""Velocity feature backfill: every velocity fact the risk service computes online, for every
payment in the archive, as of the moment the payment was created.

The windows and keys match `risk_scoring.features.build_facts`: per tenant, keyed by card
fingerprint, email hash, IP hash, device and BIN; counts include the payment itself, as the
online service records before it counts; "distinct cards" counts distinct card fingerprints.
A payment without the key's value gets 0, as online. Output is one row per payment, partitioned
by the UTC date it was created, so a new feature or a corrected window can be backfilled for
any range of days and joined to training sets or investigations by payment_id.
"""
from __future__ import annotations

from pyspark.sql import Column, DataFrame, Window
from pyspark.sql import functions as F

from .archive import field

MINUTE, HOUR, DAY = 60_000, 3_600_000, 86_400_000

# (column, key, window in ms, count or distinct), in the online service's order.
FEATURES = [
    ("velocity_card_1m", "fingerprint", MINUTE, "count"),
    ("velocity_card_1h", "fingerprint", HOUR, "count"),
    ("velocity_email_24h", "email_hash", DAY, "count"),
    ("distinct_cards_email_24h", "email_hash", DAY, "distinct"),
    ("velocity_ip_1h", "ip_hash", HOUR, "count"),
    ("distinct_cards_ip_1h", "ip_hash", HOUR, "distinct"),
    ("distinct_cards_device_24h", "device", DAY, "distinct"),
    ("velocity_bin_1m", "bin", MINUTE, "count"),
    ("distinct_cards_bin_1h", "bin", HOUR, "distinct"),
]


def _feature(key: str, span: int, kind: str) -> Column:
    w = Window.partitionBy("tenant_id", key).orderBy("ts_ms").rangeBetween(-span, 0)
    value = F.count("*").over(w) if kind == "count" else F.size(F.collect_set("fingerprint").over(w))
    return F.when(F.col(key).isNotNull() & (F.col(key) != ""), value).otherwise(F.lit(0)).cast("int")


def build(events: DataFrame, start: str | None = None, end: str | None = None) -> DataFrame:
    """Rows for payments created on dates in [start, end] (inclusive, YYYY-MM-DD; open when None).
    Events up to a day before `start` are read so the 24-hour windows are complete."""
    p = events.where(F.col("event_type") == "payment.created").select(
        "tenant_id", "occurred_at", "ts_ms",
        field("$.payment_id").alias("payment_id"),
        field("$.fraud_signals.fingerprint").alias("fingerprint"),
        field("$.fraud_signals.email_hash").alias("email_hash"),
        field("$.fraud_signals.ip_hash").alias("ip_hash"),
        field("$.fraud_signals.device").alias("device"),
        field("$.fraud_signals.bin").alias("bin"),
    )
    if start:
        p = p.where(F.col("occurred_at") >= F.to_timestamp(F.lit(start)) - F.expr("INTERVAL 1 DAY"))
    if end:
        p = p.where(F.col("occurred_at") < F.to_timestamp(F.lit(end)) + F.expr("INTERVAL 1 DAY"))
    out = p.select(
        "payment_id", "tenant_id", F.col("occurred_at").alias("created_at"),
        *[_feature(k, s, kind).alias(name) for name, k, s, kind in FEATURES],
    ).withColumn("date", F.to_date("created_at"))
    if start:
        out = out.where(F.col("date") >= F.to_date(F.lit(start)))
    return out
