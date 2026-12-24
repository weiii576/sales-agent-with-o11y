override_data {
  target = data.aws_acm_certificate.site
  values = {
    arn = "arn:aws:acm:us-east-1:000000000000:certificate/00000000-0000-0000-0000-000000000000"
  }
}

override_data {
  target = data.aws_ecr_repository.image
  values = {
    arn            = "arn:aws:ecr:us-east-1:000000000000:repository/sales-agent/stub"
    repository_url = "000000000000.dkr.ecr.us-east-1.amazonaws.com/sales-agent/stub"
  }
}

override_data {
  target = data.aws_cloudwatch_log_group.process
  values = {
    arn  = "arn:aws:logs:us-east-1:000000000000:log-group:/sales-agent/dev/stub"
    name = "/sales-agent/dev/stub"
  }
}

override_data {
  target = data.aws_s3_bucket.dumps
  values = {
    arn    = "arn:aws:s3:::sales-agent-db-dumps-stub"
    bucket = "sales-agent-db-dumps-stub"
  }
}

run "only_the_load_balancer_faces_the_internet" {
  command = plan

  assert {
    condition     = aws_db_instance.main.publicly_accessible == false
    error_message = "The database must not be publicly accessible."
  }

  assert {
    condition     = aws_db_instance.main.storage_encrypted
    error_message = "The database storage must be encrypted."
  }

  assert {
    condition     = alltrue([for service in aws_ecs_service.process : service.network_configuration[0].assign_public_ip == false])
    error_message = "No task may have a public address."
  }

  assert {
    condition     = toset([for rule in aws_vpc_security_group_ingress_rule.internet_to_load_balancer : rule.from_port]) == toset([80, 443])
    error_message = "The internet may reach the load balancer on ports 80 and 443 only."
  }

  assert {
    condition     = alltrue([for rule in aws_vpc_security_group_ingress_rule.private_flow : rule.cidr_ipv4 == null])
    error_message = "Every other ingress rule must name a security group, not an address range."
  }
}

run "the_internet_reaches_the_api_only_on_the_chat_routes" {
  command = plan

  assert {
    condition     = toset(flatten([for condition in aws_lb_listener_rule.public_api.condition : [for pattern in condition.path_pattern : pattern.values]])) == toset(["/api/chat", "/api/feedback", "/api/escalate"])
    error_message = "Only the three chat routes may be forwarded to the API service."
  }

  assert {
    condition     = aws_lb_listener.https.default_action[0].type == "forward"
    error_message = "Every other HTTPS request must go to the default target, the web service."
  }

  assert {
    condition     = aws_lb_listener.http.default_action[0].redirect[0].protocol == "HTTPS"
    error_message = "HTTP must redirect to HTTPS."
  }
}

run "internal_and_admin_paths_never_reach_the_api_service" {
  command = plan

  assert {
    condition     = alltrue([for pattern in flatten([for condition in aws_lb_listener_rule.public_api.condition : [for path in condition.path_pattern : path.values]]) : !startswith(pattern, "/internal") && !startswith(pattern, "/admin") && !strcontains(pattern, "*") && !strcontains(pattern, "?")])
    error_message = "The rule that forwards to the API service must name exact paths, none under /internal or /admin."
  }

  assert {
    condition     = toset(flatten([for condition in aws_lb_listener_rule.public_api.condition : [for method in condition.http_request_method : method.values]])) == toset(["POST"])
    error_message = "The API service takes POST requests only from the internet."
  }

  assert {
    condition     = toset(flatten([for condition in aws_lb_listener_rule.internal_paths_stay_private.condition : [for path in condition.path_pattern : path.values]])) == toset(["/internal", "/internal/*"])
    error_message = "The load balancer must answer every path under /internal itself."
  }

  assert {
    condition     = aws_lb_listener_rule.internal_paths_stay_private.action[0].type == "fixed-response" && aws_lb_listener_rule.internal_paths_stay_private.action[0].fixed_response[0].status_code == "404"
    error_message = "A request for /internal from the internet must get a 404 from the load balancer, not from a service."
  }

  assert {
    condition     = aws_lb_listener_rule.internal_paths_stay_private.priority < aws_lb_listener_rule.public_api.priority
    error_message = "The /internal refusal must be evaluated before any forwarding rule."
  }

  assert {
    condition     = local.private_flows.web_to_api == { from = "web", to = "api", port = local.ports.api }
    error_message = "The web tasks must be able to call the API tasks directly inside the VPC."
  }
}

run "a_wildcard_can_not_be_made_a_public_api_path" {
  command = plan

  variables {
    public_api_paths = ["/api/chat", "/api/*"]
  }

  expect_failures = [var.public_api_paths]
}

