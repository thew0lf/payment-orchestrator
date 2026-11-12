# Data tier: Aurora PostgreSQL (the ledger and system of record), ElastiCache Valkey (hot state),
# MSK (events from the outbox), and the evidence bucket (settlement files, dispute evidence).
# Everything is encrypted with class-specific KMS keys, TLS-only, logged, and multi-AZ.

terraform {
  required_providers {
    aws    = { source = "hashicorp/aws", version = ">= 6.0, < 7.0" }
    random = { source = "hashicorp/random", version = ">= 3.6" }
  }
}

variable "name" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "data_subnet_ids" {
  type = list(string)
}

variable "client_cidrs" {
  type        = list(string)
  description = "CIDRs allowed to reach the data tier (the app subnets)."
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

variable "log_retention_days" {
  type    = number
  default = 365
}

data "aws_caller_identity" "this" {}

# --------------------------------------------------------------------------- Aurora PostgreSQL

resource "aws_db_subnet_group" "this" {
  name       = "${var.name}-data"
  subnet_ids = var.data_subnet_ids
  tags       = merge(var.tags, var.ctrl.network_segmentation)
}

resource "aws_security_group" "aurora" {
  name        = "${var.name}-aurora"
  description = "PostgreSQL from the app tier only"
  vpc_id      = var.vpc_id
  ingress {
    description = "PostgreSQL from app subnets"
    from_port   = 5432
    to_port     = 5432
    protocol    = "tcp"
    cidr_blocks = var.client_cidrs
  }
  tags = merge(var.tags, var.ctrl.network_segmentation)
}

resource "aws_rds_cluster_parameter_group" "this" {
  name   = "${var.name}-aurora-pg17"
  family = "aurora-postgresql17"

  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }
  parameter {
    name         = "shared_preload_libraries"
    value        = "pgaudit,pg_stat_statements"
    apply_method = "pending-reboot"
  }
  parameter {
    name  = "pgaudit.log"
    value = "ddl,role,write"
  }
  parameter {
    name  = "log_connections"
    value = "1"
  }
  parameter {
    name  = "log_disconnections"
    value = "1"
  }
  # Debezium reads the outbox through logical replication.
  parameter {
    name         = "rds.logical_replication"
    value        = "1"
    apply_method = "pending-reboot"
  }

  tags = merge(var.tags, var.ctrl.encryption_in_transit, var.ctrl.audit_logging)
}

resource "aws_cloudwatch_log_group" "aurora" {
  name              = "/aws/rds/cluster/${var.name}-ledger/postgresql"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arns["logs"]
  tags              = merge(var.tags, var.ctrl.audit_logging, var.ctrl.log_retention, var.ctrl.encryption_at_rest)
}

resource "aws_rds_cluster" "ledger" {
  #checkov:skip=CKV2_AWS_8:Selected by AWS Backup through the backup = standard tag (aws-backup module).
  #checkov:skip=CKV2_AWS_27:pgaudit logs DDL, role and write statements; logging every read would put customer data in logs.
  cluster_identifier                  = "${var.name}-ledger"
  engine                              = "aurora-postgresql"
  engine_version                      = "17.5"
  database_name                       = "payments"
  master_username                     = "payorch_admin"
  manage_master_user_password         = true
  master_user_secret_kms_key_id       = var.kms_key_arns["ledger"]
  iam_database_authentication_enabled = true
  db_subnet_group_name                = aws_db_subnet_group.this.name
  vpc_security_group_ids              = [aws_security_group.aurora.id]
  db_cluster_parameter_group_name     = aws_rds_cluster_parameter_group.this.name
  storage_encrypted                   = true
  kms_key_id                          = var.kms_key_arns["ledger"]
  backup_retention_period             = 35
  preferred_backup_window             = "05:00-06:00"
  copy_tags_to_snapshot               = true
  deletion_protection                 = true
  skip_final_snapshot                 = false
  final_snapshot_identifier           = "${var.name}-ledger-final"
  enabled_cloudwatch_logs_exports     = ["postgresql"]

  tags       = merge(var.tags, var.ctrl.encryption_at_rest, var.ctrl.backup_recovery, var.ctrl.authentication, { backup = "standard" })
  depends_on = [aws_cloudwatch_log_group.aurora]
}

