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
  description = "Where the fix loop opens pull requests and issues."
}

variable "vpc_cidr" {
  type    = string
  default = "10.42.0.0/16"
}

variable "availability_zones" {
  type        = list(string)
  default     = ["us-east-1a", "us-east-1b"]
  description = "Two zones of the region. Each gets one public and one private subnet."

  validation {
    condition     = length(var.availability_zones) == 2
    error_message = "Name exactly two availability zones."
  }
}

variable "image_tag" {
  type        = string
  default     = "live"
  description = "The tag every service runs. A deploy moves this tag and restarts the services."
}

variable "service_desired_count" {
  type        = number
  default     = 1
  description = "Tasks per service. Zero keeps the services off while the database is restored."
}

variable "database_instance_class" {
  type    = string
  default = "db.t4g.micro"
}

variable "langsmith_project" {
  type    = string
  default = "sales-agent-aws"
}

variable "langsmith_endpoint" {
  type    = string
  default = "https://aws.api.smith.langchain.com"
}

variable "public_api_paths" {
  type        = list(string)
  default     = ["/api/chat", "/api/feedback", "/api/escalate"]
  description = "The only paths the load balancer sends to the API service."

  validation {
    condition     = alltrue([for path in var.public_api_paths : can(regex("^/api/[a-z0-9/-]+$", path))])
    error_message = "Every public API path must be an exact path under /api/ with no wildcard, so /internal and /admin can never be forwarded to the API service."
  }
}
