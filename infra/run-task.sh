#!/usr/bin/env bash
set -euo pipefail

if [ $# -lt 1 ]; then
  echo "usage: $0 <ops | db-dump | db-restore> [command for the ops container ...]" >&2
  exit 2
fi

task="$1"
shift

names="$(dirname "$0")/deploy-names.json"
cluster="$(jq -r .cluster "$names")"
log_group="$(jq -r .task_log_group "$names")"
network_service="$(jq -r .service_whose_network_one_off_tasks_share "$names")"
task_definition="$(jq -er --arg task "$task" '.task_families[$task]' "$names")" || {
  echo "unknown task $task, expected one of: $(jq -r '.task_families | keys | join(", ")' "$names")" >&2
  exit 2
}

network_configuration="$(aws ecs describe-services --cluster "$cluster" --services "$network_service" --output json |
  jq -ce '.services[0] | select(.status == "ACTIVE") | .networkConfiguration | select(.awsvpcConfiguration.subnets | length > 0)')" || {
  echo "service $network_service of cluster $cluster is not active, so there is no network to run the task in. Is the environment up?" >&2
  exit 1
}

overrides='{}'
if [ $# -gt 0 ]; then
  overrides="$(printf '%s\0' "$@" | jq -Rsc '{containerOverrides: [{name: "ops", command: (split("\u0000") | .[:-1])}]}')"
fi

started="$(aws ecs run-task \
  --cluster "$cluster" \
  --task-definition "$task_definition" \
  --launch-type FARGATE \
  --network-configuration "$network_configuration" \
  --overrides "$overrides" \
  --output json)"
task_arn="$(jq -er '.tasks[0].taskArn' <<<"$started")" || {
  echo "ECS did not start $task_definition: $(jq -c '.failures' <<<"$started")" >&2
  exit 1
}
task_id="${task_arn##*/}"
echo "task $task_id of $task_definition started, waiting for it to stop"

aws ecs wait tasks-stopped --cluster "$cluster" --tasks "$task_arn"

stopped="$(aws ecs describe-tasks --cluster "$cluster" --tasks "$task_arn" --output json)"
containers="$(jq -c '[.tasks[0].containers[] | {name, exitCode, reason}]' <<<"$stopped")"

for container in $(jq -r '.[].name' <<<"$containers"); do
  echo "--- log of $container"
  aws logs get-log-events \
    --log-group-name "$log_group" \
    --log-stream-name "$task/$container/$task_id" \
    --start-from-head \
    --output json | jq -r '.events[].message' || echo "no log stream for $container"
done

echo "--- result"
jq -r '.[] | "\(.name): exit code \(.exitCode // "none") \(.reason // "")"' <<<"$containers"
jq -e 'all(.[]; .exitCode == 0)' <<<"$containers" >/dev/null || {
  echo "task $task_id of $task_definition failed: $(jq -r '.tasks[0].stoppedReason // "no reason given"' <<<"$stopped")" >&2
  exit 1
}
