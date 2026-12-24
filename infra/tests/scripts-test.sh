#!/usr/bin/env bash
set -euo pipefail

infra="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
failures=0

service() {
  jq -n --arg name "$1" --arg status "$2" --argjson desired "$3" --arg deployment "$4" --arg rollout "$5" '{
    serviceName: $name,
    status: $status,
    desiredCount: $desired,
    runningCount: $desired,
    networkConfiguration: {awsvpcConfiguration: {subnets: ["subnet-1", "subnet-2"], securityGroups: ["sg-jobs"], assignPublicIp: "DISABLED"}},
    deployments: [{id: $deployment, status: "PRIMARY", rolloutState: $rollout, rolloutStateReason: "reason from ECS"}],
    events: [{message: "event from ECS"}]
  }'
}

services() {
  jq -n --argjson web "$1" --argjson api "$2" --argjson worker "$3" '{services: [$web, $api, $worker]}'
}

scenario() {
  name="$1"
  export FAKE_AWS_RESPONSES="$work/$name/responses" FAKE_AWS_COUNTS="$work/$name/counts" FAKE_AWS_CALLS="$work/$name/calls"
  mkdir -p "$FAKE_AWS_RESPONSES" "$FAKE_AWS_COUNTS"
  : > "$FAKE_AWS_CALLS"
}

respond() {
  cat > "$FAKE_AWS_RESPONSES/$1.json"
}

expect() {
  expected_status="$1"
  expected_text="$2"
  shift 2
  status=0
  output="$(PATH="$infra/tests/fake-aws:$PATH" ROLLOUT_POLL_SECONDS=0 "$@" 2>&1)" || status=$?
  if [ "$status" = "$expected_status" ] && grep -qF -- "$expected_text" <<<"$output"; then
    echo "ok    $name"
  else
    echo "WRONG $name: exit $status, expected $expected_status with \"$expected_text\""
    printf '%s\n' "$output"
    failures=$((failures + 1))
  fi
}

expect_call() {
  if grep -qF -- "$1" "$FAKE_AWS_CALLS"; then
    echo "ok    $name called: $1"
  else
    echo "WRONG $name never called: $1"
    sed 's/^/      /' "$FAKE_AWS_CALLS"
    failures=$((failures + 1))
  fi
}

expect_no_call() {
  if grep -qF -- "$1" "$FAKE_AWS_CALLS"; then
    echo "WRONG $name must not call: $1"
    failures=$((failures + 1))
  else
    echo "ok    $name did not call: $1"
  fi
}

up="$(services "$(service web ACTIVE 1 web-old COMPLETED)" "$(service api ACTIVE 1 api-old COMPLETED)" "$(service worker ACTIVE 1 worker-old COMPLETED)")"

scenario "a destroyed environment is absent and that is a success"
respond ecs-describe-clusters <<<'{"clusters": [{"clusterName": "sales-agent-dev", "status": "INACTIVE"}], "failures": []}'
expect 0 "environment: absent" "$infra/deploy-state.sh"
expect_no_call "describe-services"

scenario "an environment that never existed is absent"
respond ecs-describe-clusters <<<'{"clusters": [], "failures": [{"reason": "MISSING"}]}'
expect 0 "environment: absent" "$infra/deploy-state.sh"

scenario "an absent environment fails a step that requires it up"
respond ecs-describe-clusters <<<'{"clusters": [{"status": "INACTIVE"}]}'
expect 1 "must be up" "$infra/deploy-state.sh" up

scenario "three active services with a task each are up"
respond ecs-describe-clusters <<<'{"clusters": [{"status": "ACTIVE"}]}'
respond ecs-describe-services <<<"$up"
expect 0 "environment: up" "$infra/deploy-state.sh" up

scenario "services held at zero tasks while the database is restored are partial"
respond ecs-describe-clusters <<<'{"clusters": [{"status": "ACTIVE"}]}'
respond ecs-describe-services <<<"$(services "$(service web ACTIVE 0 a COMPLETED)" "$(service api ACTIVE 0 b COMPLETED)" "$(service worker ACTIVE 0 c COMPLETED)")"
expect 1 "environment: partial" "$infra/deploy-state.sh"

