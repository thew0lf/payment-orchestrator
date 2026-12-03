# Amazon Bedrock for the assistant service (ADR 13): a guardrail that blocks card and bank data
# and denies payment decisions, account-wide model invocation logging into an encrypted log group,
# and a pod role that may converse only with the listed models and only through that guardrail.

terraform {
  required_providers {
    aws = { source = "hashicorp/aws", version = ">= 6.0, < 7.0" }
  }
}

variable "name" {
  type = string
}

variable "cluster_name" {
  type = string
}

variable "namespace" {
  type    = string
  default = "payorch"
}

variable "chat_model_arns" {
  type        = list(string)
  description = "Foundation model or inference profile ARNs the assistant converses with."
}

variable "embedding_model_arns" {
  type        = list(string)
  description = "Embedding model ARNs used to index and search the knowledge corpus."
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

data "aws_caller_identity" "this" {}

# --------------------------------------------------------------------------- guardrail

resource "aws_bedrock_guardrail" "assistant" {
  name                      = "${var.name}-assistant"
  description               = "Card and bank data never pass; the assistant does not decide payments or move money."
  kms_key_arn               = var.kms_key_arns["data"]
  blocked_input_messaging   = "This request includes data the assistant cannot accept."
  blocked_outputs_messaging = "The answer was blocked by the content guardrail."
  tags                      = merge(var.tags, var.ctrl.data_protection_discovery, var.ctrl.access_control)

  sensitive_information_policy_config {
    dynamic "pii_entities_config" {
      for_each = ["CREDIT_DEBIT_CARD_NUMBER", "CREDIT_DEBIT_CARD_CVV", "CREDIT_DEBIT_CARD_EXPIRY", "US_BANK_ACCOUNT_NUMBER", "US_BANK_ROUTING_NUMBER", "INTERNATIONAL_BANK_ACCOUNT_NUMBER", "PIN", "PASSWORD", "AWS_ACCESS_KEY", "AWS_SECRET_KEY"]
      content {
        type   = pii_entities_config.value
        action = "BLOCK"
      }
    }
  }

  topic_policy_config {
    topics_config {
      name       = "payment-decisions"
      type       = "DENY"
      definition = "Approving, declining, capturing, refunding or voiding a payment, or moving or paying out money, as an action taken by the assistant."
      examples   = ["Approve this payment now.", "Refund the customer and close the case.", "Send the payout immediately."]
    }
  }

  content_policy_config {
    dynamic "filters_config" {
      for_each = ["HATE", "INSULTS", "SEXUAL", "VIOLENCE", "MISCONDUCT"]
      content {
        type            = filters_config.value
        input_strength  = "HIGH"
        output_strength = "HIGH"
      }
    }
    filters_config {
      type            = "PROMPT_ATTACK"
      input_strength  = "HIGH"
      output_strength = "NONE"
    }
  }
}

resource "aws_bedrock_guardrail_version" "assistant" {
  guardrail_arn = aws_bedrock_guardrail.assistant.guardrail_arn
  description   = "Released with the assistant service"
}

# --------------------------------------------------------------------------- invocation logging

resource "aws_cloudwatch_log_group" "invocations" {
  name              = "/payorch/${var.name}/bedrock-invocations"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arns["logs"]
  tags              = merge(var.tags, var.ctrl.audit_logging, var.ctrl.log_retention)
}

data "aws_iam_policy_document" "bedrock_logs_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["bedrock.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.this.account_id]
    }
  }
}

resource "aws_iam_role" "bedrock_logs" {
  name               = "${var.name}-bedrock-invocation-logs"
  assume_role_policy = data.aws_iam_policy_document.bedrock_logs_assume.json
  tags               = merge(var.tags, var.ctrl.audit_logging)
}

data "aws_iam_policy_document" "bedrock_logs" {
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.invocations.arn}:*"]
  }
}

resource "aws_iam_role_policy" "bedrock_logs" {
  name   = "invocation-logs"
  role   = aws_iam_role.bedrock_logs.id
  policy = data.aws_iam_policy_document.bedrock_logs.json
}

resource "aws_bedrock_model_invocation_logging_configuration" "this" {
  logging_config {
    text_data_delivery_enabled      = true
    embedding_data_delivery_enabled = false
    image_data_delivery_enabled     = false
    cloudwatch_config {
      log_group_name = aws_cloudwatch_log_group.invocations.name
      role_arn       = aws_iam_role.bedrock_logs.arn
    }
  }
}

# --------------------------------------------------------------------------- assistant pod role

data "aws_iam_policy_document" "pod_assume" {
  statement {
    actions = ["sts:AssumeRole", "sts:TagSession"]
    principals {
      type        = "Service"
      identifiers = ["pods.eks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "assistant" {
  name               = "${var.name}-assistant"
  assume_role_policy = data.aws_iam_policy_document.pod_assume.json
  tags               = merge(var.tags, var.ctrl.access_control)
}

data "aws_iam_policy_document" "assistant" {
  statement {
    sid       = "ConverseOnlyThroughTheGuardrail"
    actions   = ["bedrock:InvokeModel", "bedrock:Converse"]
    resources = var.chat_model_arns
    condition {
      test     = "StringEquals"
      variable = "bedrock:GuardrailIdentifier"
      values   = ["${aws_bedrock_guardrail.assistant.guardrail_arn}:${aws_bedrock_guardrail_version.assistant.version}"]
    }
  }
  statement {
    sid       = "Embeddings"
    actions   = ["bedrock:InvokeModel"]
    resources = var.embedding_model_arns
  }
  statement {
    sid       = "ApplyTheGuardrail"
    actions   = ["bedrock:ApplyGuardrail"]
    resources = [aws_bedrock_guardrail.assistant.guardrail_arn]
  }
}

resource "aws_iam_role_policy" "assistant" {
  name   = "bedrock"
  role   = aws_iam_role.assistant.id
  policy = data.aws_iam_policy_document.assistant.json
}

resource "aws_eks_pod_identity_association" "assistant" {
  cluster_name    = var.cluster_name
  namespace       = var.namespace
  service_account = "assistant"
  role_arn        = aws_iam_role.assistant.arn
  tags            = merge(var.tags, var.ctrl.access_control)
}

output "guardrail_id" {
  value = aws_bedrock_guardrail.assistant.guardrail_id
}

output "guardrail_version" {
  value = aws_bedrock_guardrail_version.assistant.version
}

output "assistant_role_arn" {
  value = aws_iam_role.assistant.arn
}
