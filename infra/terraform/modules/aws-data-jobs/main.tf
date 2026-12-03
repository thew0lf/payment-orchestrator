# Batch data jobs: the event lake bucket and an EMR Serverless application that runs the PySpark
# jobs in services/data-jobs (point-in-time training sets, ratio backfills, settlement
# reconciliation). Jobs run in the data subnets with no internet route, read through VPC endpoints,
# and write only under their own prefixes.

terraform {
  required_providers {
    aws = { source = "hashicorp/aws", version = ">= 6.0, < 7.0" }
  }
}

variable "name" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "subnet_ids" {
  type        = list(string)
  description = "Private data subnets for the job workers."
}

variable "endpoint_cidrs" {
  type        = list(string)
  description = "CIDRs of the subnets holding the VPC interface endpoints the workers call over 443 (STS, Logs, KMS)."
}

variable "s3_prefix_list_id" {
  type        = string
  description = "Prefix list of the S3 gateway endpoint."
}

variable "evidence_bucket" {
  type        = string
  description = "Bucket holding processor settlement files under settlement/."
}

variable "access_log_bucket" {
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
  type    = number
  default = 365
}

variable "max_vcpu" {
  type    = number
  default = 64
}

data "aws_caller_identity" "this" {}
data "aws_partition" "this" {}

locals {
  account = data.aws_caller_identity.this.account_id
  # Prefixes in the lake: inputs the jobs read, outputs each job owns.
  read_prefixes  = ["events/", "labels/", "ledger/", "artifacts/"]
  write_prefixes = ["training/", "ratios/", "velocity/", "settlement-recon/"]
}

# --------------------------------------------------------------------------- lake bucket

resource "aws_s3_bucket" "lake" {
  #checkov:skip=CKV_AWS_144:Copied to the disaster recovery region by AWS Backup (backup = standard).
  bucket = "${var.name}-lake-${local.account}"
  tags   = merge(var.tags, var.ctrl.encryption_at_rest, var.ctrl.data_deletion, var.ctrl.access_control, { backup = "standard" })
}

resource "aws_s3_bucket_logging" "lake" {
  bucket        = aws_s3_bucket.lake.id
  target_bucket = var.access_log_bucket
  target_prefix = "s3-access/lake/"
}

resource "aws_s3_bucket_notification" "lake" {
  bucket      = aws_s3_bucket.lake.id
  eventbridge = true
}

resource "aws_s3_bucket_versioning" "lake" {
  bucket = aws_s3_bucket.lake.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "lake" {
  bucket = aws_s3_bucket.lake.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = var.kms_key_arns["data"]
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "lake" {
  bucket                  = aws_s3_bucket.lake.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "lake" {
  bucket = aws_s3_bucket.lake.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

data "aws_iam_policy_document" "lake_tls" {
  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.lake.arn, "${aws_s3_bucket.lake.arn}/*"]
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
}

resource "aws_s3_bucket_policy" "lake" {
  bucket = aws_s3_bucket.lake.id
  policy = data.aws_iam_policy_document.lake_tls.json
}

resource "aws_s3_bucket_lifecycle_configuration" "lake" {
  bucket = aws_s3_bucket.lake.id
  rule {
    id     = "abort-incomplete-uploads"
    status = "Enabled"
    filter {}
    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
  rule {
    id     = "events"
    status = "Enabled"
    filter {
      prefix = "events/"
    }
    transition {
      days          = 90
      storage_class = "GLACIER_IR"
    }
    expiration {
      days = 2555
    }
    noncurrent_version_expiration {
      noncurrent_days = 30
    }
  }
  rule {
    id     = "job-outputs"
    status = "Enabled"
    filter {
      prefix = "training/"
    }
    expiration {
      days = 730
    }
    noncurrent_version_expiration {
      noncurrent_days = 7
    }
  }
}

# --------------------------------------------------------------------------- job role

data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["emr-serverless.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account]
    }
  }
}

resource "aws_iam_role" "jobs" {
  name               = "${var.name}-data-jobs"
  assume_role_policy = data.aws_iam_policy_document.assume.json
  tags               = merge(var.tags, var.ctrl.access_control)
}

data "aws_iam_policy_document" "jobs" {
  statement {
    sid       = "ListLake"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.lake.arn]
  }
  statement {
    sid       = "ReadInputs"
    actions   = ["s3:GetObject"]
    resources = [for p in concat(local.read_prefixes, local.write_prefixes) : "${aws_s3_bucket.lake.arn}/${p}*"]
  }
  statement {
    sid       = "WriteOwnOutputs"
    actions   = ["s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload"]
    resources = [for p in local.write_prefixes : "${aws_s3_bucket.lake.arn}/${p}*"]
  }
  statement {
    sid       = "ReadSettlementFiles"
    actions   = ["s3:GetObject"]
    resources = ["arn:${data.aws_partition.this.partition}:s3:::${var.evidence_bucket}/settlement/*"]
  }
  statement {
    sid       = "ListSettlementFiles"
    actions   = ["s3:ListBucket"]
    resources = ["arn:${data.aws_partition.this.partition}:s3:::${var.evidence_bucket}"]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["settlement/*"]
    }
  }
  statement {
    sid       = "DataKey"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [var.kms_key_arns["data"]]
  }
  statement {
    sid       = "JobLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"]
    resources = ["${aws_cloudwatch_log_group.jobs.arn}:*"]
  }
}

