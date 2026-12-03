# Account security baseline. Everything here is account or region wide and is the evidence base
# for PCI DSS, SOC 2, ISO 27001 and HIPAA reviews: an immutable audit trail, configuration
# recording against the PCI DSS and HIPAA conformance packs, Security Hub standards, threat and
# malware detection, sensitive data discovery, vulnerability scanning, and alert routing.

terraform {
  required_providers {
    aws = { source = "hashicorp/aws", version = ">= 6.0, < 7.0" }
  }
}

variable "name" {
  type = string
}

variable "tags" {
  type    = map(string)
  default = {}
}

variable "ctrl" {
  type = map(map(string))
}

variable "kms_key_arns" {
  type        = map(string)
  description = "From the aws-kms module."
}

variable "log_retention_days" {
  type        = number
  default     = 365
  description = "Searchable retention in CloudWatch Logs. PCI DSS 10.5.1 needs at least 12 months kept, 3 immediately available."
}

variable "archive_retention_years" {
  type        = number
  default     = 7
  description = "Object Lock compliance-mode retention for the log archive. Covers HIPAA's six-year documentation rule."
}

variable "security_alert_emails" {
  type    = list(string)
  default = []
}

data "aws_caller_identity" "this" {}
data "aws_partition" "this" {}
data "aws_region" "this" {}

locals {
  account   = data.aws_caller_identity.this.account_id
  partition = data.aws_partition.this.partition
  region    = data.aws_region.this.region
  logs_key  = var.kms_key_arns["logs"]
}

# --------------------------------------------------------------------------- account guardrails

resource "aws_s3_account_public_access_block" "this" {
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_ebs_encryption_by_default" "this" {
  enabled = true
}

resource "aws_ebs_default_kms_key" "this" {
  key_arn = var.kms_key_arns["data"]
}

resource "aws_iam_account_password_policy" "this" {
  minimum_password_length        = 14
  require_lowercase_characters   = true
  require_uppercase_characters   = true
  require_numbers                = true
  require_symbols                = true
  allow_users_to_change_password = true
  password_reuse_prevention      = 24
  max_password_age               = 90
}

resource "aws_accessanalyzer_analyzer" "this" {
  analyzer_name = "${var.name}-account"
  type          = "ACCOUNT"
  tags          = merge(var.tags, var.ctrl.access_control)
}

# --------------------------------------------------------------------------- immutable log archive

resource "aws_s3_bucket" "archive" {
  #checkov:skip=CKV_AWS_18:This bucket is the access-log destination; object access is captured by CloudTrail S3 data events.
  #checkov:skip=CKV_AWS_144:Copied to the disaster recovery region by AWS Backup (backup = standard); replication of Object Lock buckets is not needed twice.
  bucket              = "${var.name}-log-archive-${local.account}"
  object_lock_enabled = true
  tags                = merge(var.tags, var.ctrl.log_integrity, var.ctrl.log_retention, var.ctrl.encryption_at_rest, { backup = "standard" })
}

resource "aws_s3_bucket_notification" "archive" {
  bucket      = aws_s3_bucket.archive.id
  eventbridge = true
}

