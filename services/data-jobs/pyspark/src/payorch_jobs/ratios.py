"""Monthly dispute and fraud ratios per merchant account, from the event archive.

Sales are authorizations in the month; disputes are disputes opened in the month; fraud is the
authorized amount of payments with a fraud label, counted in the month the payment was authorized.
Card network programs measure on their own definitions and calendars; these ratios are the
platform's view for early warning and routing.
"""
from __future__ import annotations

from pyspark.sql import DataFrame
from pyspark.sql import functions as F

from .archive import field
from .training_set import FRAUD_LABELS


def build(events: DataFrame, labels: DataFrame) -> DataFrame:
    month = F.date_format("occurred_at", "yyyy-MM").alias("month")
    sales = events.where(F.col("event_type") == "payment.authorized").select(
        "tenant_id", month, field("$.merchant_account_id").alias("merchant_account_id"),
        field("$.payment_id").alias("payment_id"), field("$.amount.amount_minor", "long").alias("amount_minor"),
    )
    disputes = events.where(F.col("event_type") == "dispute.opened").select(
        "tenant_id", month, field("$.merchant_account_id").alias("merchant_account_id"),
    ).groupBy("tenant_id", "month", "merchant_account_id").agg(F.count("*").alias("disputes"))
    fraud_ids = labels.where(F.col("label").isin(FRAUD_LABELS)).select("payment_id").distinct().withColumn("fraud", F.lit(True))
    per_month = sales.join(fraud_ids, "payment_id", "left").groupBy("tenant_id", "month", "merchant_account_id").agg(
        F.count("*").alias("sales"),
        F.sum("amount_minor").alias("sales_minor"),
        F.sum(F.when(F.col("fraud"), F.col("amount_minor")).otherwise(0)).alias("fraud_minor"),
    )
    return per_month.join(disputes, ["tenant_id", "month", "merchant_account_id"], "full").select(
        "tenant_id", "month", "merchant_account_id",
        F.coalesce("sales", F.lit(0)).alias("sales"),
        F.coalesce("disputes", F.lit(0)).alias("disputes"),
        F.coalesce("sales_minor", F.lit(0)).alias("sales_minor"),
        F.coalesce("fraud_minor", F.lit(0)).alias("fraud_minor"),
        F.when(F.col("sales") > 0, F.coalesce("disputes", F.lit(0)) / F.col("sales")).alias("dispute_ratio"),
        F.when(F.col("sales_minor") > 0, F.col("fraud_minor") / F.col("sales_minor")).alias("fraud_amount_ratio"),
    )
