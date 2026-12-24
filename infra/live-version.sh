#!/usr/bin/env bash
set -euo pipefail

expected_tag="${1:-}"
names="$(dirname "$0")/deploy-names.json"
cluster="$(jq -r .cluster "$names")"
services=()
while IFS= read -r service; do services+=("$service"); done < <(jq -r '.services[]' "$names")

live='[]'
for service in "${services[@]}"; do
  repository="$(jq -r --arg service "$service" '.repositories[$service]' "$names")"
  listed="$(aws ecs list-tasks --cluster "$cluster" --service-name "$service" --desired-status RUNNING --output json)"
  tasks=()
  while IFS= read -r task; do tasks+=("$task"); done < <(jq -r '.taskArns[]' <<<"$listed")
  digests='[]'
  if [ "${#tasks[@]}" -gt 0 ]; then
    digests="$(aws ecs describe-tasks --cluster "$cluster" --tasks "${tasks[@]}" --output json |
      jq -c '[.tasks[].containers[].imageDigest | select(. != null)] | unique')"
  fi
  images='[]'
  for digest in $(jq -r '.[]' <<<"$digests"); do
    tags="$(aws ecr describe-images --repository-name "$repository" --image-ids "imageDigest=$digest" --output json |
      jq -c '.imageDetails[0].imageTags // []')"
    images="$(jq -c --arg digest "$digest" --argjson tags "$tags" '. + [{digest: $digest, tags: $tags}]' <<<"$images")"
  done
  live="$(jq -c --arg service "$service" --argjson images "$images" '. + [{service: $service, images: $images}]' <<<"$live")"
done

report="$(jq -r '.[] | "\(.service): " + (if (.images | length) == 0 then "no running task" else (.images | map("\(.tags | join(", ")) (\(.digest))") | join(" and ")) end)' <<<"$live")"
echo "$report"

if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  {
    echo "**What each service runs, by image tag:**"
    echo
    echo '```'
    echo "$report"
    echo '```'
  } >> "$GITHUB_STEP_SUMMARY"
fi

if [ -n "$expected_tag" ]; then
  jq -e --arg tag "$expected_tag" 'all(.[]; (.images | length) == 1 and (.images[0].tags | index($tag) != null))' <<<"$live" >/dev/null || {
    echo "not every service runs exactly the image tagged $expected_tag" >&2
    exit 1
  }
  echo "every service runs the image tagged $expected_tag"
fi
