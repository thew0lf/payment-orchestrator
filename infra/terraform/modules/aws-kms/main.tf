# One customer-managed key per data class, so a key policy can say exactly who may use which data
# and a compromise of one consumer does not expose another class.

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
  type        = map(map(string))
  description = "Control tag maps from the controls module."
}

data "aws_caller_identity" "this" {}
data "aws_partition" "this" {}
data "aws_region" "this" {}

locals {
  classes = {
    ledger = "Payments ledger, state and outbox (Aurora, MSK)"
    pci    = "PCI zone: vault records and connector secrets"
    logs   = "Audit and security logs (CloudTrail, CloudWatch Logs, archive)"
    phi    = "Fields tagged PHI for HIPAA tenants"
    data   = "General platform data (ElastiCache, S3, EBS, EKS secrets, backups)"
  }
  account = data.aws_caller_identity.this.account_id
}

data "aws_iam_policy_document" "key" {
  #checkov:skip=CKV_AWS_111:AWS default key policy; "*" in a key policy means this key only.
  #checkov:skip=CKV_AWS_356:AWS default key policy; "*" in a key policy means this key only.
  #checkov:skip=CKV_AWS_109:Account-root administration statement required so the key never becomes unmanageable.
  for_each = local.classes

  statement {
    sid       = "AccountAdministration"
    actions   = ["kms:*"]
    resources = ["*"]
    principals {
      type        = "AWS"
      identifiers = ["arn:${data.aws_partition.this.partition}:iam::${local.account}:root"]
    }
  }

  dynamic "statement" {
    for_each = each.key == "logs" ? [1] : []
    content {
      sid       = "AllowLogServices"
      actions   = ["kms:Encrypt*", "kms:Decrypt*", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:Describe*"]
      resources = ["*"]
      principals {
        type        = "Service"
        identifiers = ["cloudtrail.amazonaws.com", "logs.${data.aws_region.this.region}.amazonaws.com", "delivery.logs.amazonaws.com", "config.amazonaws.com"]
      }
      condition {
        test     = "StringEquals"
        variable = "aws:SourceAccount"
        values   = [local.account]
      }
    }
  }

  # CloudWatch alarms and EventBridge rules publish to the security alerts topic, which this key
  # encrypts. CloudWatch supports the source conditions; EventBridge does not in a KMS key policy,
  # so for it the topic policy's source account condition is the limit.
  dynamic "statement" {
    for_each = each.key == "logs" ? [1] : []
    content {
      sid       = "AllowAlarmPublishing"
      actions   = ["kms:Decrypt", "kms:GenerateDataKey*"]
      resources = ["*"]
      principals {
        type        = "Service"
        identifiers = ["cloudwatch.amazonaws.com"]
      }
      condition {
        test     = "StringEquals"
        variable = "aws:SourceAccount"
        values   = [local.account]
      }
      condition {
        test     = "ArnLike"
        variable = "aws:SourceArn"
        values   = ["arn:${data.aws_partition.this.partition}:cloudwatch:${data.aws_region.this.region}:${local.account}:alarm:*"]
      }
    }
  }

  dynamic "statement" {
    for_each = each.key == "logs" ? [1] : []
    content {
      sid       = "AllowRulePublishing"
      actions   = ["kms:Decrypt", "kms:GenerateDataKey*"]
      resources = ["*"]
      principals {
        type        = "Service"
        identifiers = ["events.amazonaws.com"]
      }
    }
  }
}

resource "aws_kms_key" "this" {
  for_each = local.classes

  description             = "${var.name} ${each.key}: ${each.value}"
  enable_key_rotation     = true
  rotation_period_in_days = 365
  deletion_window_in_days = 30
  policy                  = data.aws_iam_policy_document.key[each.key].json
  tags                    = merge(var.tags, var.ctrl.key_management, var.ctrl.encryption_at_rest, { "data-class" = each.key })
}

resource "aws_kms_alias" "this" {
  for_each      = local.classes
  name          = "alias/${var.name}-${each.key}"
  target_key_id = aws_kms_key.this[each.key].key_id
}

output "key_arns" {
  value = { for k, v in aws_kms_key.this : k => v.arn }
}
