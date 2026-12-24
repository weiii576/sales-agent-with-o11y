output "url" {
  value = "https://${local.site_domain}"
}

output "cluster" {
  value = aws_ecs_cluster.main.name
}

output "services" {
  value = [for service in aws_ecs_service.process : service.name]
}

output "dump_bucket" {
  value = data.aws_s3_bucket.dumps.bucket
}

output "dump_key" {
  value = module.naming.dump_key
}