run "an_internal_path_can_not_be_made_a_public_api_path" {
  command = plan

  variables {
    public_api_paths = ["/api/chat", "/internal/admin/cases"]
  }

  expect_failures = [var.public_api_paths]
}

run "each_process_gets_only_the_secrets_it_uses" {
  command = plan

  assert {
    condition     = toset(local.process_secrets.web) == toset(["ADMIN_GITHUB_USERS", "ADMIN_SERVICE_TOKEN", "AUTH_GITHUB_ID", "AUTH_GITHUB_SECRET", "AUTH_SECRET"])
    error_message = "The web tasks get the sign-in settings and the service credential, and no model, tracing, GitHub, or database secret."
  }

  assert {
    condition     = [for process, names in local.process_secrets : process if contains(names, "ADMIN_SERVICE_TOKEN")] == ["api", "web"]
    error_message = "Only the web and API tasks may hold the admin service credential."
  }

  assert {
    condition     = [for process, names in local.process_secrets : process if length(setintersection(names, ["AUTH_SECRET", "AUTH_GITHUB_ID", "AUTH_GITHUB_SECRET", "ADMIN_GITHUB_USERS"])) > 0] == ["web"]
    error_message = "Only the web tasks may hold the sign-in settings."
  }

  assert {
    condition     = alltrue([for names in values(local.process_secrets) : alltrue([for name in names : contains(keys(local.secret_arns), name)])])
    error_message = "Every secret a process asks for must be a parameter this project defines."
  }

  assert {
    condition     = local.processes.web.environment.AUTH_URL == "https://sales.weiii576.com"
    error_message = "Auth.js must build the OAuth callback from the public site address."
  }

  assert {
    condition     = startswith(local.processes.web.environment.API_ORIGIN, "http://api.") && endswith(local.processes.web.environment.API_ORIGIN, ".internal:8000")
    error_message = "The web tasks must call the API through its private name, never through the public address."
  }

  assert {
    condition     = alltrue([for parameter in aws_ssm_parameter.generated : parameter.type == "SecureString"])
    error_message = "Generated secrets must be stored encrypted."
  }
}

run "a_failed_rollout_keeps_the_previous_version_serving" {
  command = plan

  assert {
    condition     = alltrue([for service in aws_ecs_service.process : service.deployment_circuit_breaker[0].enable && service.deployment_circuit_breaker[0].rollback])
    error_message = "Every service must stop a rollout whose tasks do not start and return to the version that ran before."
  }

  assert {
    condition     = alltrue([for service in aws_ecs_service.process : service.deployment_minimum_healthy_percent == 100 && service.deployment_maximum_percent == 200])
    error_message = "A rollout must start the new task before it stops the old one, so one healthy task serves at all times."
  }

  assert {
    condition     = alltrue([for name, service in aws_ecs_service.process : service.health_check_grace_period_seconds == 60 if local.services[name].load_balanced])
    error_message = "A load balanced service must give a new task one minute to start before health checks count against it."
  }

  assert {
    condition     = alltrue([for group in aws_lb_target_group.service : group.health_check[0].matcher == "200" && group.health_check[0].healthy_threshold == 2])
    error_message = "The load balancer must send requests to a new task only after it answered two health checks with 200."
  }

  assert {
    condition     = alltrue([for group in aws_lb_target_group.service : tonumber(group.deregistration_delay) == 30])
    error_message = "An old task must get thirty seconds to finish the answers it is streaming before it is stopped."
  }
}

run "the_deploy_scripts_address_what_this_stack_creates" {
  command = plan

  variables {
    scripts = jsondecode(file("../deploy-names.json"))
  }

  assert {
    condition     = toset(keys(aws_ecs_service.process)) == toset(var.scripts.services)
    error_message = "infra/deploy-names.json must list exactly the services this stack creates."
  }

  assert {
    condition     = aws_ecs_cluster.main.name == var.scripts.cluster
    error_message = "infra/deploy-names.json names another cluster."
  }

  assert {
    condition     = { for task, definition in merge(aws_ecs_task_definition.process, aws_ecs_task_definition.database) : task => definition.family if !contains(var.scripts.services, task) } == var.scripts.task_families
    error_message = "infra/deploy-names.json must list exactly the one-off task definitions this stack creates."
  }

  assert {
    condition     = local.services[var.scripts.service_whose_network_one_off_tasks_share].security_group == "jobs" && !local.services[var.scripts.service_whose_network_one_off_tasks_share].load_balanced
    error_message = "One-off tasks borrow the network of a service. That service must be in the jobs security group, which reaches the database and is reached by nothing."
  }

  assert {
    condition     = output.url == var.scripts.url
    error_message = "The smoke checks must call the address this stack serves."
  }
}
