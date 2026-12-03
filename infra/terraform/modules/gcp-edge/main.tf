# GCP edge: a second, live copy of the Go edge (connector gateway, router, webhook ingester) and
# the risk service on a private GKE Autopilot cluster, plus the analytics landing zone. The ledger
# never lives here. Controls mirror the AWS side: CMEK everywhere, private cluster, Cloud Armor,
# data access audit logs, a locked log bucket, and organization policy guardrails on the project.

terraform {
  required_providers {
    google = { source = "hashicorp/google", version = ">= 6.0" }
  }
}

variable "name" {
  type = string
}

variable "project_id" {
  type = string
}

variable "region" {
  type    = string
  default = "us-east4"
}

variable "cidr" {
  type    = string
  default = "10.60.0.0/20"
}

variable "pods_cidr" {
  type    = string
  default = "10.64.0.0/14"
}

variable "services_cidr" {
  type    = string
  default = "10.68.0.0/20"
}

variable "master_cidr" {
  type    = string
  default = "172.16.0.0/28"
}

variable "admin_cidrs" {
  type        = list(string)
  description = "Networks allowed to reach the private control plane (VPN, bastion)."
  default     = []
}

variable "rbac_security_group" {
  type        = string
  description = "Google Group that holds the GKE RBAC groups, for example gke-security-groups@example.com."
}

variable "labels" {
  type    = map(string)
  default = {}
}

variable "ctrl" {
  type        = map(map(string))
  description = "gcp_labels from the controls module."
}

data "google_project" "this" {
  project_id = var.project_id
}

locals {
  gke_agent  = "service-${data.google_project.this.number}@container-engine-robot.iam.gserviceaccount.com"
  logs_agent = "service-${data.google_project.this.number}@gcp-sa-logging.iam.gserviceaccount.com"
}

# --------------------------------------------------------------------------- keys

resource "google_kms_key_ring" "this" {
  project  = var.project_id
  name     = "${var.name}-edge"
  location = var.region
}

resource "google_kms_crypto_key" "this" {
  for_each        = toset(["gke-secrets", "logs", "data"])
  name            = each.value
  key_ring        = google_kms_key_ring.this.id
  rotation_period = "7776000s"
  labels          = merge(var.labels, var.ctrl.key_management, var.ctrl.encryption_at_rest)
  lifecycle {
    prevent_destroy = true
  }
}

resource "google_kms_crypto_key_iam_member" "gke" {
  crypto_key_id = google_kms_crypto_key.this["gke-secrets"].id
  role          = "roles/cloudkms.cryptoKeyEncrypterDecrypter"
  member        = "serviceAccount:${local.gke_agent}"
}

# --------------------------------------------------------------------------- network

resource "google_compute_network" "this" {
  project                 = var.project_id
  name                    = "${var.name}-edge"
  auto_create_subnetworks = false
}

resource "google_compute_subnetwork" "this" {
  project                  = var.project_id
  name                     = "${var.name}-edge"
  region                   = var.region
  network                  = google_compute_network.this.id
  ip_cidr_range            = var.cidr
  private_ip_google_access = true

  secondary_ip_range {
    range_name    = "pods"
    ip_cidr_range = var.pods_cidr
  }
  secondary_ip_range {
    range_name    = "services"
    ip_cidr_range = var.services_cidr
  }

  log_config {
    aggregation_interval = "INTERVAL_1_MIN"
    flow_sampling        = 1.0
    metadata             = "INCLUDE_ALL_METADATA"
  }
}

# Explicit firewall: deny all ingress except Google health checks and the control plane.
resource "google_compute_firewall" "deny_ingress" {
  project   = var.project_id
  name      = "${var.name}-deny-all-ingress"
  network   = google_compute_network.this.id
  direction = "INGRESS"
  priority  = 65000
  deny {
    protocol = "all"
  }
  source_ranges = ["0.0.0.0/0"]
  log_config {
    metadata = "INCLUDE_ALL_METADATA"
  }
}

resource "google_compute_firewall" "health_checks" {
  project   = var.project_id
  name      = "${var.name}-allow-health-checks"
  network   = google_compute_network.this.id
  direction = "INGRESS"
  priority  = 1000
  allow {
    protocol = "tcp"
  }
  source_ranges = ["35.191.0.0/16", "130.211.0.0/22"]
  log_config {
    metadata = "INCLUDE_ALL_METADATA"
  }
}

resource "google_compute_router" "this" {
  project = var.project_id
  name    = "${var.name}-edge"
  region  = var.region
  network = google_compute_network.this.id
}

resource "google_compute_router_nat" "this" {
  project                            = var.project_id
  name                               = "${var.name}-edge"
  router                             = google_compute_router.this.name
  region                             = var.region
  nat_ip_allocate_option             = "AUTO_ONLY"
  source_subnetwork_ip_ranges_to_nat = "ALL_SUBNETWORKS_ALL_IP_RANGES"
  log_config {
    enable = true
    filter = "ALL"
  }
}

# --------------------------------------------------------------------------- GKE Autopilot

