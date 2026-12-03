# Network with a segmented cardholder data environment.
#
# Five tiers per availability zone:
#   public    load balancers and NAT gateways
#   app       EKS general nodes (payments core, router, risk, webhook ingester, dashboard)
#   data      Aurora, ElastiCache, MSK; no route to the internet at all
#   pci       EKS PCI nodes (connector gateway, vault); egress only through Network Firewall
#   firewall  Network Firewall endpoints
#
# PCI egress: pci -> firewall endpoint -> NAT -> internet, with the return path forced back
# through the same firewall endpoint so inspection is symmetric. The firewall allows TLS and HTTP
# only to the processor and provider domains in `pci_egress_domains`; everything else is dropped
# and logged.

terraform {
  required_providers {
    aws = { source = "hashicorp/aws", version = ">= 6.0, < 7.0" }
  }
}

variable "name" {
  type = string
}

variable "cidr" {
  type    = string
  default = "10.40.0.0/16"
}

variable "azs" {
  type        = list(string)
  description = "Exactly three availability zones."
  validation {
    condition     = length(var.azs) == 3
    error_message = "Use three availability zones."
  }
}

variable "pci_egress_domains" {
  type        = list(string)
  description = "Processor and provider API domains the PCI zone may reach, for example \".processor.example\"."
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

data "aws_region" "this" {}

locals {
  # /20 per subnet: 0-2 public, 3-5 app, 6-8 data, 9-11 pci, 12-14 firewall (/28 would do, /20 keeps the math simple)
  tiers = { public = 0, app = 3, data = 6, pci = 9, firewall = 12 }
  subnets = merge([for tier, base in local.tiers : {
    for i, az in var.azs : "${tier}-${i}" => { tier = tier, az = az, index = i, cidr = cidrsubnet(var.cidr, 4, base + i) }
  }]...)
  pci_cidrs = [for k, s in local.subnets : s.cidr if s.tier == "pci"]
  app_cidrs = [for k, s in local.subnets : s.cidr if s.tier == "app"]
  region    = data.aws_region.this.region
}

resource "aws_vpc" "this" {
  cidr_block           = var.cidr
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = merge(var.tags, var.ctrl.network_segmentation, { Name = var.name })
}

# The default security group admits nothing.
resource "aws_default_security_group" "this" {
  vpc_id = aws_vpc.this.id
  tags   = merge(var.tags, var.ctrl.network_segmentation, { Name = "${var.name}-default-deny" })
}

resource "aws_subnet" "this" {
  for_each          = local.subnets
  vpc_id            = aws_vpc.this.id
  cidr_block        = each.value.cidr
  availability_zone = each.value.az
  tags = merge(var.tags, var.ctrl.network_segmentation, var.ctrl.availability_redundancy,
    { Name = "${var.name}-${each.key}", tier = each.value.tier },
    # EKS load balancer discovery
    each.value.tier == "public" ? { "kubernetes.io/role/elb" = "1" } : {},
    each.value.tier == "app" ? { "kubernetes.io/role/internal-elb" = "1" } : {},
  )
}

resource "aws_internet_gateway" "this" {
  vpc_id = aws_vpc.this.id
  tags   = merge(var.tags, var.ctrl.network_segmentation, { Name = var.name })
}

resource "aws_eip" "nat" {
  for_each = toset(["0", "1", "2"])
  domain   = "vpc"
  tags     = merge(var.tags, var.ctrl.availability_redundancy, { Name = "${var.name}-nat-${each.key}" })
}

resource "aws_nat_gateway" "this" {
  for_each      = toset(["0", "1", "2"])
  allocation_id = aws_eip.nat[each.key].id
  subnet_id     = aws_subnet.this["public-${each.key}"].id
  tags          = merge(var.tags, var.ctrl.availability_redundancy, { Name = "${var.name}-nat-${each.key}" })
}

# --------------------------------------------------------------------------- Network Firewall (PCI egress)

resource "aws_networkfirewall_rule_group" "pci_domains" {
  name     = "${var.name}-pci-egress-domains"
  type     = "STATEFUL"
  capacity = 100
  rule_group {
    rules_source {
      rules_source_list {
        generated_rules_type = "ALLOWLIST"
        target_types         = ["TLS_SNI", "HTTP_HOST"]
        targets              = var.pci_egress_domains
      }
    }
    stateful_rule_options {
      rule_order = "STRICT_ORDER"
    }
  }
  encryption_configuration {
    type   = "CUSTOMER_KMS"
    key_id = var.kms_key_arns["pci"]
  }
  tags = merge(var.tags, var.ctrl.egress_control, var.ctrl.network_segmentation)
}

resource "aws_networkfirewall_firewall_policy" "pci" {
  name = "${var.name}-pci-egress"
  firewall_policy {
    stateless_default_actions          = ["aws:forward_to_sfe"]
    stateless_fragment_default_actions = ["aws:forward_to_sfe"]
    stateful_engine_options {
      rule_order = "STRICT_ORDER"
    }
    stateful_default_actions = ["aws:drop_established", "aws:alert_established"]
    stateful_rule_group_reference {
      priority     = 10
      resource_arn = aws_networkfirewall_rule_group.pci_domains.arn
    }
  }
  encryption_configuration {
    type   = "CUSTOMER_KMS"
    key_id = var.kms_key_arns["pci"]
  }
  tags = merge(var.tags, var.ctrl.egress_control, var.ctrl.intrusion_detection)
}

resource "aws_networkfirewall_firewall" "pci" {
  name                = "${var.name}-pci-egress"
  vpc_id              = aws_vpc.this.id
  firewall_policy_arn = aws_networkfirewall_firewall_policy.pci.arn
  delete_protection   = true
  dynamic "subnet_mapping" {
    for_each = [for k, s in local.subnets : aws_subnet.this[k].id if s.tier == "firewall"]
    content {
      subnet_id = subnet_mapping.value
    }
  }
  encryption_configuration {
    type   = "CUSTOMER_KMS"
    key_id = var.kms_key_arns["pci"]
  }
  tags = merge(var.tags, var.ctrl.egress_control, var.ctrl.encryption_at_rest)
}

resource "aws_cloudwatch_log_group" "firewall" {
  for_each          = toset(["alert", "flow"])
  name              = "/${var.name}/network-firewall/${each.key}"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arns["logs"]
  tags              = merge(var.tags, var.ctrl.audit_logging, var.ctrl.intrusion_detection, var.ctrl.encryption_at_rest)
}

resource "aws_networkfirewall_logging_configuration" "pci" {
  firewall_arn = aws_networkfirewall_firewall.pci.arn
  logging_configuration {
    log_destination_config {
      log_type             = "ALERT"
      log_destination_type = "CloudWatchLogs"
      log_destination      = { logGroup = aws_cloudwatch_log_group.firewall["alert"].name }
    }
    log_destination_config {
      log_type             = "FLOW"
      log_destination_type = "CloudWatchLogs"
      log_destination      = { logGroup = aws_cloudwatch_log_group.firewall["flow"].name }
    }
  }
}

locals {
  # Firewall endpoint id per availability zone.
  fw_endpoints = { for s in tolist(aws_networkfirewall_firewall.pci.firewall_status[0].sync_states) : s.availability_zone => s.attachment[0].endpoint_id }
}

# --------------------------------------------------------------------------- routes

resource "aws_route_table" "public" {
  for_each = toset(["0", "1", "2"])
  vpc_id   = aws_vpc.this.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.this.id
  }
  # Return traffic to the PCI subnet in this AZ goes back through the firewall.
  route {
    cidr_block      = local.subnets["pci-${each.key}"].cidr
    vpc_endpoint_id = local.fw_endpoints[var.azs[tonumber(each.key)]]
  }
  tags = merge(var.tags, var.ctrl.network_segmentation, { Name = "${var.name}-public-${each.key}" })
}

