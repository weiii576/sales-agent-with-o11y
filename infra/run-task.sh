#!/usr/bin/env bash
set -euo pipefail

if [ $# -lt 1 ]; then
  echo "usage: $0 <app stack output that names a task definition> [command for the ops container ...]" >&2
  exit 2
fi

task_definition_output="$1"
shift

app_output() {
  terraform -chdir="$(dirname "$0")/app" output -raw "$1"
}

cluster="$(app_output cluster)"
task_definition="$(app_output "$task_definition_output")"
log_group="$(app_output ops_log_group)"
stream_prefix="${task_definition#"$cluster"-}"

overrides='{}'
if [ $# -gt 0 ]; then
  overrides="$(printf '%s\0' "$@" | jq -Rsc '{containerOverrides: [{name: "ops", command: (split("\u0000") | .[:-1])}]}')"
fi

task_arn="$(aws ecs run-task \
  --cluster "$cluster" \
  --task-definition "$task_definition" \
  --launch-type FARGATE \
  --network-configuration "$(app_output task_network_configuration)" \
  --overrides "$overrides" \
  --query 'tasks[0].taskArn' \
  --output text)"
task_id="${task_arn##*/}"
echo "task $task_id of $task_definition started, waiting for it to stop"

aws ecs wait tasks-stopped --cluster "$cluster" --tasks "$task_arn"

containers="$(aws ecs describe-tasks --cluster "$cluster" --tasks "$task_arn" \
  --query 'tasks[0].containers[].{name: name, exitCode: exitCode, reason: reason}' --output json)"

for container in $(jq -r '.[].name' <<<"$containers"); do
  echo "--- log of $container"
  aws logs get-log-events \
    --log-group-name "$log_group" \
    --log-stream-name "$stream_prefix/$container/$task_id" \
    --start-from-head \
    --query 'events[].message' \
    --output text | tr '\t' '\n' || echo "no log stream for $container"
done

echo "--- result"
jq -r '.[] | "\(.name): exit code \(.exitCode // "none") \(.reason // "")"' <<<"$containers"
jq -e 'all(.[]; .exitCode == 0)' <<<"$containers" >/dev/null || {
  echo "task $task_id failed: $(aws ecs describe-tasks --cluster "$cluster" --tasks "$task_arn" --query 'tasks[0].stoppedReason' --output text)" >&2
  exit 1
}
