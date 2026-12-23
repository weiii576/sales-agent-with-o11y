output "url" {
  value = "https://${local.site_domain}"
}

output "cluster" {
  value = aws_ecs_cluster.main.name
}

output "services" {
  value = [for service in aws_ecs_service.process : service.name]
}

output "ops_task_definition" {
  value = aws_ecs_task_definition.process["ops"].family
}

output "db_dump_task_definition" {
  value = aws_ecs_task_definition.database["db-dump"].family
}

output "db_restore_task_definition" {
  value = aws_ecs_task_definition.database["db-restore"].family
}

output "task_network_configuration" {
  value = jsonencode({
    awsvpcConfiguration = {
      subnets        = aws_subnet.private[*].id
      securityGroups = [aws_security_group.this["jobs"].id]
      assignPublicIp = "DISABLED"
    }
  })
}

output "ops_log_group" {
  value = data.aws_cloudwatch_log_group.process["ops"].name
}

output "dump_bucket" {
  value = data.aws_s3_bucket.dumps.bucket
}

output "dump_key" {
  value = module.naming.dump_key
}
