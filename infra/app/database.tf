locals {
  database_name = "sales"
  database_user = "sales"
}

resource "aws_db_subnet_group" "main" {
  name       = module.naming.prefix
  subnet_ids = aws_subnet.private[*].id
}

ephemeral "random_password" "database" {
  length  = 40
  special = false
}

resource "aws_ssm_parameter" "database_password" {
  name             = "${module.naming.parameter_path}/database-password"
  description      = "Master password of the ${module.naming.prefix} database. Terraform generates it and never stores it in state."
  type             = "SecureString"
  value_wo         = ephemeral.random_password.database.result
  value_wo_version = 1
}

ephemeral "aws_ssm_parameter" "database_password" {
  arn = aws_ssm_parameter.database_password.arn
}

resource "aws_db_instance" "main" {
  identifier                 = module.naming.prefix
  engine                     = "postgres"
  engine_version             = "17"
  auto_minor_version_upgrade = true
  instance_class             = var.database_instance_class
  allocated_storage          = 20
  storage_type               = "gp3"
  storage_encrypted          = true
  db_name                    = local.database_name
  username                   = local.database_user
  password_wo                = ephemeral.aws_ssm_parameter.database_password.value
  password_wo_version        = aws_ssm_parameter.database_password.value_wo_version
  port                       = local.ports.database
  db_subnet_group_name       = aws_db_subnet_group.main.name
  vpc_security_group_ids     = [aws_security_group.this["database"].id]
  publicly_accessible        = false
  multi_az                   = false
  deletion_protection        = false
  skip_final_snapshot        = true
  backup_retention_period    = 1
  delete_automated_backups   = true
  copy_tags_to_snapshot      = true
  apply_immediately          = true
}

resource "aws_ssm_parameter" "database_url" {
  name             = "${module.naming.parameter_path}/database-url"
  description      = "DATABASE_URL of the ${module.naming.prefix} services. Terraform composes it and never stores it in state."
  type             = "SecureString"
  value_wo         = "postgresql+psycopg://${local.database_user}:${ephemeral.aws_ssm_parameter.database_password.value}@${aws_db_instance.main.address}:${local.ports.database}/${local.database_name}"
  value_wo_version = aws_ssm_parameter.database_password.value_wo_version

  lifecycle {
    replace_triggered_by = [aws_db_instance.main.address]
  }
}