scenario "a draining service during a destroy is partial"
respond ecs-describe-clusters <<<'{"clusters": [{"status": "ACTIVE"}]}'
respond ecs-describe-services <<<"$(services "$(service web DRAINING 0 a COMPLETED)" "$(service api ACTIVE 1 b COMPLETED)" "$(service worker ACTIVE 1 c COMPLETED)")"
expect 1 "web: DRAINING" "$infra/deploy-state.sh"

scenario "a cluster whose services are not created yet is partial"
respond ecs-describe-clusters <<<'{"clusters": [{"status": "ACTIVE"}]}'
respond ecs-describe-services <<<'{"services": [], "failures": [{"reason": "MISSING"}]}'
expect 1 "worker: MISSING" "$infra/deploy-state.sh"

scenario "a rollout succeeds when every started deployment completes"
respond ecs-update-service.1 <<<"{\"service\": $(service web ACTIVE 1 web-new IN_PROGRESS)}"
respond ecs-update-service.2 <<<"{\"service\": $(service api ACTIVE 1 api-new IN_PROGRESS)}"
respond ecs-update-service.3 <<<"{\"service\": $(service worker ACTIVE 1 worker-new IN_PROGRESS)}"
respond ecs-describe-services.1 <<<"$(services "$(service web ACTIVE 1 web-new IN_PROGRESS)" "$(service api ACTIVE 1 api-new COMPLETED)" "$(service worker ACTIVE 1 worker-new IN_PROGRESS)")"
respond ecs-describe-services <<<"$(services "$(service web ACTIVE 1 web-new COMPLETED)" "$(service api ACTIVE 1 api-new COMPLETED)" "$(service worker ACTIVE 1 worker-new COMPLETED)")"
expect 0 "every service runs its new deployment" "$infra/roll-services.sh"
expect_call "ecs update-service --cluster sales-agent-dev --service worker --force-new-deployment"

scenario "a rollout fails when the circuit breaker fails a deployment"
respond ecs-update-service.1 <<<"{\"service\": $(service web ACTIVE 1 web-new IN_PROGRESS)}"
respond ecs-update-service.2 <<<"{\"service\": $(service api ACTIVE 1 api-new IN_PROGRESS)}"
respond ecs-update-service.3 <<<"{\"service\": $(service worker ACTIVE 1 worker-new IN_PROGRESS)}"
respond ecs-describe-services <<<"$(services "$(service web ACTIVE 1 web-new COMPLETED)" "$(service api ACTIVE 1 api-new FAILED)" "$(service worker ACTIVE 1 worker-new COMPLETED)")"
expect 1 "api did not take the new version: reason from ECS" "$infra/roll-services.sh"

scenario "a rollout fails when a rollback has already replaced the deployment and the service looks stable"
respond ecs-update-service.1 <<<"{\"service\": $(service web ACTIVE 1 web-new IN_PROGRESS)}"
respond ecs-update-service.2 <<<"{\"service\": $(service api ACTIVE 1 api-new IN_PROGRESS)}"
respond ecs-update-service.3 <<<"{\"service\": $(service worker ACTIVE 1 worker-new IN_PROGRESS)}"
respond ecs-describe-services <<<"$(services "$(service web ACTIVE 1 web-new COMPLETED)" "$(service api ACTIVE 1 api-rollback COMPLETED)" "$(service worker ACTIVE 1 worker-new COMPLETED)")"
expect 1 "api did not take the new version" "$infra/roll-services.sh"

