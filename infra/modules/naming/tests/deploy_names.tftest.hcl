variables {
  project     = "sales-agent"
  environment = "dev"
  account_id  = "000000000000"
  region      = "us-east-1"
}

run "the_deploy_scripts_use_the_names_the_stacks_use" {
  command = plan

  variables {
    scripts = jsondecode(file("../../deploy-names.json"))
  }

  assert {
    condition     = var.scripts.cluster == output.cluster
    error_message = "infra/deploy-names.json names a cluster the stacks do not create."
  }

  assert {
    condition     = var.scripts.services == output.services
    error_message = "infra/deploy-names.json must list exactly the services the stacks create, in the same order."
  }

  assert {
    condition     = contains(var.scripts.services, var.scripts.service_whose_network_one_off_tasks_share)
    error_message = "One-off tasks must borrow the network of a service that exists."
  }

  assert {
    condition     = var.scripts.task_families == { for task, family in output.task_families : task => family if !contains(output.services, task) }
    error_message = "infra/deploy-names.json must list exactly the one-off task definitions the stacks create."
  }

  assert {
    condition     = var.scripts.task_log_group == output.log_groups[output.ops_task]
    error_message = "infra/deploy-names.json names a log group the one-off tasks do not write to."
  }

  assert {
    condition     = var.scripts.repositories == output.repositories
    error_message = "infra/deploy-names.json must map every service to the repository the stacks create for it."
  }
}
