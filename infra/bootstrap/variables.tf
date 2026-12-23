variable "aws_account_id" {
  type        = string
  description = "The only AWS account this stack may be applied to."

  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "aws_account_id must be a 12 digit account id."
  }
}

variable "region" {
  type    = string
  default = "us-east-1"
}

variable "project" {
  type    = string
  default = "sales-agent"
}

variable "environment" {
  type    = string
  default = "dev"
}

variable "domain_name" {
  type        = string
  default     = "weiii576.com"
  description = "The public hosted zone that already exists in Route 53."
}

variable "site_subdomain" {
  type    = string
  default = "sales"
}

variable "github_repository" {
  type        = string
  default     = "weiii576/sales-agent-with-o11y"
  description = "The only repository whose main branch may assume the deploy role."
}

variable "log_retention_days" {
  type    = number
  default = 14
}
