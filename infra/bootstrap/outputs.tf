output "state_bucket" {
  value = aws_s3_bucket.private["state"].bucket
}

output "dump_bucket" {
  value = aws_s3_bucket.private["dumps"].bucket
}

output "registry" {
  value = module.naming.registry
}

output "repositories" {
  value = { for image, repository in aws_ecr_repository.image : image => repository.repository_url }
}

output "secret_parameters" {
  value = module.naming.secret_parameters
}

output "deploy_role_arn" {
  value = aws_iam_role.deploy.arn
}

output "certificate_arn" {
  value = aws_acm_certificate_validation.site.certificate_arn
}

output "log_groups" {
  value = { for process, group in aws_cloudwatch_log_group.process : process => group.name }
}
