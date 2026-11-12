# 6. AWS primary, GCP live for the edge and analytics, Azure mapped

## Status

Accepted

## Context

A payments platform needs one place where money state is written, and benefits from a second cloud
for edge capacity, analytics and a credible exit plan. Writing the ledger in two clouds turns every
payment into a distributed transaction.

## Decision

- **AWS is primary**: EKS, Aurora PostgreSQL, MSK with Debezium, ElastiCache (Valkey), KMS, an
  optional CloudHSM-backed key for the vault, PrivateLink, S3 with Object Lock.
- **GCP runs live**: the Go edge (connector gateway, webhook ingester) behind Cloud Armor, risk
  scoring, and BigQuery for reporting.
- **Azure is mapped**: every service has a named equivalent in PP-02, without running code.
- Temporal Cloud and MongoDB Atlas span both clouds. The ledger is written in one cloud.
- Terraform in `infra/terraform` encodes both, with the same control tags in each.

## Consequences

Cross-cloud traffic is limited to events and reads, never ledger writes. The second cloud is
proven by running, not by a slide. The cost is two IAM models and two network stacks, both
expressed in the same Terraform with the same control matrix.