resource "aws_s3_bucket_versioning" "archive" {
  bucket = aws_s3_bucket.archive.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_object_lock_configuration" "archive" {
  bucket = aws_s3_bucket.archive.id
  rule {
    default_retention {
      mode  = "COMPLIANCE"
      years = var.archive_retention_years
    }
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "archive" {
  bucket = aws_s3_bucket.archive.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = local.logs_key
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "archive" {
  bucket                  = aws_s3_bucket.archive.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "archive" {
  bucket = aws_s3_bucket.archive.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "archive" {
  bucket = aws_s3_bucket.archive.id
  rule {
    id     = "tier-to-glacier"
    status = "Enabled"
    filter {}
    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
    transition {
      days          = 90
      storage_class = "GLACIER_IR"
    }
    transition {
      days          = 400
      storage_class = "DEEP_ARCHIVE"
    }
  }
}

data "aws_iam_policy_document" "archive" {
  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.archive.arn, "${aws_s3_bucket.archive.arn}/*"]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
  statement {
    sid       = "CloudTrailAclCheck"
    actions   = ["s3:GetBucketAcl"]
    resources = [aws_s3_bucket.archive.arn]
    principals {
      type        = "Service"
      identifiers = ["cloudtrail.amazonaws.com", "config.amazonaws.com", "delivery.logs.amazonaws.com"]
    }
  }
  statement {
    sid       = "ServiceWrites"
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.archive.arn}/*"]
    principals {
      type        = "Service"
      identifiers = ["cloudtrail.amazonaws.com", "config.amazonaws.com", "delivery.logs.amazonaws.com", "logging.s3.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account]
    }
  }
}

resource "aws_s3_bucket_policy" "archive" {
  bucket = aws_s3_bucket.archive.id
  policy = data.aws_iam_policy_document.archive.json
}

# --------------------------------------------------------------------------- CloudTrail

resource "aws_cloudwatch_log_group" "trail" {
  name              = "/${var.name}/cloudtrail"
  retention_in_days = var.log_retention_days
  kms_key_id        = local.logs_key
  tags              = merge(var.tags, var.ctrl.audit_logging, var.ctrl.log_retention, var.ctrl.encryption_at_rest)
}

data "aws_iam_policy_document" "trail_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["cloudtrail.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "trail" {
  name               = "${var.name}-cloudtrail-logs"
  assume_role_policy = data.aws_iam_policy_document.trail_assume.json
  tags               = merge(var.tags, var.ctrl.audit_logging)
}

resource "aws_iam_role_policy" "trail" {
  role = aws_iam_role.trail.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.trail.arn}:*" }]
  })
}

resource "aws_cloudtrail" "this" {
  #checkov:skip=CKV_AWS_252:An SNS message per delivered log file is noise; findings and root-use alarms go to the security topic instead.
  name                          = "${var.name}-trail"
  s3_bucket_name                = aws_s3_bucket.archive.id
  s3_key_prefix                 = "cloudtrail"
  is_multi_region_trail         = true
  include_global_service_events = true
  enable_log_file_validation    = true
  kms_key_id                    = local.logs_key
  cloud_watch_logs_group_arn    = "${aws_cloudwatch_log_group.trail.arn}:*"
  cloud_watch_logs_role_arn     = aws_iam_role.trail.arn

  # Data events for buckets that hold evidence or settlement files, and for KMS-protected data.
  advanced_event_selector {
    name = "Management events"
    field_selector {
      field  = "eventCategory"
      equals = ["Management"]
    }
  }
  advanced_event_selector {
    name = "S3 data events"
    field_selector {
      field  = "eventCategory"
      equals = ["Data"]
    }
    field_selector {
      field  = "resources.type"
      equals = ["AWS::S3::Object"]
    }
  }

  tags       = merge(var.tags, var.ctrl.audit_logging, var.ctrl.log_integrity)
  depends_on = [aws_s3_bucket_policy.archive]
}

# --------------------------------------------------------------------------- AWS Config + conformance packs

data "aws_iam_policy_document" "config_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["config.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "config" {
  name               = "${var.name}-config"
  assume_role_policy = data.aws_iam_policy_document.config_assume.json
  tags               = merge(var.tags, var.ctrl.configuration_monitoring)
}

resource "aws_iam_role_policy_attachment" "config" {
  role       = aws_iam_role.config.name
  policy_arn = "arn:${local.partition}:iam::aws:policy/service-role/AWS_ConfigRole"
}

resource "aws_config_configuration_recorder" "this" {
  name     = "${var.name}-recorder"
  role_arn = aws_iam_role.config.arn
  recording_group {
    all_supported                 = true
    include_global_resource_types = true
  }
}

resource "aws_config_delivery_channel" "this" {
  name           = "${var.name}-delivery"
  s3_bucket_name = aws_s3_bucket.archive.id
  s3_key_prefix  = "config"
  s3_kms_key_arn = local.logs_key
  snapshot_delivery_properties {
    delivery_frequency = "TwentyFour_Hours"
  }
  depends_on = [aws_config_configuration_recorder.this, aws_s3_bucket_policy.archive]
}

resource "aws_config_configuration_recorder_status" "this" {
  name       = aws_config_configuration_recorder.this.name
  is_enabled = true
  depends_on = [aws_config_delivery_channel.this]
}

resource "aws_config_conformance_pack" "pci" {
  name          = "${var.name}-pci-dss-v4"
  template_body = file("${path.module}/conformance-packs/pci-dss-v4.yaml")
  depends_on    = [aws_config_configuration_recorder_status.this]
}

resource "aws_config_conformance_pack" "hipaa" {
  name          = "${var.name}-hipaa-security"
  template_body = file("${path.module}/conformance-packs/hipaa-security.yaml")
  depends_on    = [aws_config_configuration_recorder_status.this]
}

# --------------------------------------------------------------------------- Security Hub

resource "aws_securityhub_account" "this" {
  enable_default_standards  = false
  control_finding_generator = "SECURITY_CONTROL"
  auto_enable_controls      = true
}

locals {
  standards = {
    foundational = "arn:${local.partition}:securityhub:${local.region}::standards/aws-foundational-security-best-practices/v/1.0.0"
    pci_dss      = "arn:${local.partition}:securityhub:${local.region}::standards/pci-dss/v/4.0.1"
    cis          = "arn:${local.partition}:securityhub:${local.region}::standards/cis-aws-foundations-benchmark/v/3.0.0"
    nist_800_53  = "arn:${local.partition}:securityhub:${local.region}::standards/nist-800-53/v/5.0.0"
  }
}

resource "aws_securityhub_standards_subscription" "this" {
  for_each      = local.standards
  standards_arn = each.value
  depends_on    = [aws_securityhub_account.this]
}

# --------------------------------------------------------------------------- GuardDuty, Inspector, Macie

resource "aws_guardduty_detector" "this" {
  #checkov:skip=CKV2_AWS_3:Single-account reference deployment; in an AWS Organization a delegated admin enables GuardDuty org wide.
  enable                       = true
  finding_publishing_frequency = "FIFTEEN_MINUTES"
  tags                         = merge(var.tags, var.ctrl.intrusion_detection, var.ctrl.malware_protection)
}

resource "aws_guardduty_detector_feature" "this" {
  for_each = toset([
    "S3_DATA_EVENTS",
    "EKS_AUDIT_LOGS",
    "EBS_MALWARE_PROTECTION",
    "RDS_LOGIN_EVENTS",
    "RUNTIME_MONITORING",
    "LAMBDA_NETWORK_LOGS",
  ])
  detector_id = aws_guardduty_detector.this.id
  name        = each.value
  status      = "ENABLED"

  dynamic "additional_configuration" {
    for_each = each.value == "RUNTIME_MONITORING" ? ["EKS_ADDON_MANAGEMENT"] : []
    content {
      name   = additional_configuration.value
      status = "ENABLED"
    }
  }
}

resource "aws_inspector2_enabler" "this" {
  account_ids    = [local.account]
  resource_types = ["EC2", "ECR", "LAMBDA"]
}

resource "aws_macie2_account" "this" {
  finding_publishing_frequency = "FIFTEEN_MINUTES"
  status                       = "ENABLED"
}

# --------------------------------------------------------------------------- alert routing

resource "aws_sns_topic" "security" {
  name              = "${var.name}-security-alerts"
  kms_master_key_id = local.logs_key
  tags              = merge(var.tags, var.ctrl.log_review, var.ctrl.incident_response)
}

resource "aws_sns_topic_subscription" "security_email" {
  for_each  = toset(var.security_alert_emails)
  topic_arn = aws_sns_topic.security.arn
  protocol  = "email"
  endpoint  = each.value
}

resource "aws_cloudwatch_event_rule" "high_findings" {
  name        = "${var.name}-high-severity-findings"
  description = "Security Hub findings labeled HIGH or CRITICAL, from any integrated product."
  event_pattern = jsonencode({
    source        = ["aws.securityhub"]
    "detail-type" = ["Security Hub Findings - Imported"]
    detail = { findings = {
      Severity = { Label = ["HIGH", "CRITICAL"] }
      Workflow = { Status = ["NEW"] }
    } }
  })
  tags = merge(var.tags, var.ctrl.log_review, var.ctrl.incident_response)
}

resource "aws_cloudwatch_event_target" "high_findings" {
  rule = aws_cloudwatch_event_rule.high_findings.name
  arn  = aws_sns_topic.security.arn
}

# PCI DSS 10.7.2 (service providers): a stopped or weakened security control is itself an
# incident. Any API call that turns off logging, detection or recording alerts the security topic.
resource "aws_cloudwatch_event_rule" "control_failure" {
  name        = "${var.name}-security-control-failure"
  description = "CloudTrail, Config, GuardDuty, Security Hub, flow logs or firewall logging stopped, deleted or changed."
  event_pattern = jsonencode({
    "detail-type" = ["AWS API Call via CloudTrail"]
    detail = {
      eventSource = ["cloudtrail.amazonaws.com", "config.amazonaws.com", "guardduty.amazonaws.com", "securityhub.amazonaws.com", "ec2.amazonaws.com", "network-firewall.amazonaws.com"]
      eventName = [
        "StopLogging", "DeleteTrail", "UpdateTrail", "PutEventSelectors",
        "StopConfigurationRecorder", "DeleteConfigurationRecorder", "DeleteDeliveryChannel",
        "DeleteDetector", "UpdateDetector", "DisassociateFromMasterAccount",
        "DisableSecurityHub", "BatchDisableStandards",
        "DeleteFlowLogs",
        "UpdateLoggingConfiguration",
      ]
    }
  })
  tags = merge(var.tags, var.ctrl.security_control_failure, var.ctrl.incident_response)
}

resource "aws_cloudwatch_event_target" "control_failure" {
  rule = aws_cloudwatch_event_rule.control_failure.name
  arn  = aws_sns_topic.security.arn
}

# EventBridge rules and CloudWatch alarms in this account publish here.
data "aws_iam_policy_document" "security_topic" {
  statement {
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.security.arn]
    principals {
      type        = "Service"
      identifiers = ["events.amazonaws.com", "cloudwatch.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account]
    }
  }
}

resource "aws_sns_topic_policy" "security" {
  arn    = aws_sns_topic.security.arn
  policy = data.aws_iam_policy_document.security_topic.json
}

# Root account use is always an incident.
resource "aws_cloudwatch_log_metric_filter" "root_use" {
  name           = "${var.name}-root-account-use"
  log_group_name = aws_cloudwatch_log_group.trail.name
  pattern        = "{ $.userIdentity.type = \"Root\" && $.userIdentity.invokedBy NOT EXISTS && $.eventType != \"AwsServiceEvent\" }"
  metric_transformation {
    name      = "RootAccountUse"
    namespace = "${var.name}/Security"
    value     = "1"
  }
}

resource "aws_cloudwatch_metric_alarm" "root_use" {
  alarm_name          = "${var.name}-root-account-use"
  namespace           = "${var.name}/Security"
  metric_name         = "RootAccountUse"
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.security.arn]
  tags                = merge(var.tags, var.ctrl.log_review, var.ctrl.incident_response)
}

output "archive_bucket" {
  value = aws_s3_bucket.archive.id
}

output "security_topic_arn" {
  value = aws_sns_topic.security.arn
}

output "security_hub_standards" {
  value = keys(local.standards)
}