scenario "a rollout fails when ECS stops describing a service that was rolled"
respond ecs-update-service.1 <<<"{\"service\": $(service web ACTIVE 1 web-new IN_PROGRESS)}"
respond ecs-update-service.2 <<<"{\"service\": $(service api ACTIVE 1 api-new IN_PROGRESS)}"
respond ecs-update-service.3 <<<"{\"service\": $(service worker ACTIVE 1 worker-new IN_PROGRESS)}"
respond ecs-describe-services <<<"{\"services\": [$(service web ACTIVE 1 web-new COMPLETED)], \"failures\": [{\"reason\": \"MISSING\"}]}"
expect 1 "the outcome is unknown" "$infra/roll-services.sh"

scenario "a rollout that never finishes fails at the timeout"
respond ecs-update-service.1 <<<"{\"service\": $(service web ACTIVE 1 web-new IN_PROGRESS)}"
respond ecs-update-service.2 <<<"{\"service\": $(service api ACTIVE 1 api-new IN_PROGRESS)}"
respond ecs-update-service.3 <<<"{\"service\": $(service worker ACTIVE 1 worker-new IN_PROGRESS)}"
respond ecs-describe-services <<<"$(services "$(service web ACTIVE 1 web-new IN_PROGRESS)" "$(service api ACTIVE 1 api-new IN_PROGRESS)" "$(service worker ACTIVE 1 worker-new IN_PROGRESS)")"
expect 1 "did not finish within 0 seconds" env ROLLOUT_TIMEOUT_SECONDS=0 "$infra/roll-services.sh"

scenario "a one-off task runs in the worker network with the command as given"
respond ecs-describe-services <<<"$up"
respond ecs-run-task <<<'{"tasks": [{"taskArn": "arn:aws:ecs:us-east-1:000000000000:task/sales-agent-dev/abc123"}], "failures": []}'
respond ecs-describe-tasks <<<'{"tasks": [{"stoppedReason": "Essential container in task exited", "containers": [{"name": "ops", "exitCode": 0}]}]}'
respond logs-get-log-events <<<'{"events": [{"message": "migration log line"}]}'
expect 0 "migration log line" "$infra/run-task.sh" ops python -m sales_core.seed seeds/products.yaml
expect_call '--task-definition sales-agent-dev-ops --launch-type FARGATE --network-configuration {"awsvpcConfiguration":{"subnets":["subnet-1","subnet-2"],"securityGroups":["sg-jobs"],"assignPublicIp":"DISABLED"}} --overrides {"containerOverrides":[{"name":"ops","command":["python","-m","sales_core.seed","seeds/products.yaml"]}]}'
expect_call "--log-stream-name ops/ops/abc123"

scenario "a one-off task that exits with an error fails"
respond ecs-describe-services <<<"$up"
respond ecs-run-task <<<'{"tasks": [{"taskArn": "arn:aws:ecs:us-east-1:000000000000:task/sales-agent-dev/abc123"}], "failures": []}'
respond ecs-describe-tasks <<<'{"tasks": [{"stoppedReason": "Essential container in task exited", "containers": [{"name": "ops", "exitCode": 1}]}]}'
respond logs-get-log-events <<<'{"events": [{"message": "alembic traceback"}]}'
expect 1 "failed: Essential container in task exited" "$infra/run-task.sh" ops alembic upgrade head

scenario "a one-off task that ECS refuses to start fails"
respond ecs-describe-services <<<"$up"
respond ecs-run-task <<<'{"tasks": [], "failures": [{"reason": "RESOURCE:FARGATE"}]}'
expect 1 "ECS did not start sales-agent-dev-ops" "$infra/run-task.sh" ops alembic upgrade head

scenario "a one-off task does not start without a service network to borrow"
respond ecs-describe-services <<<'{"services": [], "failures": [{"reason": "MISSING"}]}'
expect 1 "Is the environment up?" "$infra/run-task.sh" ops alembic upgrade head
expect_no_call "run-task"

scenario "a one-off task does not start in a destroyed environment whose services still describe a network"
respond ecs-describe-services <<<"$(services "$(service web INACTIVE 0 a COMPLETED)" "$(service api INACTIVE 0 b COMPLETED)" "$(service worker INACTIVE 0 c COMPLETED)")"
expect 1 "Is the environment up?" "$infra/run-task.sh" ops alembic upgrade head
expect_no_call "run-task"

