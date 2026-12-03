# GCP edge: live second copy of the Go edge and risk service, plus analytics. No ledger here.

terraform {
  required_version = ">= 1.10"
  required_providers {
    google = { source = "hashicorp/google", version = ">= 6.0" }
  }
  backend "gcs" {
    prefix = "payment-orchestrator/gcp-edge"
  }
}

variable "project_id" {
  type = string
}

variable "region" {
  type    = string
  default = "us-east4"
}

variable "rbac_security_group" {
  type = string
}

variable "admin_cidrs" {
  type    = list(string)
  default = []
}

provider "google" {
  project = var.project_id
  region  = var.region
  default_labels = {
    project     = "payment-orchestrator"
    environment = "prod"
    managed-by  = "terraform"
  }
}

module "controls" {
  source      = "../../modules/controls"
  matrix_path = "${path.module}/../../controls/matrix.yaml"
}

module "edge" {
  source              = "../../modules/gcp-edge"
  name                = "payorch-prod"
  project_id          = var.project_id
  region              = var.region
  admin_cidrs         = var.admin_cidrs
  rbac_security_group = var.rbac_security_group
  ctrl                = module.controls.gcp_labels
}

output "cluster_name" {
  value = module.edge.cluster_name
}
