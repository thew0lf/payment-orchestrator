# PCI zone controls on top of the segmented subnets: security groups that admit only the
# connector gateway into the zone and only the connector gateway into the vault, processor
# credentials in Secrets Manager under the PCI key, and an optional CloudHSM cluster for the
# vault's key-encryption key.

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

variable "app_cidrs" {
  type = list(string)
}

variable "pci_subnet_ids" {
  type = list(string)
}

variable "processor_ids" {
  type        = list(string)
  description = "Processors whose credentials live in the PCI zone, for example [\"proc_a\", \"proc_b\"]."
  default     = []
}

variable "enable_cloudhsm" {
  type        = bool
  default     = false
  description = "Custom vault option with an HSM-held KEK. Off by default; KMS is the default key provider."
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

variable "cluster_security_group_id" {
  type        = string
  description = "The EKS cluster security group (aws-eks output cluster_security_group_id), which the nodes, CoreDNS and istiod use."
}

resource "aws_security_group" "connector" {
  #checkov:skip=CKV2_AWS_5:Attached to connector gateway pods by the chart's SecurityGroupPolicy, not to an EC2 resource.
  name        = "${var.name}-connector-gateway"
  description = "Connector gateway pods: gRPC from the app tier only"
  vpc_id      = var.vpc_id
  # Empty, so rules once defined inline are revoked; the group's rules are the resources below.
  ingress = []
  egress  = []
  tags    = merge(var.tags, var.ctrl.network_segmentation, var.ctrl.egress_control)
}

resource "aws_vpc_security_group_ingress_rule" "connector_from_app" {
  for_each          = toset(var.app_cidrs)
  security_group_id = aws_security_group.connector.id
  description       = "gRPC from the payments core and the webhook ingester"
  cidr_ipv4         = each.value
  from_port         = 50063
  to_port           = 50063
  ip_protocol       = "tcp"
  tags              = merge(var.tags, var.ctrl.network_segmentation)
}

resource "aws_vpc_security_group_egress_rule" "connector_to_processors" {
  security_group_id = aws_security_group.connector.id
  description       = "HTTPS to processors, filtered by Network Firewall"
  cidr_ipv4         = "0.0.0.0/0"
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
  tags              = merge(var.tags, var.ctrl.egress_control)
}

# What every pod in the PCI zone needs besides its own flows: kubelet probes (rewritten by the
# mesh to the sidecar's ports 15020 and 15021), metrics scraping on 15020 from the app tier,
# DNS from CoreDNS and certificates from istiod, both on the cluster security group.
locals {
  pci_pod_groups = {
    connector = aws_security_group.connector.id
    vault     = aws_security_group.vault.id
  }
  pci_pod_cluster_flows = [
    { protocol = "udp", port = 53 },
    { protocol = "tcp", port = 53 },
    { protocol = "tcp", port = 15012 },
  ]
}

resource "aws_vpc_security_group_ingress_rule" "pci_pod_probes" {
  for_each                     = local.pci_pod_groups
  security_group_id            = each.value
  description                  = "Kubelet probes on the sidecar ports"
  referenced_security_group_id = var.cluster_security_group_id
  from_port                    = 15020
  to_port                      = 15021
  ip_protocol                  = "tcp"
  tags                         = merge(var.tags, var.ctrl.network_segmentation)
}

resource "aws_vpc_security_group_ingress_rule" "pci_pod_metrics" {
  for_each = merge([for name, group in local.pci_pod_groups : {
    for cidr in var.app_cidrs : "${name}-${cidr}" => { group = group, cidr = cidr }
  }]...)
  security_group_id = each.value.group
  description       = "Merged metrics from the monitoring namespace"
  cidr_ipv4         = each.value.cidr
  from_port         = 15020
  to_port           = 15020
  ip_protocol       = "tcp"
  tags              = merge(var.tags, var.ctrl.network_segmentation)
}

resource "aws_vpc_security_group_egress_rule" "pci_pod_cluster" {
  for_each = merge([for name, group in local.pci_pod_groups : {
    for flow in local.pci_pod_cluster_flows : "${name}-${flow.protocol}-${flow.port}" => merge(flow, { group = group })
  }]...)
  security_group_id            = each.value.group
  description                  = each.value.port == 53 ? "DNS to CoreDNS" : "Certificates and configuration from istiod"
  referenced_security_group_id = var.cluster_security_group_id
  from_port                    = each.value.port
  to_port                      = each.value.port
  ip_protocol                  = each.value.protocol
  tags                         = merge(var.tags, var.ctrl.network_segmentation)
}

resource "aws_vpc_security_group_ingress_rule" "cluster_from_pci_pods" {
  for_each                     = aws_vpc_security_group_egress_rule.pci_pod_cluster
  security_group_id            = var.cluster_security_group_id
  description                  = "${each.value.description} from PCI zone pods"
  referenced_security_group_id = each.value.security_group_id
  from_port                    = each.value.from_port
  to_port                      = each.value.to_port
  ip_protocol                  = each.value.ip_protocol
  tags                         = merge(var.tags, var.ctrl.network_segmentation)
}

resource "aws_security_group" "vault" {
  #checkov:skip=CKV2_AWS_5:Attached to vault pods by the chart's SecurityGroupPolicy, not to an EC2 resource.
  name        = "${var.name}-token-vault"
  description = "Token vault: gRPC from the connector gateway only"
  vpc_id      = var.vpc_id
  tags        = merge(var.tags, var.ctrl.network_segmentation)
}

resource "aws_vpc_security_group_ingress_rule" "vault_from_connector" {
  security_group_id            = aws_security_group.vault.id
  description                  = "gRPC from the connector gateway"
  referenced_security_group_id = aws_security_group.connector.id
  from_port                    = 50061
  to_port                      = 50061
  ip_protocol                  = "tcp"
  tags                         = merge(var.tags, var.ctrl.network_segmentation, var.ctrl.access_control)
}

resource "aws_vpc_security_group_egress_rule" "vault_to_processors" {
  security_group_id = aws_security_group.vault.id
  description       = "HTTPS Forward to processors, filtered by Network Firewall"
  cidr_ipv4         = "0.0.0.0/0"
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
  tags              = merge(var.tags, var.ctrl.egress_control)
}

resource "aws_vpc_security_group_egress_rule" "connector_to_vault" {
  security_group_id            = aws_security_group.connector.id
  description                  = "gRPC to the vault"
  referenced_security_group_id = aws_security_group.vault.id
  from_port                    = 50061
  to_port                      = 50061
  ip_protocol                  = "tcp"
  tags                         = merge(var.tags, var.ctrl.network_segmentation)
}

resource "aws_secretsmanager_secret" "processor" {
  #checkov:skip=CKV2_AWS_57:Processor API keys are rotated in the processor's portal on a 90-day runbook; there is no API to rotate them automatically.
  for_each                = toset(var.processor_ids)
  name                    = "${var.name}/pci/processors/${each.value}"
  description             = "Credentials for ${each.value}; read only by the connector gateway"
  kms_key_id              = var.kms_key_arns["pci"]
  recovery_window_in_days = 30
  tags                    = merge(var.tags, var.ctrl.encryption_at_rest, var.ctrl.key_management, var.ctrl.access_control)
}

resource "aws_cloudhsm_v2_cluster" "vault" {
  count      = var.enable_cloudhsm ? 1 : 0
  hsm_type   = "hsm2m.medium"
  mode       = "FIPS"
  subnet_ids = var.pci_subnet_ids
  tags       = merge(var.tags, var.ctrl.key_management, var.ctrl.encryption_at_rest)
}

resource "aws_cloudhsm_v2_hsm" "vault" {
  count      = var.enable_cloudhsm ? 2 : 0
  cluster_id = aws_cloudhsm_v2_cluster.vault[0].cluster_id
  subnet_id  = var.pci_subnet_ids[count.index]
}

output "connector_security_group_id" {
  value = aws_security_group.connector.id
}

output "vault_security_group_id" {
  value = aws_security_group.vault.id
}

output "processor_secret_arns" {
  value = { for k, v in aws_secretsmanager_secret.processor : k => v.arn }
}

# --------------------------------------------------------------------------- vault KEK in KMS

variable "cluster_name" {
  type        = string
  description = "EKS cluster whose token-vault service account gets the vault role through Pod Identity."
}

variable "namespace" {
  type    = string
  default = "payorch"
}

data "aws_caller_identity" "this" {}
data "aws_partition" "this" {}

data "aws_iam_policy_document" "vault_assume" {
  statement {
    actions = ["sts:AssumeRole", "sts:TagSession"]
    principals {
      type        = "Service"
      identifiers = ["pods.eks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "vault" {
  name               = "${var.name}-token-vault"
  assume_role_policy = data.aws_iam_policy_document.vault_assume.json
  tags               = merge(var.tags, var.ctrl.access_control, var.ctrl.key_management)
}

resource "aws_eks_pod_identity_association" "vault" {
  cluster_name    = var.cluster_name
  namespace       = var.namespace
  service_account = "token-vault"
  role_arn        = aws_iam_role.vault.arn
  tags            = merge(var.tags, var.ctrl.access_control)
}

# The account statement administers the key and excludes Encrypt, Decrypt and grants; the policy
# allows Encrypt and Decrypt to the vault role only, and only with the vault_token encryption
# context, so a wrapped data key opens for its own record.
data "aws_iam_policy_document" "vault_kek" {
  #checkov:skip=CKV_AWS_111:Key administration only; "*" in a key policy means this key.
  #checkov:skip=CKV_AWS_356:"*" in a key policy means this key.
  #checkov:skip=CKV_AWS_109:Account-root administration statement required so the key never becomes unmanageable; it excludes encrypt and decrypt.
  statement {
    sid = "AccountAdministersWithoutUse"
    actions = [
      "kms:CreateAlias", "kms:Describe*", "kms:Enable*", "kms:List*", "kms:Put*", "kms:Update*", "kms:Revoke*",
      "kms:Disable*", "kms:Get*", "kms:Delete*", "kms:TagResource", "kms:UntagResource",
      "kms:ScheduleKeyDeletion", "kms:CancelKeyDeletion", "kms:RotateKeyOnDemand",
    ]
    resources = ["*"]
    principals {
      type        = "AWS"
      identifiers = ["arn:${data.aws_partition.this.partition}:iam::${data.aws_caller_identity.this.account_id}:root"]
    }
  }
  statement {
    sid       = "VaultWrapsDataKeys"
    actions   = ["kms:Encrypt", "kms:Decrypt"]
    resources = ["*"]
    principals {
      type        = "AWS"
      identifiers = [aws_iam_role.vault.arn]
    }
    condition {
      test     = "Null"
      variable = "kms:EncryptionContext:vault_token"
      values   = ["false"]
    }
  }
}

resource "aws_kms_key" "vault_kek" {
  description             = "${var.name} token vault key-encryption key"
  enable_key_rotation     = true
  rotation_period_in_days = 365
  deletion_window_in_days = 30
  policy                  = data.aws_iam_policy_document.vault_kek.json
  tags                    = merge(var.tags, var.ctrl.key_management, var.ctrl.encryption_at_rest, { "data-class" = "pci" })
}

resource "aws_kms_alias" "vault_kek" {
  name          = "alias/${var.name}-vault-kek"
  target_key_id = aws_kms_key.vault_kek.key_id
}

output "vault_kek_alias" {
  value       = aws_kms_alias.vault_kek.name
  description = "VAULT_KMS_KEY_ID for the token vault."
}

output "vault_role_arn" {
  value = aws_iam_role.vault.arn
}

# --------------------------------------------------------------------------- vault database

# The vault's own Aurora PostgreSQL in the PCI subnets, encrypted under the PCI zone key. Rows hold
# ciphertext, wrapped data keys and non-sensitive card facts. Only the PCI subnets reach it.
variable "pci_cidrs" {
  type        = list(string)
  description = "CIDRs of the PCI subnets (aws-network output pci_cidrs)."
}

variable "vault_db_log_retention_days" {
  type    = number
  default = 400
}

resource "aws_db_subnet_group" "vault" {
  name       = "${var.name}-vault"
  subnet_ids = var.pci_subnet_ids
  tags       = merge(var.tags, var.ctrl.network_segmentation)
}

resource "aws_security_group" "vault_db" {
  name = "${var.name}-vault-db"
  # The description is the one the group was created with; changing it replaces the group, which
  # the database holds. The rule below admits only the vault pods' group.
  description = "Vault PostgreSQL from the PCI subnets only"
  vpc_id      = var.vpc_id
  ingress {
    description     = "PostgreSQL from the vault pods' security group"
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_security_group.vault.id]
  }
  tags = merge(var.tags, var.ctrl.network_segmentation)
}

resource "aws_rds_cluster_parameter_group" "vault" {
  name   = "${var.name}-vault-pg17"
  family = "aurora-postgresql17"
  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }
  parameter {
    name         = "shared_preload_libraries"
    value        = "pgaudit"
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
  tags = merge(var.tags, var.ctrl.encryption_in_transit, var.ctrl.audit_logging)
}

resource "aws_vpc_security_group_egress_rule" "vault_to_db" {
  security_group_id            = aws_security_group.vault.id
  description                  = "PostgreSQL to the vault Aurora"
  referenced_security_group_id = aws_security_group.vault_db.id
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
  tags                         = merge(var.tags, var.ctrl.network_segmentation)
}

resource "aws_cloudwatch_log_group" "vault_db" {
  name              = "/aws/rds/cluster/${var.name}-vault/postgresql"
  retention_in_days = var.vault_db_log_retention_days
  kms_key_id        = var.kms_key_arns["logs"]
  tags              = merge(var.tags, var.ctrl.audit_logging, var.ctrl.log_retention, var.ctrl.encryption_at_rest)
}

resource "aws_rds_cluster" "vault" {
  #checkov:skip=CKV2_AWS_8:Selected by AWS Backup through the backup = standard tag (aws-backup module).
  #checkov:skip=CKV2_AWS_27:pgaudit logs DDL, role and write statements; reads of sealed records are logged by the vault's own audit.
  cluster_identifier                  = "${var.name}-vault"
  engine                              = "aurora-postgresql"
  engine_version                      = "17.5"
  database_name                       = "vault"
  master_username                     = "vault_admin"
  manage_master_user_password         = true
  master_user_secret_kms_key_id       = var.kms_key_arns["pci"]
  iam_database_authentication_enabled = true
  db_subnet_group_name                = aws_db_subnet_group.vault.name
  vpc_security_group_ids              = [aws_security_group.vault_db.id]
  db_cluster_parameter_group_name     = aws_rds_cluster_parameter_group.vault.name
  storage_encrypted                   = true
  kms_key_id                          = var.kms_key_arns["pci"]
  backup_retention_period             = 35
  preferred_backup_window             = "05:00-06:00"
  copy_tags_to_snapshot               = true
  deletion_protection                 = true
  skip_final_snapshot                 = false
  final_snapshot_identifier           = "${var.name}-vault-final"
  enabled_cloudwatch_logs_exports     = ["postgresql"]
  tags                                = merge(var.tags, var.ctrl.encryption_at_rest, var.ctrl.backup_recovery, var.ctrl.authentication, { backup = "standard", "data-class" = "pci" })
  depends_on                          = [aws_cloudwatch_log_group.vault_db]
}

data "aws_iam_policy_document" "vault_db_monitoring_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["monitoring.rds.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "vault_db_monitoring" {
  name               = "${var.name}-vault-db-monitoring"
  assume_role_policy = data.aws_iam_policy_document.vault_db_monitoring_assume.json
  tags               = merge(var.tags, var.ctrl.audit_logging)
}

resource "aws_iam_role_policy_attachment" "vault_db_monitoring" {
  role       = aws_iam_role.vault_db_monitoring.name
  policy_arn = "arn:${data.aws_partition.this.partition}:iam::aws:policy/service-role/AmazonRDSEnhancedMonitoringRole"
}

resource "aws_rds_cluster_instance" "vault" {
  count                                 = 2
  identifier                            = "${var.name}-vault-${count.index}"
  cluster_identifier                    = aws_rds_cluster.vault.id
  instance_class                        = "db.r7g.large"
  engine                                = aws_rds_cluster.vault.engine
  engine_version                        = aws_rds_cluster.vault.engine_version
  performance_insights_enabled          = true
  performance_insights_kms_key_id       = var.kms_key_arns["pci"]
  performance_insights_retention_period = 7
  monitoring_interval                   = 60
  monitoring_role_arn                   = aws_iam_role.vault_db_monitoring.arn
  auto_minor_version_upgrade            = true
  publicly_accessible                   = false
  tags                                  = merge(var.tags, var.ctrl.availability_redundancy, var.ctrl.vulnerability_management)
}

output "vault_db_endpoint" {
  value = aws_rds_cluster.vault.endpoint
}

output "vault_db_master_secret_arn" {
  value = aws_rds_cluster.vault.master_user_secret[0].secret_arn
}