scenario "the database dump task keeps its own definition and log streams"
respond ecs-describe-services <<<"$up"
respond ecs-run-task <<<'{"tasks": [{"taskArn": "arn:aws:ecs:us-east-1:000000000000:task/sales-agent-dev/def456"}], "failures": []}'
respond ecs-describe-tasks <<<'{"tasks": [{"containers": [{"name": "dump", "exitCode": 0}, {"name": "upload", "exitCode": 0}]}]}'
respond logs-get-log-events <<<'{"events": []}'
expect 0 "upload: exit code 0" "$infra/run-task.sh" db-dump
expect_call "--task-definition sales-agent-dev-db-dump"
expect_call "--overrides {}"
expect_call "--log-stream-name db-dump/upload/def456"

scenario "live versions pass when every service runs the expected commit"
respond ecs-list-tasks <<<'{"taskArns": ["arn:aws:ecs:us-east-1:000000000000:task/sales-agent-dev/t1"]}'
respond ecs-describe-tasks <<<'{"tasks": [{"containers": [{"imageDigest": "sha256:new"}]}]}'
respond ecr-describe-images <<<'{"imageDetails": [{"imageTags": ["abc1234", "live"]}]}'
expect 0 "every service runs the image tagged abc1234" "$infra/live-version.sh" abc1234
expect_call "ecr describe-images --repository-name sales-agent/worker --image-ids imageDigest=sha256:new"

scenario "live versions fail when a service runs another commit"
respond ecs-list-tasks <<<'{"taskArns": ["arn:aws:ecs:us-east-1:000000000000:task/sales-agent-dev/t1"]}'
respond ecs-describe-tasks <<<'{"tasks": [{"containers": [{"imageDigest": "sha256:old"}]}]}'
respond ecr-describe-images <<<'{"imageDetails": [{"imageTags": ["0ld5ha1"]}]}'
expect 1 "not every service runs exactly the image tagged abc1234" "$infra/live-version.sh" abc1234

scenario "live versions fail while old and new tasks run side by side"
respond ecs-list-tasks <<<'{"taskArns": ["t1", "t2"]}'
respond ecs-describe-tasks <<<'{"tasks": [{"containers": [{"imageDigest": "sha256:old"}]}, {"containers": [{"imageDigest": "sha256:new"}]}]}'
respond ecr-describe-images <<<'{"imageDetails": [{"imageTags": ["abc1234", "live"]}]}'
expect 1 "not every service runs exactly" "$infra/live-version.sh" abc1234

scenario "live versions fail when ECS refuses to list tasks"
expect 254 "fake aws has no response for ecs-list-tasks" "$infra/live-version.sh"

scenario "live versions only report when no commit is expected"
respond ecs-list-tasks <<<'{"taskArns": []}'
expect 0 "web: no running task" "$infra/live-version.sh"

name="the workflow and make aws-deploy run the same steps in the same order"
workflow_steps="$(grep -oE 'make aws-[a-z-]+( REQUIRE=up)?' "$infra/../.github/workflows/deploy.yml" | sed -e 's/^make //' | sed -n '/aws-push/,$p')"
make_steps="$(sed -n '/^aws-deploy:/,/^$/p' "$infra/../Makefile" | grep -oE 'aws-[a-z-]+( REQUIRE=up)?' | sed -n '/aws-push/,$p')"
if [ -n "$workflow_steps" ] && [ "$workflow_steps" = "$make_steps" ]; then
  echo "ok    $name"
else
  echo "WRONG $name"
  diff <(echo "$workflow_steps") <(echo "$make_steps") | sed 's/^/      /' || true
  failures=$((failures + 1))
fi

if [ "$failures" -gt 0 ]; then
  echo "$failures checks failed" >&2
  exit 1
fi
echo "all script checks passed"
