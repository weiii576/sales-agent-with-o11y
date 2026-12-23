#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "$0")/../.." && pwd)"
api_env="$root/.env"
web_env="$root/apps/web/.env.local"

github_user="$(gh api "${1:+users/$1}${1:-user}" --jq '"\(.login):\(.id)"')" || {
  echo "could not read the GitHub user, run gh auth login first" >&2
  exit 1
}
if ! [[ "$github_user" =~ ^[A-Za-z0-9-]{1,39}:[1-9][0-9]*$ ]]; then
  echo "GitHub did not return a login and a numeric id" >&2
  exit 1
fi

has() {
  test -f "$2" && grep -q "^$1=." "$2"
}

set_if_missing() {
  if has "$1" "$3"; then
    echo "kept $1 in ${3#"$root"/}"
    return
  fi
  drop "$1" "$3"
  printf '%s=%s\n' "$1" "$2" >> "$3"
  echo "wrote $1 to ${3#"$root"/}"
}

drop() {
  test -f "$2" || return 0
  grep -v "^$1=" "$2" > "$2.tmp" || true
  mv "$2.tmp" "$2"
}

umask 077
set_if_missing ADMIN_SERVICE_TOKEN "$(openssl rand -hex 32)" "$api_env"
service_token_line="$(grep '^ADMIN_SERVICE_TOKEN=.' "$api_env" | tail -1)"
drop ADMIN_SERVICE_TOKEN "$web_env"
printf '%s\n' "$service_token_line" >> "$web_env"
echo "copied ADMIN_SERVICE_TOKEN to ${web_env#"$root"/}"
set_if_missing AUTH_SECRET "$(openssl rand -hex 32)" "$web_env"
if has ADMIN_GITHUB_LOGINS "$web_env"; then
  drop ADMIN_GITHUB_LOGINS "$web_env"
  echo "removed ADMIN_GITHUB_LOGINS, the console no longer reads it"
fi
set_if_missing ADMIN_GITHUB_USERS "$github_user" "$web_env"
set_if_missing ADMIN_DEV_LOGIN "${github_user%%:*}" "$web_env"
for name in AUTH_GITHUB_ID AUTH_GITHUB_SECRET; do
  grep -q "^$name=" "$web_env" || printf '%s=\n' "$name" >> "$web_env"
done

echo "the allowlist entry for you is $github_user"
echo "development sign-in works only under make web, never in a build"
echo "restart make api and make web"