resource "aws_rds_cluster_instance" "ledger" {
  count                                 = 2
  identifier                            = "${var.name}-ledger-${count.index}"
  cluster_identifier                    = aws_rds_cluster.ledger.id
  instance_class                        = "db.r7g.large"
  engine                                = aws_rds_cluster.ledger.engine
  engine_version                        = aws_rds_cluster.ledger.engine_version
  performance_insights_enabled          = true
  performance_insights_kms_key_id       = var.kms_key_arns["ledger"]
  performance_insights_retention_period = 7
  monitoring_interval                   = 60
  monitoring_role_arn                   = aws_iam_role.rds_monitoring.arn
  auto_minor_version_upgrade            = true
  publicly_accessible                   = false
  tags                                  = merge(var.tags, var.ctrl.availability_redundancy, var.ctrl.vulnerability_management)
}

data "aws_iam_policy_document" "rds_monitoring_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["monitoring.rds.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "rds_monitoring" {
  name               = "${var.name}-rds-monitoring"
  assume_role_policy = data.aws_iam_policy_document.rds_monitoring_assume.json
  tags               = merge(var.tags, var.ctrl.audit_logging)
}

resource "aws_iam_role_policy_attachment" "rds_monitoring" {
  role       = aws_iam_role.rds_monitoring.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonRDSEnhancedMonitoringRole"
}

# --------------------------------------------------------------------------- ElastiCache Valkey

resource "aws_elasticache_subnet_group" "this" {
  name       = "${var.name}-cache"
  subnet_ids = var.data_subnet_ids
  tags       = merge(var.tags, var.ctrl.network_segmentation)
}

resource "aws_security_group" "cache" {
  name        = "${var.name}-cache"
  description = "Valkey from the app tier only"
  vpc_id      = var.vpc_id
  ingress {
    description = "Valkey TLS from app subnets"
    from_port   = 6379
    to_port     = 6379
    protocol    = "tcp"
    cidr_blocks = var.client_cidrs
  }
  tags = merge(var.tags, var.ctrl.network_segmentation)
}

resource "random_password" "cache" {
  length  = 48
  special = false
}

resource "aws_secretsmanager_secret" "cache" {
  #checkov:skip=CKV2_AWS_57:Rotated by the deploy pipeline with a dual-token window (ElastiCache AUTH token rotation), not by a Lambda.
  name       = "${var.name}/cache/auth-token"
  kms_key_id = var.kms_key_arns["data"]
  tags       = merge(var.tags, var.ctrl.encryption_at_rest, var.ctrl.authentication)
}

resource "aws_secretsmanager_secret_version" "cache" {
  secret_id     = aws_secretsmanager_secret.cache.id
  secret_string = random_password.cache.result
}

resource "aws_cloudwatch_log_group" "cache" {
  name              = "/${var.name}/elasticache/slow-log"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arns["logs"]
  tags              = merge(var.tags, var.ctrl.audit_logging, var.ctrl.encryption_at_rest)
}

resource "aws_elasticache_replication_group" "this" {
  replication_group_id       = "${var.name}-hot"
  description                = "Idempotency fast path, caps, sticky sessions, circuit state"
  engine                     = "valkey"
  engine_version             = "8.0"
  node_type                  = "cache.r7g.large"
  num_cache_clusters         = 3
  automatic_failover_enabled = true
  multi_az_enabled           = true
  subnet_group_name          = aws_elasticache_subnet_group.this.name
  security_group_ids         = [aws_security_group.cache.id]
  at_rest_encryption_enabled = true
  kms_key_id                 = var.kms_key_arns["data"]
  transit_encryption_enabled = true
  auth_token                 = random_password.cache.result
  snapshot_retention_limit   = 7

  log_delivery_configuration {
    destination      = aws_cloudwatch_log_group.cache.name
    destination_type = "cloudwatch-logs"
    log_format       = "json"
    log_type         = "slow-log"
  }

  tags = merge(var.tags, var.ctrl.encryption_at_rest, var.ctrl.encryption_in_transit, var.ctrl.availability_redundancy)
}

# --------------------------------------------------------------------------- MSK

resource "aws_security_group" "msk" {
  name        = "${var.name}-msk"
  description = "Kafka over TLS with IAM auth from the app tier only"
  vpc_id      = var.vpc_id
  ingress {
    description = "Kafka IAM TLS from app subnets"
    from_port   = 9098
    to_port     = 9098
    protocol    = "tcp"
    cidr_blocks = var.client_cidrs
  }
  tags = merge(var.tags, var.ctrl.network_segmentation)
}

