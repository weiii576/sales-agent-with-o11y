locals {
  postgres_tools_image = "public.ecr.aws/docker/library/postgres:17.12-alpine3.25"
  aws_cli_image        = "public.ecr.aws/aws-cli/aws-cli:2.44.7"
  dump_file            = "/backup/sales.dump"
  dump_url             = "s3://${data.aws_s3_bucket.dumps.bucket}/${module.naming.dump_key}"

  owner_secret_arns = {
    for variable, name in module.naming.secret_parameters :
    variable => "arn:aws:ssm:${var.region}:${var.aws_account_id}:parameter${name}"
  }

  generated_secret_arns = {
    for variable, parameter in aws_ssm_parameter.generated : variable => parameter.arn
  }

  secret_arns = merge(local.owner_secret_arns, local.generated_secret_arns, {
    DATABASE_URL = aws_ssm_parameter.database_url.arn
  })

  process_secrets = {
    web    = ["ADMIN_GITHUB_USERS", "ADMIN_SERVICE_TOKEN", "AUTH_GITHUB_ID", "AUTH_GITHUB_SECRET", "AUTH_SECRET"]
    api    = ["ADMIN_SERVICE_TOKEN", "DATABASE_URL", "DEEPINFRA_API_KEY", "LANGSMITH_API_KEY", "USER_ID_SALT"]
    worker = ["DATABASE_URL", "DEEPINFRA_API_KEY", "LANGSMITH_API_KEY", "GITHUB_TOKEN"]
    ops    = ["DATABASE_URL", "DEEPINFRA_API_KEY", "LANGSMITH_API_KEY", "GITHUB_TOKEN", "USER_ID_SALT"]
  }

  backend_environment = {
    LANGSMITH_ENDPOINT = var.langsmith_endpoint
    LANGSMITH_PROJECT  = var.langsmith_project
    GITHUB_REPOSITORY  = var.github_repository
  }

  processes = {
    web = {
      image  = "web"
      cpu    = 256
      memory = 512
      port   = local.ports.web
      environment = {
        HOSTNAME           = "0.0.0.0"
        API_ORIGIN         = "http://${aws_service_discovery_service.api.name}.${aws_service_discovery_private_dns_namespace.internal.name}:${local.ports.api}"
        AUTH_URL           = "https://${local.site_domain}"
        LANGSMITH_ENDPOINT = var.langsmith_endpoint
      }
    }
    api = {
      image  = "api"
      cpu    = 512
      memory = 1024
      port   = local.ports.api
      environment = merge(local.backend_environment, {
        TRUSTED_PROXIES = join(",", aws_subnet.public[*].cidr_block)
      })
    }
    worker = {
      image       = "worker"
      cpu         = 512
      memory      = 1024
      port        = null
      environment = local.backend_environment
    }
    ops = {
      image       = "api"
      cpu         = 512
      memory      = 1024
      port        = null
      environment = local.backend_environment
    }
  }

  services = {
    web    = { security_group = "web", load_balanced = true, discoverable = false }
    api    = { security_group = "api", load_balanced = true, discoverable = true }
    worker = { security_group = "jobs", load_balanced = false, discoverable = false }
  }

  database_client_environment = [
    { name = "PGHOST", value = aws_db_instance.main.address },
    { name = "PGPORT", value = tostring(local.ports.database) },
    { name = "PGDATABASE", value = local.database_name },
    { name = "PGUSER", value = local.database_user },
    { name = "PGSSLMODE", value = "require" },
  ]

  database_tasks = {
    db-dump = [
      {
        name      = "dump"
        image     = local.postgres_tools_image
        essential = false
        command   = ["pg_dump", "--format=custom", "--no-owner", "--no-privileges", "--file=${local.dump_file}"]
        database  = true
        after     = null
      },
      {
        name      = "upload"
        image     = local.aws_cli_image
        essential = true
        command   = ["s3", "cp", local.dump_file, local.dump_url]
        database  = false
        after     = "dump"
      },
    ]
    db-restore = [
      {
        name      = "download"
        image     = local.aws_cli_image
        essential = false
        command   = ["s3", "cp", local.dump_url, local.dump_file]
        database  = false
        after     = null
      },
      {
        name      = "restore"
        image     = local.postgres_tools_image
        essential = true
        command   = ["pg_restore", "--clean", "--if-exists", "--no-owner", "--no-privileges", "--dbname=${local.database_name}", local.dump_file]
        database  = true
        after     = "download"
      },
    ]
  }
}

