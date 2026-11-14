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

resource "aws_security_group" "connector" {
  #checkov:skip=CKV2_AWS_5:For connector gateway pods through a SecurityGroupPolicy (security groups for pods, backlog G9), not for an EC2 resource.
  name        = "${var.name}-connector-gateway"
  description = "Connector gateway: gRPC from the payments core only"
  vpc_id      = var.vpc_id
  ingress {
    description = "gRPC from the app tier"
    from_port   = 50051
    to_port     = 50051
    protocol    = "tcp"
    cidr_blocks = var.app_cidrs
  }
  egress {
    description = "HTTPS to processors, filtered by Network Firewall"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  tags = merge(var.tags, var.ctrl.network_segmentation, var.ctrl.egress_control)
}

resource "aws_security_group" "vault" {
  #checkov:skip=CKV2_AWS_5:For vault pods through a SecurityGroupPolicy (security groups for pods, backlog G9), not for an EC2 resource.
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
