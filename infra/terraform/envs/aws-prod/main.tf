# AWS production: the money-movement home. Primary region plus a disaster recovery region for
# backups. Apply order is handled by references; the baseline is safe to apply first on its own.

terraform {
  required_version = ">= 1.10"
  required_providers {
    aws    = { source = "hashicorp/aws", version = ">= 6.0, < 7.0" }
    random = { source = "hashicorp/random", version = ">= 3.6" }
  }
  # State in S3 with native locking; the bucket is created once by hand or a bootstrap stack.
  backend "s3" {
    key          = "payment-orchestrator/aws-prod.tfstate"
    encrypt      = true
    use_lockfile = true
  }
}

variable "name" {
  type    = string
  default = "payorch-prod"
}

variable "region" {
  type    = string
  default = "us-east-1"
}

variable "dr_region" {
  type    = string
  default = "us-west-2"
}

variable "azs" {
  type    = list(string)
  default = ["us-east-1a", "us-east-1b", "us-east-1c"]
}

variable "pci_egress_domains" {
  type        = list(string)
  description = "Processor and payout provider API domains reachable from the PCI zone."
}

variable "processor_ids" {
  type    = list(string)
  default = []
}

variable "admin_role_arns" {
  type    = list(string)
  default = []
}

variable "security_alert_emails" {
  type    = list(string)
  default = []
}

variable "assistant_chat_model_arns" {
  type        = list(string)
  description = "Bedrock foundation model or inference profile ARNs the assistant converses with; model access is granted in the account first."
}

variable "assistant_embedding_model_arns" {
  type        = list(string)
  description = "Bedrock embedding model ARNs for the assistant's knowledge index."
}

variable "enable_cloudhsm" {
  type    = bool
  default = false
}

provider "aws" {
  region = var.region
  default_tags {
    tags = local.tags
  }
}

provider "aws" {
  alias  = "dr"
  region = var.dr_region
  default_tags {
    tags = local.tags
  }
}

locals {
  tags = {
    project             = "payment-orchestrator"
    environment         = "prod"
    managed-by          = "terraform"
    data-classification = "restricted"
    controls-matrix     = "infra/terraform/controls/matrix.yaml"
  }
}

module "controls" {
  source      = "../../modules/controls"
  matrix_path = "${path.module}/../../controls/matrix.yaml"
}

locals {
  ctrl = module.controls.aws_tags
}

module "kms" {
  source = "../../modules/aws-kms"
  name   = var.name
  ctrl   = local.ctrl
}

module "kms_dr" {
  source    = "../../modules/aws-kms"
  providers = { aws = aws.dr }
  name      = "${var.name}-dr"
  ctrl      = local.ctrl
}

module "baseline" {
  source                = "../../modules/aws-baseline"
  name                  = var.name
  ctrl                  = local.ctrl
  kms_key_arns          = module.kms.key_arns
  security_alert_emails = var.security_alert_emails
}

module "network" {
  source             = "../../modules/aws-network"
  name               = var.name
  azs                = var.azs
  pci_egress_domains = var.pci_egress_domains
  ctrl               = local.ctrl
  kms_key_arns       = module.kms.key_arns
}

module "eks" {
  source          = "../../modules/aws-eks"
  name            = var.name
  vpc_id          = module.network.vpc_id
  app_subnet_ids  = module.network.subnet_ids["app"]
  pci_subnet_ids  = module.network.subnet_ids["pci"]
  admin_role_arns = var.admin_role_arns
  ctrl            = local.ctrl
  kms_key_arns    = module.kms.key_arns
}

module "data" {
  source            = "../../modules/aws-data"
  name              = var.name
  vpc_id            = module.network.vpc_id
  data_subnet_ids   = module.network.subnet_ids["data"]
  client_cidrs      = module.network.app_cidrs
  access_log_bucket = module.baseline.archive_bucket
  ctrl              = local.ctrl
  kms_key_arns      = module.kms.key_arns
  depends_on        = [module.baseline] # Macie must be enabled before the classification job
}

module "data_jobs" {
  source            = "../../modules/aws-data-jobs"
  name              = var.name
  vpc_id            = module.network.vpc_id
  subnet_ids        = module.network.subnet_ids["data"]
  endpoint_cidrs    = module.network.app_cidrs
  s3_prefix_list_id = module.network.s3_prefix_list_id
  evidence_bucket   = module.data.evidence_bucket
  access_log_bucket = module.baseline.archive_bucket
  ctrl              = local.ctrl
  kms_key_arns      = module.kms.key_arns
}

module "bedrock" {
  source               = "../../modules/aws-bedrock"
  name                 = var.name
  cluster_name         = module.eks.cluster_name
  chat_model_arns      = var.assistant_chat_model_arns
  embedding_model_arns = var.assistant_embedding_model_arns
  ctrl                 = local.ctrl
  kms_key_arns         = module.kms.key_arns
}

module "logging" {
  source                 = "../../modules/aws-logging"
  name                   = var.name
  cluster_name           = module.eks.cluster_name
  security_lake_kms_keys = { (var.region) = module.kms.key_arns["logs"], (var.dr_region) = module.kms_dr.key_arns["logs"] }
  vpc_id                 = module.network.vpc_id
  siem_subnet_ids        = module.network.subnet_ids["data"]
  siem_client_cidrs      = module.network.app_cidrs
  siem_admin_role_arn    = var.admin_role_arns[0]
  alarm_topic_arn        = module.baseline.security_topic_arn
  ctrl                   = local.ctrl
  kms_key_arns           = module.kms.key_arns
}

module "pci_zone" {
  source                    = "../../modules/aws-pci-zone"
  name                      = var.name
  vpc_id                    = module.network.vpc_id
  app_cidrs                 = module.network.app_cidrs
  pci_subnet_ids            = module.network.subnet_ids["pci"]
  pci_cidrs                 = module.network.pci_cidrs
  processor_ids             = var.processor_ids
  enable_cloudhsm           = var.enable_cloudhsm
  cluster_name              = module.eks.cluster_name
  cluster_security_group_id = module.eks.cluster_security_group_id
  ctrl                      = local.ctrl
  kms_key_arns              = module.kms.key_arns
}

module "edge" {
  source       = "../../modules/aws-edge"
  name         = var.name
  ctrl         = local.ctrl
  kms_key_arns = module.kms.key_arns
}

module "backup" {
  source         = "../../modules/aws-backup"
  providers      = { aws = aws, aws.dr = aws.dr }
  name           = var.name
  dr_kms_key_arn = module.kms_dr.key_arns["data"]
  ctrl           = local.ctrl
  kms_key_arns   = module.kms.key_arns
}

output "cluster_name" {
  value = module.eks.cluster_name
}

output "aurora_endpoint" {
  value = module.data.aurora_endpoint
}

output "web_acl_arn" {
  value = module.edge.web_acl_arn
}

output "security_hub_standards" {
  value = module.baseline.security_hub_standards
}

# The chart's securityGroupIds for the CDE workloads.
output "vault_security_group_id" {
  value = module.pci_zone.vault_security_group_id
}

output "connector_security_group_id" {
  value = module.pci_zone.connector_security_group_id
}
