provider "aws" {
  region                      = "us-east-1"
  access_key                  = "not-a-credential"
  secret_key                  = "not-a-credential"
  skip_credentials_validation = true
  skip_requesting_account_id  = true
  skip_metadata_api_check     = true
}

variables {
  aws_account_id = "000000000000"
}

override_data {
  target = data.aws_route53_zone.public
  values = {
    zone_id = "Z0000000000000000000"
  }
}

run "only_the_main_branch_of_this_repository_can_deploy" {
  command = plan

  assert {
    condition = jsondecode(data.aws_iam_policy_document.deploy_trust.json).Statement[0].Condition == {
      StringEquals = {
        "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
        "token.actions.githubusercontent.com:sub" = "repo:weiii576/sales-agent-with-o11y:ref:refs/heads/main"
      }
    }
    error_message = "The deploy role must trust exactly one subject, the main branch of this repository, with no wildcard."
  }

  assert {
    condition     = length(jsondecode(data.aws_iam_policy_document.deploy_trust.json).Statement) == 1
    error_message = "The deploy role must have one way in."
  }

  assert {
    condition     = jsondecode(data.aws_iam_policy_document.deploy_trust.json).Statement[0].Principal == { Federated = "arn:aws:iam::000000000000:oidc-provider/token.actions.githubusercontent.com" }
    error_message = "Only GitHub's OIDC provider in this account may vouch for a workflow."
  }
}

run "the_deploy_role_can_do_what_a_deployment_does_and_nothing_else" {
  command = plan

  variables {
    scripts = jsondecode(file("../deploy-names.json"))
    ecs     = "arn:aws:ecs:us-east-1:000000000000"
  }

  assert {
    condition = toset(flatten([for statement in values(local.deploy_statements) : statement.Action])) == toset([
      "ecr:GetAuthorizationToken",
      "ecr:BatchCheckLayerAvailability",
      "ecr:BatchGetImage",
      "ecr:CompleteLayerUpload",
      "ecr:InitiateLayerUpload",
      "ecr:PutImage",
      "ecr:UploadLayerPart",
      "ecr:DescribeImages",
      "ecs:DescribeClusters",
      "ecs:DescribeServices",
      "ecs:UpdateService",
      "ecs:RunTask",
      "ecs:DescribeTasks",
      "ecs:ListTasks",
      "logs:GetLogEvents",
      "iam:PassRole",
    ])
    error_message = "The deploy role allows a different set of actions than the deployment steps use. Change the step table in infra/README.md with it."
  }

  assert {
    condition     = alltrue([for statement in values(local.deploy_statements) : statement.Effect == "Allow" && !can(statement.NotAction) && !can(statement.NotResource)])
    error_message = "Every statement must allow named actions on named resources."
  }

  assert {
    condition     = [for sid, statement in local.deploy_statements : sid if statement.Resource == "*"] == ["ListTheTasksOfProjectServices", "LogInToTheRegistry"]
    error_message = "Only the registry login and the task listing may name every resource, because AWS offers no narrower resource for them."
  }

  assert {
    condition     = local.deploy_statements.ListTheTasksOfProjectServices.Condition == { ArnEquals = { "ecs:cluster" = "${var.ecs}:cluster/${var.scripts.cluster}" } }
    error_message = "Listing tasks must be limited to this project's cluster."
  }

  assert {
    condition     = toset(local.deploy_statements.PushProjectImages.Resource) == toset([for repository in values(var.scripts.repositories) : "arn:aws:ecr:us-east-1:000000000000:repository/${repository}"])
    error_message = "The role may push to exactly the repositories the deploy scripts push to."
  }

  assert {
    condition     = toset(local.deploy_statements.NameTheCommitOfARunningImage.Resource) == toset(local.deploy_statements.PushProjectImages.Resource)
    error_message = "The role may read image tags of exactly the repositories it pushes to."
  }

  assert {
    condition     = local.deploy_statements.SeeWhetherTheEnvironmentIsUp.Resource == "${var.ecs}:cluster/${var.scripts.cluster}"
    error_message = "The role may describe exactly the cluster the deploy scripts look at."
  }

  assert {
    condition     = toset(local.deploy_statements.RollProjectServices.Resource) == toset([for service in var.scripts.services : "${var.ecs}:service/${var.scripts.cluster}/${service}"])
    error_message = "The role may roll exactly the services the deploy scripts roll."
  }

  assert {
    condition     = local.deploy_statements.RunTheOpsTask.Resource == "${var.ecs}:task-definition/${var.scripts.task_families.ops}:*"
    error_message = "The role may run the ops task and no other, so it can not start the database dump or restore."
  }

  assert {
    condition     = local.deploy_statements.RunTheOpsTask.Condition == { ArnEquals = { "ecs:cluster" = "${var.ecs}:cluster/${var.scripts.cluster}" } }
    error_message = "The ops task may be run in this project's cluster only."
  }

  assert {
    condition     = local.deploy_statements.WatchProjectTasks.Resource == "${var.ecs}:task/${var.scripts.cluster}/*"
    error_message = "The role may describe tasks of this project's cluster only."
  }

  assert {
    condition     = local.deploy_statements.ReadTheLogOfOpsTasks.Resource == "arn:aws:logs:us-east-1:000000000000:log-group:${var.scripts.task_log_group}:log-stream:ops/*"
    error_message = "The role may read the log streams of ops tasks only, not the services' logs and not the database tasks' logs."
  }

  assert {
    condition     = local.deploy_statements.HandTheExecutionRoleToEcsTasks.Resource == "arn:aws:iam::000000000000:role/sales-agent-dev-task-execution"
    error_message = "The role may hand ECS the task execution role only, never the database backup role."
  }

  assert {
    condition     = local.deploy_statements.HandTheExecutionRoleToEcsTasks.Condition == { StringEquals = { "iam:PassedToService" = "ecs-tasks.amazonaws.com" } }
    error_message = "The execution role may be handed to ECS tasks only."
  }
}