resource "aws_route_table" "app" {
  for_each = toset(["0", "1", "2"])
  vpc_id   = aws_vpc.this.id
  route {
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.this[each.key].id
  }
  tags = merge(var.tags, var.ctrl.network_segmentation, { Name = "${var.name}-app-${each.key}" })
}

# Data subnets: local routes only.
resource "aws_route_table" "data" {
  vpc_id = aws_vpc.this.id
  tags   = merge(var.tags, var.ctrl.network_segmentation, { Name = "${var.name}-data" })
}

resource "aws_route_table" "pci" {
  for_each = toset(["0", "1", "2"])
  vpc_id   = aws_vpc.this.id
  route {
    cidr_block      = "0.0.0.0/0"
    vpc_endpoint_id = local.fw_endpoints[var.azs[tonumber(each.key)]]
  }
  tags = merge(var.tags, var.ctrl.network_segmentation, var.ctrl.egress_control, { Name = "${var.name}-pci-${each.key}" })
}

resource "aws_route_table" "firewall" {
  for_each = toset(["0", "1", "2"])
  vpc_id   = aws_vpc.this.id
  route {
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.this[each.key].id
  }
  tags = merge(var.tags, var.ctrl.network_segmentation, { Name = "${var.name}-firewall-${each.key}" })
}

resource "aws_route_table_association" "this" {
  for_each  = local.subnets
  subnet_id = aws_subnet.this[each.key].id
  route_table_id = (
    each.value.tier == "public" ? aws_route_table.public[tostring(each.value.index)].id :
    each.value.tier == "app" ? aws_route_table.app[tostring(each.value.index)].id :
    each.value.tier == "data" ? aws_route_table.data.id :
    each.value.tier == "pci" ? aws_route_table.pci[tostring(each.value.index)].id :
    aws_route_table.firewall[tostring(each.value.index)].id
  )
}

# --------------------------------------------------------------------------- PCI network ACL

