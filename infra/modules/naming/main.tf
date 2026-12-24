variable "project" {
  type = string
}

variable "environment" {
  type = string
}

variable "account_id" {
  type = string
}

variable "region" {
  type = string
}

locals {
  prefix         = "${var.project}-${var.environment}"
  parameter_path = "/${var.project}/${var.environment}"
  arn_prefix     = "arn:aws"
  images         = ["web", "api", "worker"]
  services       = ["web", "api", "worker"]
  one_off_tasks  = ["ops", "db-dump", "db-restore"]
  log_processes  = ["web", "api", "worker", "ops"]
  secret_parameter_names = {
    DEEPINFRA_API_KEY  = "deepinfra-api-key"
    LANGSMITH_API_KEY  = "langsmith-api-key"
    GITHUB_TOKEN       = "github-token"
    USER_ID_SALT       = "user-id-salt"
    AUTH_GITHUB_ID     = "github-oauth-client-id"
    AUTH_GITHUB_SECRET = "github-oauth-client-secret"
    ADMIN_GITHUB_USERS = "admin-github-users"
  }
  generated_secret_parameter_names = {
    AUTH_SECRET         = "auth-secret"
    ADMIN_SERVICE_TOKEN = "admin-service-token"
  }
}

output "prefix" {
  value = local.prefix
}

output "parameter_path" {
  value = local.parameter_path
}

output "parameter_arn_prefix" {
  value = "${local.arn_prefix}:ssm:${var.region}:${var.account_id}:parameter${local.parameter_path}"
}

output "secret_parameters" {
  value = { for variable, name in local.secret_parameter_names : variable => "${local.parameter_path}/${name}" }
}

output "generated_secret_parameters" {
  value = { for variable, name in local.generated_secret_parameter_names : variable => "${local.parameter_path}/${name}" }
}

output "repositories" {
  value = { for image in local.images : image => "${var.project}/${image}" }
}

output "registry" {
  value = "${var.account_id}.dkr.ecr.${var.region}.amazonaws.com"
}

output "log_groups" {
  value = { for process in local.log_processes : process => "${local.parameter_path}/${process}" }
}

output "state_bucket" {
  value = "${var.project}-tfstate-${var.account_id}"
}

output "dump_bucket" {
  value = "${var.project}-db-dumps-${var.account_id}"
}

output "dump_key" {
  value = "dumps/sales.dump"
}

output "cluster" {
  value = local.prefix
}

output "services" {
  value = local.services
}

output "execution_role" {
  value = "${local.prefix}-task-execution"
}

output "task_families" {
  value = { for task in concat(local.services, local.one_off_tasks) : task => "${local.prefix}-${task}" }
}

output "ops_task" {
  value = "ops"
}
