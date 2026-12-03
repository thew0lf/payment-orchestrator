# Service logs and audit records from every pod (Fluent Bit, deploy/logging) and the Security Lake
# that normalizes AWS security sources to OCSF for the SIEM. Audit records get their own log group
# so access and retention can differ from ordinary service logs.

terraform {
  required_providers {
    aws = { source = "hashicorp/aws", version = ">= 6.0, < 7.0" }
  }
}

variable "name" {
  type = string
}

variable "cluster_name" {
  type = string
}

variable "kms_key_arns" {
  type = map(string)
}

variable "ctrl" {
  type = map(map(string))
}

variable "tags" {
  type    = map(string)
  default = {}
}

variable "log_retention_days" {
  type        = number
  default     = 365
  description = "PCI DSS 10.5.1: at least 12 months; the archive keeps longer."
}

variable "security_lake_kms_keys" {
  type        = map(string)
  description = "Region to KMS key ARN for the Security Lake buckets; one entry per collected region."
}

variable "security_lake_retention_days" {
  type    = number
  default = 2555
}

data "aws_caller_identity" "this" {}
data "aws_partition" "this" {}

locals {
  account   = data.aws_caller_identity.this.account_id
  partition = data.aws_partition.this.partition
}

# --------------------------------------------------------------------------- pod logs

resource "aws_cloudwatch_log_group" "services" {
  name              = "/payorch/${var.name}/services"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arns["logs"]
  tags              = merge(var.tags, var.ctrl.audit_logging, var.ctrl.log_retention)
}

variable "alarm_topic_arn" {
  type        = string
  description = "SNS topic for alarms raised from service logs (aws-baseline output security_topic_arn)."
}

# The risk service logs a risk.drift event when the champion's recent scores move away from the
# distribution it was trained on (population stability index at or above RISK_DRIFT_PSI).
resource "aws_cloudwatch_log_metric_filter" "model_drift" {
  name           = "${var.name}-risk-model-drift"
  log_group_name = aws_cloudwatch_log_group.services.name
  pattern        = "{ $.event = \"risk.drift\" }"
  metric_transformation {
    name      = "RiskModelDrift"
    namespace = "${var.name}/Risk"
    value     = "1"
  }
}

resource "aws_cloudwatch_metric_alarm" "model_drift" {
  alarm_name          = "${var.name}-risk-model-drift"
  alarm_description   = "The risk champion model's recent scores moved away from its training distribution (risk.drift events)."
  namespace           = "${var.name}/Risk"
  metric_name         = "RiskModelDrift"
  statistic           = "Sum"
  period              = 900
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alarm_topic_arn]
  tags                = merge(var.tags, var.ctrl.log_review)
}

resource "aws_cloudwatch_log_group" "audit" {
  name              = "/payorch/${var.name}/audit"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arns["logs"]
  tags              = merge(var.tags, var.ctrl.audit_logging, var.ctrl.log_retention, var.ctrl.log_integrity)
}

data "aws_iam_policy_document" "pod_assume" {
  statement {
    actions = ["sts:AssumeRole", "sts:TagSession"]
    principals {
      type        = "Service"
      identifiers = ["pods.eks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "fluent_bit" {
  name               = "${var.name}-fluent-bit"
  assume_role_policy = data.aws_iam_policy_document.pod_assume.json
  tags               = merge(var.tags, var.ctrl.access_control)
}

data "aws_iam_policy_document" "fluent_bit" {
  # Write only: the shipper can add events but cannot read, change retention or delete.
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"]
    resources = ["${aws_cloudwatch_log_group.services.arn}:*", "${aws_cloudwatch_log_group.audit.arn}:*"]
  }
}

resource "aws_iam_role_policy" "fluent_bit" {
  name   = "ship-logs"
  role   = aws_iam_role.fluent_bit.id
  policy = data.aws_iam_policy_document.fluent_bit.json
}

resource "aws_eks_pod_identity_association" "fluent_bit" {
  cluster_name    = var.cluster_name
  namespace       = "logging"
  service_account = "fluent-bit"
  role_arn        = aws_iam_role.fluent_bit.arn
  tags            = merge(var.tags, var.ctrl.access_control)
}

# --------------------------------------------------------------------------- Security Lake

data "aws_iam_policy_document" "lake_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "lake_meta_store" {
  name               = "${var.name}-securitylake-metastore"
  assume_role_policy = data.aws_iam_policy_document.lake_assume.json
  tags               = merge(var.tags, var.ctrl.access_control)
}

resource "aws_iam_role_policy_attachment" "lake_meta_store" {
  role       = aws_iam_role.lake_meta_store.name
  policy_arn = "arn:${local.partition}:iam::aws:policy/service-role/AmazonSecurityLakeMetastoreManager"
}

resource "aws_securitylake_data_lake" "this" {
  meta_store_manager_role_arn = aws_iam_role.lake_meta_store.arn
  tags                        = merge(var.tags, var.ctrl.audit_logging, var.ctrl.log_retention, var.ctrl.encryption_at_rest)

  dynamic "configuration" {
    for_each = var.security_lake_kms_keys
    content {
      region = configuration.key
      encryption_configuration {
        kms_key_id = configuration.value
      }
      lifecycle_configuration {
        transition {
          days          = 90
          storage_class = "STANDARD_IA"
        }
        expiration {
          days = var.security_lake_retention_days
        }
      }
    }
  }

  depends_on = [aws_iam_role_policy_attachment.lake_meta_store]
}

resource "aws_securitylake_aws_log_source" "this" {
  for_each = toset(["CLOUD_TRAIL_MGMT", "S3_DATA", "VPC_FLOW", "SH_FINDINGS", "EKS_AUDIT", "WAF", "ROUTE53"])
  source {
    accounts       = [local.account]
    regions        = keys(var.security_lake_kms_keys)
    source_name    = each.value
    source_version = "2.0"
  }
  depends_on = [aws_securitylake_data_lake.this]
}

output "services_log_group" {
  value = aws_cloudwatch_log_group.services.name
}

output "audit_log_group" {
  value = aws_cloudwatch_log_group.audit.name
}
