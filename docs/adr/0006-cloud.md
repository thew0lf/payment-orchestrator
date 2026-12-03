# 6. AWS primary, GCP live for the edge and analytics, Azure mapped

## Status

Accepted

## Context

A payments platform needs one place where money state is written. A second cloud adds edge
capacity, analytics and a credible exit plan. Writing the ledger in two clouds turns every payment
into a distributed transaction.

## Decision

- **AWS is primary**: EKS, Aurora PostgreSQL, MSK, ElastiCache (Valkey), KMS, an optional CloudHSM
  cluster for the token vault, and S3 with Object Lock.
- **GCP runs live**: the Go edge (connector gateway, router, webhook ingester) and risk scoring on
  private GKE Autopilot behind Cloud Armor, and BigQuery for reporting. The connector gateway is a
  CDE component; in GCP it runs the processor simulator. The token vault runs only in AWS.
- **Azure is mapped**: every service has a named equivalent in PP-02, without running code.
- Temporal Cloud spans both clouds. The ledger is written in one cloud.
- Terraform in `infra/terraform` encodes both clouds, with the same control tags in each.

## Consequences

Cross-cloud traffic is limited to events and reads, never ledger writes. The second cloud is proven
by running workloads, not by a slide. The cost is two IAM models and two network stacks, both
expressed in the same Terraform with the same control matrix.
