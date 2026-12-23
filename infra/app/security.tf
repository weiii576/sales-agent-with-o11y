locals {
  ports = {
    web      = 3000
    api      = 8000
    database = 5432
  }

  security_groups = {
    load_balancer = "Internet-facing load balancer"
    web           = "Next.js tasks"
    api           = "FastAPI tasks"
    jobs          = "Worker and one-off tasks"
    database      = "PostgreSQL"
  }

  private_flows = {
    load_balancer_to_web = { from = "load_balancer", to = "web", port = local.ports.web }
    load_balancer_to_api = { from = "load_balancer", to = "api", port = local.ports.api }
    web_to_api           = { from = "web", to = "api", port = local.ports.api }
    api_to_database      = { from = "api", to = "database", port = local.ports.database }
    jobs_to_database     = { from = "jobs", to = "database", port = local.ports.database }
  }

  internet_listener_ports = {
    http  = 80
    https = 443
  }

  groups_calling_the_internet = toset(["web", "api", "jobs"])
}

resource "aws_security_group" "this" {
  for_each    = local.security_groups
  name        = "${module.naming.prefix}-${replace(each.key, "_", "-")}"
  description = each.value
  vpc_id      = aws_vpc.main.id

  tags = {
    Name = "${module.naming.prefix}-${replace(each.key, "_", "-")}"
  }

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_vpc_security_group_egress_rule" "private_flow" {
  for_each                     = local.private_flows
  description                  = replace(each.key, "_", " ")
  security_group_id            = aws_security_group.this[each.value.from].id
  referenced_security_group_id = aws_security_group.this[each.value.to].id
  ip_protocol                  = "tcp"
  from_port                    = each.value.port
  to_port                      = each.value.port
}

resource "aws_vpc_security_group_ingress_rule" "private_flow" {
  for_each                     = local.private_flows
  description                  = replace(each.key, "_", " ")
  security_group_id            = aws_security_group.this[each.value.to].id
  referenced_security_group_id = aws_security_group.this[each.value.from].id
  ip_protocol                  = "tcp"
  from_port                    = each.value.port
  to_port                      = each.value.port
}

resource "aws_vpc_security_group_ingress_rule" "internet_to_load_balancer" {
  for_each          = local.internet_listener_ports
  description       = "${each.key} from the internet"
  security_group_id = aws_security_group.this["load_balancer"].id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = each.value
  to_port           = each.value
}

resource "aws_vpc_security_group_egress_rule" "https_to_internet" {
  for_each          = local.groups_calling_the_internet
  description       = "HTTPS to model, tracing, GitHub, and AWS APIs through the NAT gateway"
  security_group_id = aws_security_group.this[each.key].id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}
