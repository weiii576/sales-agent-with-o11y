locals {
  github_oidc_host  = "token.actions.githubusercontent.com"
  ecs_arn_prefix    = "arn:aws:ecs:${var.region}:${var.aws_account_id}"
  cluster_arn       = "${local.ecs_arn_prefix}:cluster/${module.naming.cluster}"
  ops_task          = module.naming.ops_task
  repository_arns   = [for name in values(module.naming.repositories) : "arn:aws:ecr:${var.region}:${var.aws_account_id}:repository/${name}"]
  deploy_statements = { for statement in jsondecode(data.aws_iam_policy_document.deploy.json).Statement : statement.Sid => statement }
  ops_log_streams   = "arn:aws:logs:${var.region}:${var.aws_account_id}:log-group:${module.naming.log_groups[local.ops_task]}:log-stream:${local.ops_task}/*"
}

resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://${local.github_oidc_host}"
  client_id_list = ["sts.amazonaws.com"]
}

data "aws_iam_policy_document" "deploy_trust" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = ["arn:aws:iam::${var.aws_account_id}:oidc-provider/${local.github_oidc_host}"]
    }

    condition {
      test     = "StringEquals"
      variable = "${local.github_oidc_host}:aud"
      values   = ["sts.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "${local.github_oidc_host}:sub"
      values   = ["repo:${var.github_repository}:ref:refs/heads/main"]
    }
  }
}

data "aws_iam_policy_document" "deploy" {
  statement {
    sid       = "LogInToTheRegistry"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }

  statement {
    sid = "PushProjectImages"
    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:BatchGetImage",
      "ecr:CompleteLayerUpload",
      "ecr:InitiateLayerUpload",
      "ecr:PutImage",
      "ecr:UploadLayerPart",
    ]
    resources = local.repository_arns
  }

  statement {
    sid       = "NameTheCommitOfARunningImage"
    actions   = ["ecr:DescribeImages"]
    resources = local.repository_arns
  }

  statement {
    sid       = "SeeWhetherTheEnvironmentIsUp"
    actions   = ["ecs:DescribeClusters"]
    resources = [local.cluster_arn]
  }

  statement {
    sid       = "RollProjectServices"
    actions   = ["ecs:DescribeServices", "ecs:UpdateService"]
    resources = [for service in module.naming.services : "${local.ecs_arn_prefix}:service/${module.naming.cluster}/${service}"]
  }

  statement {
    sid       = "RunTheOpsTask"
    actions   = ["ecs:RunTask"]
    resources = ["${local.ecs_arn_prefix}:task-definition/${module.naming.task_families[local.ops_task]}:*"]

    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values   = [local.cluster_arn]
    }
  }

  statement {
    sid       = "WatchProjectTasks"
    actions   = ["ecs:DescribeTasks"]
    resources = ["${local.ecs_arn_prefix}:task/${module.naming.cluster}/*"]
  }

  statement {
    sid       = "ListTheTasksOfProjectServices"
    actions   = ["ecs:ListTasks"]
    resources = ["*"]

    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values   = [local.cluster_arn]
    }
  }

  statement {
    sid       = "ReadTheLogOfOpsTasks"
    actions   = ["logs:GetLogEvents"]
    resources = [local.ops_log_streams]
  }

  statement {
    sid       = "HandTheExecutionRoleToEcsTasks"
    actions   = ["iam:PassRole"]
    resources = ["arn:aws:iam::${var.aws_account_id}:role/${module.naming.execution_role}"]

    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "deploy" {
  name                 = "${module.naming.prefix}-github-deploy"
  description          = "Assumed by GitHub Actions on the main branch of ${var.github_repository}."
  assume_role_policy   = data.aws_iam_policy_document.deploy_trust.json
  max_session_duration = 3600
}

resource "aws_iam_role_policy" "deploy" {
  name   = "deploy"
  role   = aws_iam_role.deploy.id
  policy = data.aws_iam_policy_document.deploy.json
}