resource "google_container_cluster" "edge" {
  #checkov:skip=CKV_GCP_12:Autopilot runs GKE Dataplane V2, which enforces network policy by default.
  #checkov:skip=CKV_GCP_13:Autopilot disables client certificate issuance.
  #checkov:skip=CKV_GCP_61:Autopilot manages node visibility; subnet flow logs are on.
  #checkov:skip=CKV_GCP_69:Autopilot enforces Workload Identity and the GKE metadata server.
  #checkov:skip=CKV_GCP_21:resource_labels is set from merged control labels, which Checkov cannot resolve.
  project             = var.project_id
  name                = "${var.name}-edge"
  location            = var.region
  enable_autopilot    = true
  network             = google_compute_network.this.id
  subnetwork          = google_compute_subnetwork.this.id
  deletion_protection = true

  ip_allocation_policy {
    cluster_secondary_range_name  = "pods"
    services_secondary_range_name = "services"
  }

  private_cluster_config {
    enable_private_nodes    = true
    enable_private_endpoint = true
    master_ipv4_cidr_block  = var.master_cidr
  }

  master_authorized_networks_config {
    dynamic "cidr_blocks" {
      for_each = var.admin_cidrs
      content {
        cidr_block = cidr_blocks.value
      }
    }
  }

  database_encryption {
    state    = "ENCRYPTED"
    key_name = google_kms_crypto_key.this["gke-secrets"].id
  }

  release_channel {
    channel = "REGULAR"
  }

  binary_authorization {
    evaluation_mode = "PROJECT_SINGLETON_POLICY_ENFORCE"
  }

  authenticator_groups_config {
    security_group = var.rbac_security_group
  }

  resource_labels = merge(var.labels, var.ctrl.encryption_at_rest, var.ctrl.access_control, var.ctrl.availability_redundancy, var.ctrl.vulnerability_management)

  depends_on = [google_kms_crypto_key_iam_member.gke]
}

# --------------------------------------------------------------------------- Cloud Armor

resource "google_compute_security_policy" "edge" {
  project = var.project_id
  name    = "${var.name}-edge"

  rule {
    action   = "deny(403)"
    priority = 1000
    match {
      expr {
        expression = "evaluatePreconfiguredWaf('sqli-v33-stable', {'sensitivity': 1})"
      }
    }
    description = "SQL injection"
  }

  rule {
    action   = "deny(403)"
    priority = 1010
    match {
      expr {
        expression = "evaluatePreconfiguredWaf('xss-v33-stable', {'sensitivity': 1})"
      }
    }
    description = "Cross-site scripting"
  }

  rule {
    action   = "deny(403)"
    priority = 1020
    match {
      expr {
        expression = "evaluatePreconfiguredWaf('cve-canary')"
      }
    }
    description = "Log4j and other CVE canaries"
  }

  rule {
    action   = "throttle"
    priority = 2000
    match {
      versioned_expr = "SRC_IPS_V1"
      config {
        src_ip_ranges = ["*"]
      }
    }
    rate_limit_options {
      conform_action = "allow"
      exceed_action  = "deny(429)"
      enforce_on_key = "IP"
      rate_limit_threshold {
        count        = 2000
        interval_sec = 300
      }
    }
    description = "Per-IP rate limit"
  }

  rule {
    action   = "allow"
    priority = 2147483647
    match {
      versioned_expr = "SRC_IPS_V1"
      config {
        src_ip_ranges = ["*"]
      }
    }
    description = "Default allow"
  }
}

# --------------------------------------------------------------------------- logging

resource "google_project_iam_audit_config" "all" {
  project = var.project_id
  service = "allServices"
  audit_log_config {
    log_type = "ADMIN_READ"
  }
  audit_log_config {
    log_type = "DATA_READ"
  }
  audit_log_config {
    log_type = "DATA_WRITE"
  }
}

resource "google_kms_crypto_key_iam_member" "logs" {
  crypto_key_id = google_kms_crypto_key.this["logs"].id
  role          = "roles/cloudkms.cryptoKeyEncrypterDecrypter"
  member        = "serviceAccount:${local.logs_agent}"
}

resource "google_logging_project_bucket_config" "audit" {
  project        = var.project_id
  location       = var.region
  bucket_id      = "${var.name}-audit"
  retention_days = 365
  locked         = true
  cmek_settings {
    kms_key_name = google_kms_crypto_key.this["logs"].id
  }
  depends_on = [google_kms_crypto_key_iam_member.logs]
}

resource "google_logging_project_sink" "audit" {
  project                = var.project_id
  name                   = "${var.name}-audit"
  destination            = "logging.googleapis.com/${google_logging_project_bucket_config.audit.id}"
  filter                 = "logName:\"cloudaudit.googleapis.com\" OR resource.type=\"k8s_cluster\" OR resource.type=\"gce_subnetwork\""
  unique_writer_identity = true
}

# --------------------------------------------------------------------------- organization policy guardrails

resource "google_org_policy_policy" "boolean" {
  for_each = toset([
    "storage.uniformBucketLevelAccess",
    "iam.disableServiceAccountKeyCreation",
    "compute.requireOsLogin",
    "compute.skipDefaultNetworkCreation",
    "sql.restrictPublicIp",
  ])
  name   = "projects/${var.project_id}/policies/${each.value}"
  parent = "projects/${var.project_id}"
  spec {
    rules {
      enforce = "TRUE"
    }
  }
}

resource "google_org_policy_policy" "no_external_ip" {
  name   = "projects/${var.project_id}/policies/compute.vmExternalIpAccess"
  parent = "projects/${var.project_id}"
  spec {
    rules {
      deny_all = "TRUE"
    }
  }
}

output "cluster_name" {
  value = google_container_cluster.edge.name
}

output "security_policy" {
  value = google_compute_security_policy.edge.name
}
