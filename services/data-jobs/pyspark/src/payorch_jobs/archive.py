"""Reading the event archive.

The archive holds event envelopes as JSON lines, partitioned by day (`dt=YYYY-MM-DD/`), one envelope
per line: {"eventId", "eventType", "tenant": {"tenantId"}, "aggregateId", "occurredAt", "body"}.
Times are UTC; every job runs its session in UTC so hour-of-day features match the online service.
"""
from __future__ import annotations

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F



def session(app: str, master: str | None = None) -> SparkSession:
    b = SparkSession.builder.appName(app).config("spark.sql.session.timeZone", "UTC").config("spark.sql.shuffle.partitions", "8")
    if master:
        b = b.master(master)
    return b.getOrCreate()


def events(spark: SparkSession, path: str) -> DataFrame:
    """Envelopes with the body kept as raw JSON, so each job parses only the fields it needs."""
    raw = spark.read.text(path)
    j = lambda p: F.get_json_object("value", p)  # noqa: E731
    return raw.select(
        j("$.eventId").alias("event_id"),
        j("$.eventType").alias("event_type"),
        j("$.tenant.tenantId").alias("tenant_id"),
        F.to_timestamp(j("$.occurredAt")).alias("occurred_at"),
        j("$.body").alias("body_json"),
    ).withColumn("ts_ms", (F.col("occurred_at").cast("double") * 1000).cast("long"))


def field(path: str, cast: str = "string"):
    """A field of the JSON body, for example field("$.amount.amount_minor", "long")."""
    return F.get_json_object("body_json", path).cast(cast)
