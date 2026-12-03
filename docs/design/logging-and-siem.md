# Logging, SIEM and evidence for PCI DSS, SOC 2, ISO 27001 and HIPAA

Status: collection, integrity, retention, alerting, log shipping with redaction, audit records from
every service, Security Lake, the OpenSearch SIEM and the detections are built.
Related: `infra/terraform/controls/matrix.yaml`, PP-06, ADR 10, PP-04 Section 05

One logging pipeline serves all four frameworks. Every control below is defined once in the
control matrix and tagged on the resources that implement it, so evidence is a query over those tags.

```
 sources                     collect                 store and correlate             act
+------------------+      +---------------+      +---------------------------+   +----------------+
| CloudTrail       |      |               |      | S3 archive, Object Lock   |   | Security topic |
| Config, GuardDuty| ---> | CloudWatch    | ---> | (immutable, multi-year)   |   | on-call, cases |
| Security Hub     |      | Logs          |      |                           |   |                |
| VPC flow, WAF,   |      |               |      | Security Lake (OCSF)      |-->| Detections as  |
| egress firewall  |      | Fluent Bit    |      |  + SIEM search and        |   | code, tested   |
| EKS audit, RDS   |      | on every node |      |    correlation            |   |                |
| GCP audit logs   |      |               |      |                           |   | Evidence       |
| Service logs and |      |               |      |                           |   | queries        |
| audit records    |      |               |      |                           |   |                |
+------------------+      +---------------+      +---------------------------+   +----------------+
```

## What is logged

| Source | Built | Notes |
|---|---|---|
| CloudTrail, all regions, management and data events | Yes | Log file validation on; delivered to the locked archive |
| AWS Config with PCI DSS and HIPAA conformance packs | Yes | Continuous configuration history |
| GuardDuty, Inspector, Macie, Security Hub | Yes | Findings aggregated in Security Hub |
| VPC flow logs, WAF logs, egress firewall alert and flow logs | Yes | |
| EKS control plane audit logs, Aurora pgaudit, MSK broker logs | Yes | |
| GCP audit logs (admin, data access) with a 365-day bucket | Yes | |
| Service logs (JSON) from every pod | Yes | Fluent Bit DaemonSet (`deploy/logging`) to a KMS-encrypted CloudWatch log group (`aws-logging`) |
| One audit record per API request, console action and vault operation | Yes | `core.audit`, `console.audit` and `vault.audit` JSON lines routed to their own log group; who, what, when, where, outcome, never card data |

PCI DSS 10.2.1.1 to 10.2.1.7 require specific events. Each comes from these sources:

| Event | Source |
|---|---|
| Access to cardholder data | Vault audit records |
| Administrative actions | CloudTrail, EKS audit, operator console audit records |
| Access to audit logs | CloudTrail data events on the archive |
| Invalid access attempts | Authentication failures |
| Identification and authentication changes | IAM in CloudTrail; operator roles and API keys are deployment configuration changed by reviewed commits |
| Audit log initialization and stopping | The control-failure rule below |
| System object changes | Config, CloudTrail |

## Protecting the logs

| Requirement | How | Built |
|---|---|---|
| Integrity (PCI DSS 10.3.2, 10.3.3; ISO A.8.15) | CloudTrail digest files; S3 Object Lock in compliance mode; separate KMS key for logs | Yes |
| Retention (PCI DSS 10.5.1: 12 months, 3 immediately available; HIPAA: six years for documentation) | CloudWatch 365 days; archive locked for multi-year retention; Glacier Instant Retrieval at 90 days, Deep Archive at 400 | Yes |
| No sensitive data | Logging standard (PP-04): no card data, credentials or bodies; vault tokens appear only in vault audit records; the connector logs ids only | Yes |
| Redaction at the edge | Fluent Bit Lua filter (`deploy/logging/redact.lua`) replaces Luhn-valid card numbers and card or bank fields before shipping; tested in CI | Yes |
| Time synchronization (PCI DSS 10.6) | Amazon Time Sync on every node; UTC timestamps | Yes |

## Watching the controls themselves

PCI DSS 10.7.2 requires service providers to detect failures of critical security controls and
10.7.3 to respond promptly. An EventBridge rule (`security-control-failure` in `aws-baseline`)
alerts the security topic when any of these are stopped, deleted or weakened: CloudTrail, AWS
Config, GuardDuty, Security Hub, VPC flow logs and the firewall's logging. This rule is built. The
runbook restores the control, records the gap and its cause, and assesses what went unrecorded.

## Review: automated, then human

| Layer | How | Built |
|---|---|---|
| Automated review (PCI DSS 10.4.1.1; SOC 2 CC7.2, CC7.3; ISO A.8.16) | Security Hub with AWS foundational and PCI DSS standards; high and critical findings routed to on-call | Yes |
| Detections as code | Sigma rules in `infra/detections` over OCSF and audit records, each with replay cases that must fire and must stay quiet, run in CI | Yes |
| Platform detections | Card testing, enumeration, refund abuse, payout to a new destination, dispute ratio and account takeover detectors emit `rule.fired`; live fires open alert cases | Yes |
| Daily human review | On-call reviews open findings and alerts each day and records the review at `/v1/security/reviews`, which lists days without a review; incidents keep findings, actions and evidence at `/v1/security/incidents`; both are append-only | Yes |

## The SIEM layer

Amazon Security Lake normalizes the AWS sources to OCSF in both regions. An OpenSearch domain
(`aws-logging/siem.tf`) sits in the data subnets:

- reachable over HTTPS from the app subnets only;
- encrypted with the logs key, TLS 1.2 or later;
- fine-grained access mapped to IAM roles;
- its own audit and application logs in KMS-encrypted log groups;
- three nodes across three zones, with three dedicated masters.

Security Analytics runs the Sigma rules in `infra/detections`. `load.py` installs them, updating a
rule found by title and creating it otherwise, and creates the `payorch_audit` log type for the
platform's audit records.

## Evidence for each framework

| Framework | What the auditor asks | Where the answer comes from |
|---|---|---|
| PCI DSS v4.0.1 (service provider) | Requirement 10 end to end, 10.7.2 control failures, 11.5 intrusion detection | Resources tagged `ctrl:audit_logging`, `ctrl:log_integrity`, `ctrl:log_retention`, `ctrl:log_review`, `ctrl:security_control_failure`, `ctrl:intrusion_detection`; alert history |
| SOC 2 Type II | CC7.2 monitoring, CC7.3 evaluation of events, CC7.4 incident response, over the whole period | Same tags; alert and review records across the audit window |
| ISO 27001:2022 | A.8.15 logging, A.8.16 monitoring activities, A.8.17 clock synchronization, A.5.25 to A.5.28 incidents and evidence | Same tags; incident records and evidence handling |
| HIPAA Security Rule | 164.312(b) audit controls, 164.308(a)(1)(ii)(D) information system activity review | Same tags; review records; six-year retention of documentation |

PP-06, generated from the matrix, has the full requirement-by-requirement mapping.
