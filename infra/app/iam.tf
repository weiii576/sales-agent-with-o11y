data "aws_iam_policy_document" "ecs_tasks_trust" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.aws_account_id]
    }
  }
}

data "aws_ecr_repository" "image" {
  for_each = module.naming.repositories
  name     = each.value
}

data "aws_cloudwatch_log_group" "process" {
  for_each = module.naming.log_groups
  name     = each.value
}

data "aws_iam_policy_document" "task_execution" {
  statement {
    sid       = "LogInToTheRegistry"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }

  statement {
    sid = "PullProjectImages"
    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:BatchGetImage",
      "ecr:GetDownloadUrlForLayer",
    ]
    resources = [for repository in data.aws_ecr_repository.image : repository.arn]
  }

  statement {
    sid       = "WriteProjectLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = [for group in data.aws_cloudwatch_log_group.process : "${group.arn}:*"]
  }

  statement {
    sid       = "ReadProjectParameters"
    actions   = ["ssm:GetParameters"]
    resources = ["${module.naming.parameter_arn_prefix}/*"]
  }
}

resource "aws_iam_role" "task_execution" {
  name               = module.naming.execution_role
  description        = "Lets ECS pull this project's images, write its logs, and read its parameters."
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_trust.json
}

resource "aws_iam_role_policy" "task_execution" {
  name   = "task-execution"
  role   = aws_iam_role.task_execution.id
  policy = data.aws_iam_policy_document.task_execution.json
}

data "aws_s3_bucket" "dumps" {
  bucket = module.naming.dump_bucket
}

data "aws_iam_policy_document" "database_backup" {
  statement {
    sid       = "ReadAndWriteTheDatabaseDump"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = ["${data.aws_s3_bucket.dumps.arn}/${module.naming.dump_key}"]
  }
}

resource "aws_iam_role" "database_backup" {
  name               = "${module.naming.prefix}-database-backup"
  description        = "Task role of the dump and restore tasks. The services run without a task role."
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_trust.json
}

resource "aws_iam_role_policy" "database_backup" {
  name   = "database-backup"
  role   = aws_iam_role.database_backup.id
  policy = data.aws_iam_policy_document.database_backup.json
}
