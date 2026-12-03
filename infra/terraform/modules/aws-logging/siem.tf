# The SIEM: an OpenSearch domain in the data subnets, reachable only from inside the VPC, encrypted
# with the logs key, with fine-grained access through IAM and its own audit logs. Security Analytics
# runs the Sigma rules in infra/detections (installed by infra/detections/load.py) over the audit
# log group and Security Lake.

variable "vpc_id" {
  type = string
}

variable "siem_subnet_ids" {
  type        = list(string)
  description = "Three data subnets, one per availability zone."
}

variable "siem_client_cidrs" {
  type        = list(string)
  description = "CIDRs allowed to reach the domain over HTTPS (the app subnets)."
}

variable "siem_admin_role_arn" {
  type        = string
  description = "IAM role mapped to the domain's security admin; every other identity is mapped by role."
}

variable "siem_instance_type" {
  type    = string
  default = "r7g.large.search"
}

resource "aws_security_group" "siem" {
  name        = "${var.name}-siem"
  description = "OpenSearch: HTTPS from the app subnets only"
  vpc_id      = var.vpc_id
  tags        = merge(var.tags, var.ctrl.network_segmentation)

  ingress {
    description = "HTTPS from the app subnets"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = var.siem_client_cidrs
  }
}

resource "aws_cloudwatch_log_group" "siem" {
  for_each          = toset(["audit", "application", "index-slow", "search-slow"])
  name              = "/payorch/${var.name}/siem/${each.key}"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arns["logs"]
  tags              = merge(var.tags, var.ctrl.audit_logging, var.ctrl.log_retention)
}

data "aws_iam_policy_document" "siem_logs" {
  statement {
    actions   = ["logs:PutLogEvents", "logs:CreateLogStream"]
    resources = [for g in aws_cloudwatch_log_group.siem : "${g.arn}:*"]
    principals {
      type        = "Service"
      identifiers = ["es.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account]
    }
  }
}

resource "aws_cloudwatch_log_resource_policy" "siem" {
  policy_name     = "${var.name}-siem"
  policy_document = data.aws_iam_policy_document.siem_logs.json
}

resource "aws_opensearch_domain" "siem" {
  domain_name    = "${var.name}-siem"
  engine_version = "OpenSearch_2.19"
  tags           = merge(var.tags, var.ctrl.log_review, var.ctrl.intrusion_detection, var.ctrl.encryption_at_rest, var.ctrl.encryption_in_transit, var.ctrl.access_control)

  cluster_config {
    instance_type            = var.siem_instance_type
    instance_count           = 3
    zone_awareness_enabled   = true
    dedicated_master_enabled = true
    dedicated_master_type    = "m7g.large.search"
    dedicated_master_count   = 3
    zone_awareness_config {
      availability_zone_count = 3
    }
  }

  ebs_options {
    ebs_enabled = true
    volume_type = "gp3"
    volume_size = 200
  }

  vpc_options {
    subnet_ids         = var.siem_subnet_ids
    security_group_ids = [aws_security_group.siem.id]
  }

  encrypt_at_rest {
    enabled    = true
    kms_key_id = var.kms_key_arns["logs"]
  }

  node_to_node_encryption {
    enabled = true
  }

  domain_endpoint_options {
    enforce_https       = true
    tls_security_policy = "Policy-Min-TLS-1-2-PFS-2023-10"
  }

  advanced_security_options {
    enabled                        = true
    internal_user_database_enabled = false
    anonymous_auth_enabled         = false
    master_user_options {
      master_user_arn = var.siem_admin_role_arn
    }
  }

  log_publishing_options {
    log_type                 = "AUDIT_LOGS"
    cloudwatch_log_group_arn = aws_cloudwatch_log_group.siem["audit"].arn
    enabled                  = true
  }
  log_publishing_options {
    log_type                 = "ES_APPLICATION_LOGS"
    cloudwatch_log_group_arn = aws_cloudwatch_log_group.siem["application"].arn
    enabled                  = true
  }
  log_publishing_options {
    log_type                 = "INDEX_SLOW_LOGS"
    cloudwatch_log_group_arn = aws_cloudwatch_log_group.siem["index-slow"].arn
    enabled                  = true
  }
  log_publishing_options {
    log_type                 = "SEARCH_SLOW_LOGS"
    cloudwatch_log_group_arn = aws_cloudwatch_log_group.siem["search-slow"].arn
    enabled                  = true
  }

  depends_on = [aws_cloudwatch_log_resource_policy.siem]
}

data "aws_iam_policy_document" "siem_access" {
  # Fine-grained access control decides what each mapped role may do; the resource policy only
  # admits identities from this account.
  statement {
    actions   = ["es:ESHttp*"]
    resources = ["${aws_opensearch_domain.siem.arn}/*"]
    principals {
      type        = "AWS"
      identifiers = ["arn:${local.partition}:iam::${local.account}:root"]
    }
  }
}

resource "aws_opensearch_domain_policy" "siem" {
  domain_name     = aws_opensearch_domain.siem.domain_name
  access_policies = data.aws_iam_policy_document.siem_access.json
}

output "siem_endpoint" {
  value = aws_opensearch_domain.siem.endpoint
}
