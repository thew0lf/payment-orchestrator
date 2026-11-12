# AWS Backup with a vault locked in compliance mode (nobody, including the account root, can
# shorten retention or delete recovery points once the lock is set), daily and weekly plans, and a
# copy of every recovery point to the disaster recovery region. Resources opt in with the tag
# backup = standard.

terraform {
  required_providers {
    aws = {
      source                = "hashicorp/aws"
      version               = ">= 6.0, < 7.0"
      configuration_aliases = [aws.dr]
    }
  }
}

variable "name" {
  type = string
}

variable "dr_kms_key_arn" {
  type        = string
  description = "KMS key in the disaster recovery region for the copy vault."
}

variable "tags" {
  type    = map(string)
  default = {}
}

variable "ctrl" {
  type = map(map(string))
}

variable "kms_key_arns" {
  type = map(string)
}

data "aws_partition" "this" {}

resource "aws_backup_vault" "primary" {
  name        = "${var.name}-primary"
  kms_key_arn = var.kms_key_arns["data"]
  tags        = merge(var.tags, var.ctrl.backup_recovery, var.ctrl.encryption_at_rest)
}

resource "aws_backup_vault_lock_configuration" "primary" {
  backup_vault_name   = aws_backup_vault.primary.name
  min_retention_days  = 7
  max_retention_days  = 2555
  changeable_for_days = 3
}

resource "aws_backup_vault" "dr" {
  provider    = aws.dr
  name        = "${var.name}-dr"
  kms_key_arn = var.dr_kms_key_arn
  tags        = merge(var.tags, var.ctrl.backup_recovery, var.ctrl.availability_redundancy)
}

resource "aws_backup_vault_lock_configuration" "dr" {
  provider            = aws.dr
  backup_vault_name   = aws_backup_vault.dr.name
  min_retention_days  = 7
  max_retention_days  = 2555
  changeable_for_days = 3
}

resource "aws_backup_plan" "standard" {
  name = "${var.name}-standard"

  rule {
    rule_name         = "daily"
    target_vault_name = aws_backup_vault.primary.name
    schedule          = "cron(0 6 * * ? *)"
    lifecycle {
      delete_after = 35
    }
    copy_action {
      destination_vault_arn = aws_backup_vault.dr.arn
      lifecycle {
        delete_after = 35
      }
    }
  }

  rule {
    rule_name         = "weekly"
    target_vault_name = aws_backup_vault.primary.name
    schedule          = "cron(0 7 ? * SUN *)"
    lifecycle {
      cold_storage_after = 30
      delete_after       = 400
    }
    copy_action {
      destination_vault_arn = aws_backup_vault.dr.arn
      lifecycle {
        cold_storage_after = 30
        delete_after       = 400
      }
    }
  }

  tags = merge(var.tags, var.ctrl.backup_recovery, var.ctrl.availability_redundancy)
}

data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["backup.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "backup" {
  name               = "${var.name}-backup"
  assume_role_policy = data.aws_iam_policy_document.assume.json
  tags               = merge(var.tags, var.ctrl.backup_recovery, var.ctrl.access_control)
}

resource "aws_iam_role_policy_attachment" "backup" {
  for_each   = toset(["AWSBackupServiceRolePolicyForBackup", "AWSBackupServiceRolePolicyForRestores", "AWSBackupServiceRolePolicyForS3Backup", "AWSBackupServiceRolePolicyForS3Restore"])
  role       = aws_iam_role.backup.name
  policy_arn = "arn:${data.aws_partition.this.partition}:iam::aws:policy/service-role/${each.value}"
}

resource "aws_backup_selection" "tagged" {
  name         = "${var.name}-tagged"
  plan_id      = aws_backup_plan.standard.id
  iam_role_arn = aws_iam_role.backup.arn
  selection_tag {
    type  = "STRINGEQUALS"
    key   = "backup"
    value = "standard"
  }
}
