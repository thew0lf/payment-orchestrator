"""Entry point for EMR Serverless, Glue or a laptop: payorch-job <job> [options].

    payorch-job training-set --events s3://.../events/ --labels s3://.../labels/ --cutoff 2026-11-01 --out s3://.../training/
    payorch-job ratios --events ... --labels ... --out ...
    payorch-job velocity --events ... --start 2026-01-01 --end 2026-01-31 --out s3://.../velocity/
    payorch-job settlement --settlement s3://.../settlement/*.csv --ledger s3://.../ledger/ --out ...
Outputs are Parquet; settlement writes report/ and adjustments/ under --out.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone

from . import ratios, settlement, training_set, velocity
from .archive import events, session


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="payorch-job")
    ap.add_argument("job", choices=["training-set", "ratios", "velocity", "settlement"])
    ap.add_argument("--events")
    ap.add_argument("--labels")
    ap.add_argument("--settlement")
    ap.add_argument("--ledger")
    ap.add_argument("--cutoff")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--maturity-days", type=int, default=120)
    ap.add_argument("--out", required=True)
    ap.add_argument("--master")
    a = ap.parse_args(argv)
    spark = session(f"payorch-{a.job}", a.master)
    if a.job == "training-set":
        cutoff = datetime.fromisoformat(a.cutoff).replace(tzinfo=timezone.utc)
        training_set.build(events(spark, a.events), spark.read.json(a.labels), cutoff, a.maturity_days).write.mode("overwrite").parquet(a.out)
    elif a.job == "ratios":
        ratios.build(events(spark, a.events), spark.read.json(a.labels)).write.mode("overwrite").partitionBy("month").parquet(a.out)
    elif a.job == "velocity":
        out = velocity.build(events(spark, a.events), a.start, a.end).write.partitionBy("date")
        out.mode("overwrite").option("partitionOverwriteMode", "dynamic").parquet(a.out)
    else:
        report, adjustments = settlement.reconcile(spark.read.csv(a.settlement, header=True, inferSchema=True), spark.read.json(a.ledger))
        report.write.mode("overwrite").parquet(f"{a.out}/report")
        adjustments.write.mode("overwrite").parquet(f"{a.out}/adjustments")
    spark.stop()


if __name__ == "__main__":
    main()
