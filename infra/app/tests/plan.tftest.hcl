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