resource "aws_iam_role_policy" "jobs" {
  name   = "data-jobs"
  role   = aws_iam_role.jobs.id
  policy = data.aws_iam_policy_document.jobs.json
}

resource "aws_cloudwatch_log_group" "jobs" {
  name              = "/payorch/${var.name}/data-jobs"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arns["logs"]
  tags              = merge(var.tags, var.ctrl.audit_logging, var.ctrl.log_retention)
}

# --------------------------------------------------------------------------- EMR Serverless

resource "aws_security_group" "jobs" {
  #checkov:skip=CKV2_AWS_5:Attached to the EMR Serverless application's network_configuration, which the check does not follow.
  name        = "${var.name}-data-jobs"
  description = "EMR Serverless workers: no inbound; HTTPS to VPC endpoints and S3 only"
  vpc_id      = var.vpc_id
  tags        = merge(var.tags, var.ctrl.network_segmentation, var.ctrl.egress_control)

  egress {
    description = "HTTPS to VPC interface endpoints"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = var.endpoint_cidrs
  }

  egress {
    description     = "HTTPS to S3 through the gateway endpoint"
    from_port       = 443
    to_port         = 443
    protocol        = "tcp"
    prefix_list_ids = [var.s3_prefix_list_id]
  }
}

resource "aws_emrserverless_application" "jobs" {
  name          = "${var.name}-data-jobs"
  release_label = "emr-spark-8.0.0" # Spark 4.0.2, Python 3.13; matches services/data-jobs
  type          = "spark"
  architecture  = "ARM64"
  tags          = merge(var.tags, var.ctrl.encryption_in_transit, var.ctrl.network_segmentation)

  maximum_capacity {
    cpu    = "${var.max_vcpu} vCPU"
    memory = "${var.max_vcpu * 4} GB"
  }

  auto_start_configuration {
    enabled = true
  }

  auto_stop_configuration {
    enabled              = true
    idle_timeout_minutes = 15
  }

  network_configuration {
    subnet_ids         = var.subnet_ids
    security_group_ids = [aws_security_group.jobs.id]
  }

  monitoring_configuration {
    cloudwatch_logging_configuration {
      enabled                = true
      log_group_name         = aws_cloudwatch_log_group.jobs.name
      encryption_key_arn     = var.kms_key_arns["logs"]
      log_stream_name_prefix = "jobs"
    }
  }
}

output "lake_bucket" {
  value = aws_s3_bucket.lake.id
}

output "application_id" {
  value = aws_emrserverless_application.jobs.id
}

output "job_role_arn" {
  value = aws_iam_role.jobs.arn
}
