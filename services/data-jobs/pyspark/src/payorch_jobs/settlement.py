"""Settlement reconciliation: processor settlement files against the ledger.

Settlement rows: processor_id, processor_transaction_id, type (sale or refund), gross_minor,
fee_minor, currency, settled_on. Ledger rows: the captured and refunded entries, with payment_id,
merchant_account_id, processor_id, processor_transaction_id, type, amount_minor, currency.

Every row comes out with one status: matched, amount_mismatch, missing_in_ledger or
missing_in_settlement. Adjustments are proposals for two-person approval, never posted here:
processing fees move from processor receivable to fee expense, and an amount difference goes to
settlement suspense for investigation.
"""
from __future__ import annotations

from pyspark.sql import DataFrame
from pyspark.sql import functions as F

KEY = ["processor_id", "processor_transaction_id", "type"]


def reconcile(settlement: DataFrame, ledger: DataFrame) -> tuple[DataFrame, DataFrame]:
    s = settlement.select(*KEY, "gross_minor", "fee_minor", F.col("currency").alias("s_currency"), "settled_on")
    l = ledger.select(*KEY, "payment_id", "merchant_account_id", "amount_minor", F.col("currency").alias("l_currency"))
    j = s.join(l, KEY, "full")
    status = (
        F.when(F.col("amount_minor").isNull(), "missing_in_ledger")
        .when(F.col("gross_minor").isNull(), "missing_in_settlement")
        .when((F.col("gross_minor") != F.col("amount_minor")) | (F.col("s_currency") != F.col("l_currency")), "amount_mismatch")
        .otherwise("matched")
    )
    report = j.withColumn("status", status).withColumn("difference_minor", F.coalesce("gross_minor", F.lit(0)) - F.coalesce("amount_minor", F.lit(0)))
    ma = F.coalesce("merchant_account_id", F.lit("unknown"))
    fees = report.where((F.col("status") != "missing_in_settlement") & (F.coalesce("fee_minor", F.lit(0)) > 0)).select(
        *KEY, "payment_id", F.lit("processing_fee").alias("reason"),
        F.concat(F.lit("processing_fees:"), ma).alias("debit_account"),
        F.concat(F.lit("processor_receivable:"), ma).alias("credit_account"),
        F.col("fee_minor").alias("amount_minor"), F.col("s_currency").alias("currency"),
    )
    diffs = report.where(F.col("status") == "amount_mismatch").select(
        *KEY, "payment_id", F.lit("amount_difference").alias("reason"),
        F.when(F.col("difference_minor") > 0, F.concat(F.lit("processor_receivable:"), ma)).otherwise(F.lit("settlement_suspense")).alias("debit_account"),
        F.when(F.col("difference_minor") > 0, F.lit("settlement_suspense")).otherwise(F.concat(F.lit("processor_receivable:"), ma)).alias("credit_account"),
        F.abs("difference_minor").alias("amount_minor"), F.col("s_currency").alias("currency"),
    )
    return report, fees.unionByName(diffs).withColumn("state", F.lit("proposed"))
