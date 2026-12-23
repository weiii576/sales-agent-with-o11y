ephemeral "random_password" "generated" {
  for_each = module.naming.generated_secret_parameters
  length   = 64
  special  = false
}

resource "aws_ssm_parameter" "generated" {
  for_each         = module.naming.generated_secret_parameters
  name             = each.value
  description      = "${each.key} of the ${module.naming.prefix} services. Terraform generates it and never stores it in state. No person needs to read it."
  type             = "SecureString"
  value_wo         = ephemeral.random_password.generated[each.key].result
  value_wo_version = 1
}
