#!/usr/bin/env bash
set -euo pipefail

names="$(dirname "$0")/deploy-names.json"
cluster="$(jq -r .cluster "$names")"
timeout_seconds="${ROLLOUT_TIMEOUT_SECONDS:-1200}"
poll_seconds="${ROLLOUT_POLL_SECONDS:-15}"
services=()
while IFS= read -r service; do services+=("$service"); done < <(jq -r '.services[]' "$names")

started='{}'
for service in "${services[@]}"; do
  deployment="$(aws ecs update-service --cluster "$cluster" --service "$service" --force-new-deployment --output json |
    jq -er '.service.deployments[] | select(.status == "PRIMARY") | .id')"
  echo "$service: deployment $deployment started"
  started="$(jq -c --arg service "$service" --arg deployment "$deployment" '. + {($service): $deployment}' <<<"$started")"
done

deadline=$((SECONDS + timeout_seconds))
while :; do
  rollouts="$(aws ecs describe-services --cluster "$cluster" --services "${services[@]}" --output json |
    jq -c --argjson started "$started" '[
      .services[]
      | $started[.serviceName] as $deployment
      | (.deployments | map(select(.id == $deployment)) | first) as $ours
      | {
          service: .serviceName,
          state: (if $ours == null then "REPLACED" else $ours.rolloutState end),
          reason: ($ours.rolloutStateReason // "another deployment took its place, which is what a rollback or a second deploy looks like"),
          running: .runningCount,
          wanted: .desiredCount,
          events: [.events[:5][] | .message]
        }
    ]')"
  jq -r '.[] | "\(.service): \(.state), \(.running) running of \(.wanted) wanted"' <<<"$rollouts"

  if jq -e --argjson started "$started" 'length == ($started | length) and all(.[]; .state == "COMPLETED")' <<<"$rollouts" >/dev/null; then
    echo "every service runs its new deployment"
    exit 0
  fi
  if jq -e --argjson started "$started" 'length != ($started | length)' <<<"$rollouts" >/dev/null; then
    echo "ECS no longer describes every service that was rolled, so the outcome is unknown. Run make aws-environment." >&2
    exit 1
  fi
  if jq -e 'any(.[]; .state == "FAILED" or .state == "REPLACED")' <<<"$rollouts" >/dev/null; then
    jq -r '.[] | select(.state == "FAILED" or .state == "REPLACED") | "\(.service) did not take the new version: \(.reason)", (.events[] | "  \(.)")' <<<"$rollouts" >&2
    echo "ECS keeps the previous version of a failed service running. Services that completed stay on the new version. Read make aws-logs PROCESS=<service> for the reason." >&2
    exit 1
  fi
  if [ "$SECONDS" -ge "$deadline" ]; then
    echo "the rollout did not finish within $timeout_seconds seconds, ECS is still working on it" >&2
    exit 1
  fi
  sleep "$poll_seconds"
done