resource "aws_cloudwatch_log_group" "msk" {
  name              = "/${var.name}/msk/brokers"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arns["logs"]
  tags              = merge(var.tags, var.ctrl.audit_logging, var.ctrl.encryption_at_rest)
}

resource "aws_msk_cluster" "events" {
  cluster_name           = "${var.name}-events"
  kafka_version          = "3.8.x"
  number_of_broker_nodes = 3

  broker_node_group_info {
    instance_type   = "kafka.m7g.large"
    client_subnets  = var.data_subnet_ids
    security_groups = [aws_security_group.msk.id]
    storage_info {
      ebs_storage_info {
        volume_size = 500
      }
    }
  }

  encryption_info {
    encryption_at_rest_kms_key_arn = var.kms_key_arns["ledger"]
    encryption_in_transit {
      client_broker = "TLS"
      in_cluster    = true
    }
  }

  client_authentication {
    sasl {
      iam = true
    }
    unauthenticated = false
  }

  logging_info {
    broker_logs {
      cloudwatch_logs {
        enabled   = true
        log_group = aws_cloudwatch_log_group.msk.name
      }
    }
  }

  enhanced_monitoring = "PER_TOPIC_PER_BROKER"
  tags                = merge(var.tags, var.ctrl.encryption_at_rest, var.ctrl.encryption_in_transit, var.ctrl.availability_redundancy, var.ctrl.authentication)
}

# --------------------------------------------------------------------------- evidence bucket

resource "aws_s3_bucket" "evidence" {
  #checkov:skip=CKV_AWS_144:Copied to the disaster recovery region by AWS Backup (backup = standard).
  bucket = "${var.name}-evidence-${data.aws_caller_identity.this.account_id}"
  tags   = merge(var.tags, var.ctrl.encryption_at_rest, var.ctrl.data_deletion, { backup = "standard" })
}

variable "access_log_bucket" {
  type        = string
  description = "Bucket that receives S3 server access logs (the log archive)."
}

resource "aws_s3_bucket_logging" "evidence" {
  bucket        = aws_s3_bucket.evidence.id
  target_bucket = var.access_log_bucket
  target_prefix = "s3-access/evidence/"
}

resource "aws_s3_bucket_notification" "evidence" {
  bucket      = aws_s3_bucket.evidence.id
  eventbridge = true
}

resource "aws_s3_bucket_versioning" "evidence" {
  bucket = aws_s3_bucket.evidence.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "evidence" {
  bucket = aws_s3_bucket.evidence.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = var.kms_key_arns["data"]
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "evidence" {
  bucket                  = aws_s3_bucket.evidence.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "evidence" {
  bucket = aws_s3_bucket.evidence.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "evidence" {
  bucket = aws_s3_bucket.evidence.id
  rule {
    id     = "abort-incomplete-uploads"
    status = "Enabled"
    filter {}
    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
  rule {
    id     = "settlement-files"
    status = "Enabled"
    filter {
      prefix = "settlement/"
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
    id     = "scratch"
    status = "Enabled"
    filter {
      prefix = "tmp/"
    }
    expiration {
      days = 7
    }
  }
}

resource "aws_s3_bucket_policy" "evidence" {
  bucket = aws_s3_bucket.evidence.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "DenyInsecureTransport"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.evidence.arn, "${aws_s3_bucket.evidence.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
}

# Weekly scan of the evidence bucket for card numbers and personal data that should not be there.
# Supports confirming PCI scope every six months and catching PHI outside approved stores.
resource "aws_macie2_classification_job" "evidence" {
  name     = "${var.name}-evidence-sensitive-data"
  job_type = "SCHEDULED"
  schedule_frequency {
    weekly_schedule = "MONDAY"
  }
  s3_job_definition {
    bucket_definitions {
      account_id = data.aws_caller_identity.this.account_id
      buckets    = [aws_s3_bucket.evidence.id]
    }
  }
  sampling_percentage = 100
  tags                = merge(var.tags, var.ctrl.data_protection_discovery)
}

output "aurora_endpoint" {
  value = aws_rds_cluster.ledger.endpoint
}

output "aurora_reader_endpoint" {
  value = aws_rds_cluster.ledger.reader_endpoint
}

output "cache_endpoint" {
  value = aws_elasticache_replication_group.this.primary_endpoint_address
}

output "msk_bootstrap_brokers_iam" {
  value = aws_msk_cluster.events.bootstrap_brokers_sasl_iam
}

output "evidence_bucket" {
  value = aws_s3_bucket.evidence.id
}