resource "aws_ecs_cluster" "main" {
  name = module.naming.cluster

  setting {
    name  = "containerInsights"
    value = "disabled"
  }
}

resource "aws_service_discovery_private_dns_namespace" "internal" {
  name = "${module.naming.prefix}.internal"
  vpc  = aws_vpc.main.id
}

resource "aws_service_discovery_service" "api" {
  name = "api"

  dns_config {
    namespace_id   = aws_service_discovery_private_dns_namespace.internal.id
    routing_policy = "MULTIVALUE"

    dns_records {
      type = "A"
      ttl  = 10
    }
  }
}

resource "aws_ecs_task_definition" "process" {
  for_each                 = local.processes
  family                   = module.naming.task_families[each.key]
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = each.value.cpu
  memory                   = each.value.memory
  execution_role_arn       = aws_iam_role.task_execution.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "ARM64"
  }

  container_definitions = jsonencode([
    {
      name         = each.key
      image        = "${data.aws_ecr_repository.image[each.value.image].repository_url}:${var.image_tag}"
      essential    = true
      portMappings = each.value.port == null ? [] : [{ containerPort = each.value.port, protocol = "tcp" }]
      environment  = [for name, value in each.value.environment : { name = name, value = value }]
      secrets      = [for name in local.process_secrets[each.key] : { name = name, valueFrom = local.secret_arns[name] }]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = data.aws_cloudwatch_log_group.process[each.key].name
          awslogs-region        = var.region
          awslogs-stream-prefix = each.key
        }
      }
    }
  ])
}

resource "aws_ecs_task_definition" "database" {
  for_each                 = local.database_tasks
  family                   = module.naming.task_families[each.key]
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  execution_role_arn       = aws_iam_role.task_execution.arn
  task_role_arn            = aws_iam_role.database_backup.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "ARM64"
  }

  volume {
    name = "backup"
  }

  container_definitions = jsonencode([
    for container in each.value : {
      name        = container.name
      image       = container.image
      essential   = container.essential
      command     = container.command
      environment = container.database ? local.database_client_environment : []
      secrets     = container.database ? [{ name = "PGPASSWORD", valueFrom = aws_ssm_parameter.database_password.arn }] : []
      dependsOn   = container.after == null ? [] : [{ containerName = container.after, condition = "SUCCESS" }]
      mountPoints = [{ sourceVolume = "backup", containerPath = dirname(local.dump_file), readOnly = false }]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = data.aws_cloudwatch_log_group.process["ops"].name
          awslogs-region        = var.region
          awslogs-stream-prefix = each.key
        }
      }
    }
  ])
}

resource "aws_ecs_service" "process" {
  for_each                           = local.services
  name                               = each.key
  cluster                            = aws_ecs_cluster.main.id
  task_definition                    = aws_ecs_task_definition.process[each.key].arn
  desired_count                      = var.service_desired_count
  launch_type                        = "FARGATE"
  platform_version                   = "LATEST"
  health_check_grace_period_seconds  = each.value.load_balanced ? 60 : null
  deployment_minimum_healthy_percent = 100
  deployment_maximum_percent         = 200
  depends_on                         = [aws_lb_listener_rule.public_api, aws_route_table_association.private]

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = aws_subnet.private[*].id
    security_groups  = [aws_security_group.this[each.value.security_group].id]
    assign_public_ip = false
  }

  dynamic "load_balancer" {
    for_each = each.value.load_balanced ? [each.key] : []

    content {
      target_group_arn = aws_lb_target_group.service[load_balancer.value].arn
      container_name   = load_balancer.value
      container_port   = local.processes[load_balancer.value].port
    }
  }

  dynamic "service_registries" {
    for_each = each.value.discoverable ? [aws_service_discovery_service.api.arn] : []

    content {
      registry_arn = service_registries.value
    }
  }
}
