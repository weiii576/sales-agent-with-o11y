#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

planted=(
  .env
  .env.local
  apps/web/.env
  apps/web/.env.local
  apps/web/.env.production
  apps/web/app/.env.development.local
  apps/api/.env
  apps/worker/.env.test
  packages/core/.env
  kb/.env
  evals/.envrc
)
control=apps/web/package.json

mkdir -p "$work/context" "$work/exported"
cp "$root/.dockerignore" "$work/context/.dockerignore"
for file in "${planted[@]}" "$control"; do
  mkdir -p "$work/context/$(dirname "$file")"
  echo "PLANTED=not-a-real-secret" > "$work/context/$file"
done

printf 'FROM scratch\nCOPY . /\n' |
  docker build --quiet --file - --output "type=local,dest=$work/exported" "$work/context" > /dev/null

test -f "$work/exported/$control" || {
  echo "the build context probe exported nothing, so it proves nothing" >&2
  exit 1
}
leaked="$(cd "$work/exported" && find . -name '.env*')"
if [ -n "$leaked" ]; then
  echo ".dockerignore lets these env files into the build context:" >&2
  echo "$leaked" >&2
  exit 1
fi
echo "build context: ${#planted[@]} planted env files, none reached a build"

for image in "$@"; do
  container="$(docker create "$image")"
  found="$(docker export "$container" | tar -t | grep -E '(^|/)\.env[^/]*$' || true)"
  docker rm "$container" > /dev/null
  if [ -n "$found" ]; then
    echo "$image contains env files:" >&2
    echo "$found" >&2
    exit 1
  fi
  echo "$image: no env file"
done
