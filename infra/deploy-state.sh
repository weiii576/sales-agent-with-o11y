#!/usr/bin/env bash
set -euo pipefail

required="${1:-}"
names="$(dirname "$0")/deploy-names.json"
cluster="$(jq -r .cluster "$names")"
services=()
while IFS= read -r service; do services+=("$service"); done < <(jq -r '.services[]' "$names")

cluster_status="$(aws ecs describe-clusters --clusters "$cluster" --output json | jq -r '.clusters[0].status // "MISSING"')"

described='{"services": []}'
if [ "$cluster_status" = ACTIVE ]; then
  described="$(aws ecs describe-services --cluster "$cluster" --services "${services[@]}" --output json)"
fi

verdict="$(jq -c --arg cluster_status "$cluster_status" --slurpfile names "$names" '
  $names[0].services as $expected
  | [.services[] | {name: .serviceName, status, desired: .desiredCount, running: .runningCount}] as $found
  | [$expected[] | . as $name | ($found | map(select(.name == $name)) | first) // {name: $name, status: "MISSING", desired: 0, running: 0}] as $services
  | {
      state: (
        if $cluster_status != "ACTIVE" then "absent"
        elif ($services | all(.status == "ACTIVE" and .desired > 0)) then "up"
        else "partial"
        end
      ),
      services: $services
    }
' <<<"$described")"

state="$(jq -r .state <<<"$verdict")"

case "$state" in
  absent) explanation="The application environment is not up (cluster $cluster is $cluster_status). Nothing was built or deployed. After the next make aws-up, run this workflow by hand or run make aws-deploy to put this commit live." ;;
  up) explanation="The application environment is up: cluster $cluster is ACTIVE and every service is ACTIVE with at least one task wanted." ;;
  partial) explanation="The application environment is half created or half destroyed: cluster $cluster is ACTIVE but not every service is ACTIVE with at least one task wanted. Nothing was deployed into it. Let make aws-up or make aws-down finish, then run this workflow again." ;;
esac

echo "environment: $state"
echo "$explanation"
if [ "$state" != absent ]; then
  jq -r '.services[] | "  \(.name): \(.status), \(.running) running of \(.desired) wanted"' <<<"$verdict"
fi

if [ -n "${GITHUB_OUTPUT:-}" ]; then
  echo "state=$state" >> "$GITHUB_OUTPUT"
fi
if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  echo "**Environment: $state.** $explanation" >> "$GITHUB_STEP_SUMMARY"
fi

if [ "$state" = partial ]; then
  exit 1
fi
if [ -n "$required" ] && [ "$state" != "$required" ]; then
  echo "the environment must be $required for this step, it is $state" >&2
  exit 1
fi
