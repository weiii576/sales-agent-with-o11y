resource "aws_ssm_parameter" "secret" {
  for_each         = module.naming.secret_parameters
  name             = each.value
  description      = "${each.key} for ${module.naming.prefix}. The owner writes the value with the CLI."
  type             = "SecureString"
  value_wo         = "unset"
  value_wo_version = 1
}
