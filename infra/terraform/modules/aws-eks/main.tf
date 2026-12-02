# EKS with two node groups: general workloads in the app subnets, and a tainted PCI node group in
# the PCI subnets that only the connector gateway and the vault tolerate. Secrets are envelope
# encrypted with KMS, every control plane log type is on, the API endpoint is private, access is
# through EKS access entries, and pods get AWS credentials through Pod Identity.

terraform {
  required_providers {
    aws = { source = "hashicorp/aws", version = ">= 6.0, < 7.0" }
  }
}

variable "name" {
  type = string
}

variable "kubernetes_version" {
  type    = string
  default = "1.34"
}

variable "vpc_id" {
  type = string
}

variable "app_subnet_ids" {
  type = list(string)
}

variable "pci_subnet_ids" {
  type = list(string)
}

variable "admin_role_arns" {
  type        = list(string)
  description = "IAM roles (SSO permission sets) granted cluster admin through access entries."
  default     = []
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

data "aws_partition" "this" {}

locals {
  partition = data.aws_partition.this.partition
}

resource "aws_cloudwatch_log_group" "cluster" {
  name              = "/aws/eks/${var.name}/cluster"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arns["logs"]
  tags              = merge(var.tags, var.ctrl.audit_logging, var.ctrl.log_retention, var.ctrl.encryption_at_rest)
}

data "aws_iam_policy_document" "cluster_assume" {
  statement {
    actions = ["sts:AssumeRole", "sts:TagSession"]
    principals {
      type        = "Service"
      identifiers = ["eks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "cluster" {
  name               = "${var.name}-eks-cluster"
  assume_role_policy = data.aws_iam_policy_document.cluster_assume.json
  tags               = merge(var.tags, var.ctrl.access_control)
}

# AmazonEKSVPCResourceController lets the control plane attach trunk and branch network
# interfaces, which give pods their own security groups (SecurityGroupPolicy).
resource "aws_iam_role_policy_attachment" "cluster" {
  for_each   = toset(["AmazonEKSClusterPolicy", "AmazonEKSVPCResourceController"])
  role       = aws_iam_role.cluster.name
  policy_arn = "arn:${local.partition}:iam::aws:policy/${each.value}"
}

moved {
  from = aws_iam_role_policy_attachment.cluster
  to   = aws_iam_role_policy_attachment.cluster["AmazonEKSClusterPolicy"]
}

resource "aws_eks_cluster" "this" {
  name     = var.name
  version  = var.kubernetes_version
  role_arn = aws_iam_role.cluster.arn

  vpc_config {
    subnet_ids              = concat(var.app_subnet_ids, var.pci_subnet_ids)
    endpoint_private_access = true
    endpoint_public_access  = false
  }

  access_config {
    authentication_mode                         = "API"
    bootstrap_cluster_creator_admin_permissions = false
  }

  encryption_config {
    resources = ["secrets"]
    provider {
      key_arn = var.kms_key_arns["data"]
    }
  }

  enabled_cluster_log_types = ["api", "audit", "authenticator", "controllerManager", "scheduler"]

  tags       = merge(var.tags, var.ctrl.access_control, var.ctrl.audit_logging, var.ctrl.encryption_at_rest, var.ctrl.availability_redundancy)
  depends_on = [aws_cloudwatch_log_group.cluster, aws_iam_role_policy_attachment.cluster]
}

resource "aws_eks_access_entry" "admin" {
  for_each      = toset(var.admin_role_arns)
  cluster_name  = aws_eks_cluster.this.name
  principal_arn = each.value
  tags          = merge(var.tags, var.ctrl.access_control, var.ctrl.authentication)
}

resource "aws_eks_access_policy_association" "admin" {
  for_each      = toset(var.admin_role_arns)
  cluster_name  = aws_eks_cluster.this.name
  principal_arn = each.value
  policy_arn    = "arn:${local.partition}:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"
  access_scope {
    type = "cluster"
  }
  depends_on = [aws_eks_access_entry.admin]
}

# The VPC CNI enforces NetworkPolicy and gives pods named by a SecurityGroupPolicy a branch network
# interface with their own security groups. Standard mode applies the node's and the pod's groups
# together, which keeps NetworkPolicy in force for those pods.
locals {
  addon_configuration = {
    vpc-cni = jsonencode({
      enableNetworkPolicy = "true"
      env = {
        ENABLE_POD_ENI                    = "true"
        POD_SECURITY_GROUP_ENFORCING_MODE = "standard"
      }
      # Kubelet's TCP probes reach pods on branch network interfaces.
      init = {
        env = {
          DISABLE_TCP_EARLY_DEMUX = "true"
        }
      }
    })
  }
}

resource "aws_eks_addon" "this" {
  for_each             = toset(["vpc-cni", "coredns", "kube-proxy", "eks-pod-identity-agent", "aws-ebs-csi-driver"])
  cluster_name         = aws_eks_cluster.this.name
  addon_name           = each.value
  configuration_values = lookup(local.addon_configuration, each.value, null)
  tags                 = merge(var.tags, var.ctrl.vulnerability_management, each.value == "vpc-cni" ? var.ctrl.network_segmentation : {})
}

# --------------------------------------------------------------------------- nodes

data "aws_iam_policy_document" "node_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "node" {
  name               = "${var.name}-eks-node"
  assume_role_policy = data.aws_iam_policy_document.node_assume.json
  tags               = merge(var.tags, var.ctrl.access_control)
}

resource "aws_iam_role_policy_attachment" "node" {
  for_each   = toset(["AmazonEKSWorkerNodePolicy", "AmazonEKS_CNI_Policy", "AmazonEC2ContainerRegistryReadOnly", "AmazonSSMManagedInstanceCore"])
  role       = aws_iam_role.node.name
  policy_arn = "arn:${local.partition}:iam::aws:policy/${each.value}"
}

# IMDSv2 only, encrypted root volumes, no SSH.
resource "aws_launch_template" "node" {
  for_each = toset(["general", "pci"])
  name     = "${var.name}-${each.value}"

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
      volume_size           = 50
      volume_type           = "gp3"
      encrypted             = true
      kms_key_id            = var.kms_key_arns[each.value == "pci" ? "pci" : "data"]
      delete_on_termination = true
    }
  }

  tag_specifications {
    resource_type = "instance"
    tags          = merge(var.tags, var.ctrl.time_synchronization, { "node-pool" = each.value })
  }

  tags = merge(var.tags, var.ctrl.encryption_at_rest, var.ctrl.configuration_monitoring)
}

resource "aws_eks_node_group" "general" {
  cluster_name    = aws_eks_cluster.this.name
  node_group_name = "general"
  node_role_arn   = aws_iam_role.node.arn
  subnet_ids      = var.app_subnet_ids
  ami_type        = "BOTTLEROCKET_x86_64"
  instance_types  = ["m7i.large"]

  scaling_config {
    min_size     = 3
    desired_size = 3
    max_size     = 12
  }

  launch_template {
    id      = aws_launch_template.node["general"].id
    version = aws_launch_template.node["general"].latest_version
  }

  update_config {
    max_unavailable = 1
  }

  labels = { "node-pool" = "general" }
  tags   = merge(var.tags, var.ctrl.availability_redundancy, var.ctrl.vulnerability_management)

  depends_on = [aws_iam_role_policy_attachment.node]
}

resource "aws_eks_node_group" "pci" {
  cluster_name    = aws_eks_cluster.this.name
  node_group_name = "pci"
  node_role_arn   = aws_iam_role.node.arn
  subnet_ids      = var.pci_subnet_ids
  ami_type        = "BOTTLEROCKET_x86_64"
  instance_types  = ["m7i.large"]

  scaling_config {
    min_size     = 3
    desired_size = 3
    max_size     = 6
  }

  launch_template {
    id      = aws_launch_template.node["pci"].id
    version = aws_launch_template.node["pci"].latest_version
  }

  update_config {
    max_unavailable = 1
  }

  labels = { "node-pool" = "pci", "pci-zone" = "true" }

  # Only workloads that tolerate this taint (connector gateway, vault) can run in the PCI zone.
  taint {
    key    = "pci-zone"
    value  = "true"
    effect = "NO_SCHEDULE"
  }

  tags = merge(var.tags, var.ctrl.network_segmentation, var.ctrl.availability_redundancy)

  depends_on = [aws_iam_role_policy_attachment.node]
}

output "cluster_name" {
  value = aws_eks_cluster.this.name
}

output "cluster_security_group_id" {
  value = aws_eks_cluster.this.vpc_config[0].cluster_security_group_id
}

output "oidc_issuer" {
  value = aws_eks_cluster.this.identity[0].oidc[0].issuer
}