resource "aws_network_acl" "pci" {
  vpc_id     = aws_vpc.this.id
  subnet_ids = [for k, s in local.subnets : aws_subnet.this[k].id if s.tier == "pci"]

  # gRPC into the connector gateway from the app tier only.
  dynamic "ingress" {
    for_each = { for i, c in local.app_cidrs : i => c }
    content {
      rule_no    = 100 + ingress.key
      action     = "allow"
      protocol   = "tcp"
      cidr_block = ingress.value
      from_port  = 50063
      to_port    = 50063
    }
  }
  # Traffic between PCI subnets (connector gateway to vault, kubelet, DNS).
  dynamic "ingress" {
    for_each = { for i, c in local.pci_cidrs : i => c }
    content {
      rule_no    = 200 + ingress.key
      action     = "allow"
      protocol   = "-1"
      cidr_block = ingress.value
      from_port  = 0
      to_port    = 0
    }
  }
  # Return traffic for connections the PCI zone opened.
  ingress {
    rule_no    = 300
    action     = "allow"
    protocol   = "tcp"
    cidr_block = "0.0.0.0/0"
    from_port  = 1024
    to_port    = 65535
  }
  # DNS answers from CoreDNS in the app subnets come back over UDP.
  ingress {
    rule_no    = 310
    action     = "allow"
    protocol   = "udp"
    cidr_block = var.cidr
    from_port  = 1024
    to_port    = 65535
  }
  egress {
    rule_no    = 100
    action     = "allow"
    protocol   = "tcp"
    cidr_block = "0.0.0.0/0"
    from_port  = 443
    to_port    = 443
  }
  egress {
    rule_no    = 110
    action     = "allow"
    protocol   = "-1"
    cidr_block = var.cidr
    from_port  = 0
    to_port    = 0
  }
  tags = merge(var.tags, var.ctrl.network_segmentation, { Name = "${var.name}-pci" })
}

# --------------------------------------------------------------------------- flow logs

resource "aws_cloudwatch_log_group" "flow" {
  name              = "/${var.name}/vpc-flow-logs"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arns["logs"]
  tags              = merge(var.tags, var.ctrl.audit_logging, var.ctrl.log_retention, var.ctrl.encryption_at_rest)
}

data "aws_iam_policy_document" "flow_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["vpc-flow-logs.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "flow" {
  name               = "${var.name}-vpc-flow-logs"
  assume_role_policy = data.aws_iam_policy_document.flow_assume.json
  tags               = merge(var.tags, var.ctrl.audit_logging)
}

resource "aws_iam_role_policy" "flow" {
  role = aws_iam_role.flow.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"], Resource = "${aws_cloudwatch_log_group.flow.arn}:*" }]
  })
}

resource "aws_flow_log" "this" {
  vpc_id                   = aws_vpc.this.id
  traffic_type             = "ALL"
  log_destination_type     = "cloud-watch-logs"
  log_destination          = aws_cloudwatch_log_group.flow.arn
  iam_role_arn             = aws_iam_role.flow.arn
  max_aggregation_interval = 60
  tags                     = merge(var.tags, var.ctrl.audit_logging, var.ctrl.network_segmentation)
}

# --------------------------------------------------------------------------- private endpoints

resource "aws_security_group" "endpoints" {
  name        = "${var.name}-vpc-endpoints"
  description = "HTTPS from inside the VPC to AWS service endpoints"
  vpc_id      = aws_vpc.this.id
  ingress {
    description = "HTTPS from the VPC"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = [var.cidr]
  }
  tags = merge(var.tags, var.ctrl.network_segmentation, var.ctrl.encryption_in_transit)
}

resource "aws_vpc_endpoint" "s3" {
  vpc_id            = aws_vpc.this.id
  service_name      = "com.amazonaws.${local.region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = concat([for k, v in aws_route_table.app : v.id], [for k, v in aws_route_table.pci : v.id], [aws_route_table.data.id])
  tags              = merge(var.tags, var.ctrl.network_segmentation, { Name = "${var.name}-s3" })
}

resource "aws_vpc_endpoint" "interface" {
  for_each            = toset(["kms", "secretsmanager", "ecr.api", "ecr.dkr", "sts", "logs", "bedrock-runtime"])
  vpc_id              = aws_vpc.this.id
  service_name        = "com.amazonaws.${local.region}.${each.value}"
  vpc_endpoint_type   = "Interface"
  private_dns_enabled = true
  subnet_ids          = [for k, s in local.subnets : aws_subnet.this[k].id if s.tier == "app"]
  security_group_ids  = [aws_security_group.endpoints.id]
  tags                = merge(var.tags, var.ctrl.network_segmentation, var.ctrl.encryption_in_transit, { Name = "${var.name}-${each.value}" })
}

output "vpc_id" {
  value = aws_vpc.this.id
}

output "cidr" {
  value = var.cidr
}

output "subnet_ids" {
  value = { for tier in keys(local.tiers) : tier => [for k, s in local.subnets : aws_subnet.this[k].id if s.tier == tier] }
}

output "app_cidrs" {
  value = local.app_cidrs
}

output "pci_cidrs" {
  value = local.pci_cidrs
}

output "s3_prefix_list_id" {
  value = aws_vpc_endpoint.s3.prefix_list_id
}
