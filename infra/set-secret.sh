#!/usr/bin/env bash
set -euo pipefail

if [ $# -ne 1 ]; then
  echo "usage: $0 <environment variable name, as listed by make aws-secrets-status>" >&2
  exit 2
fi

parameter="$(terraform -chdir="$(dirname "$0")/bootstrap" output -json secret_parameters | jq -er --arg name "$1" '.[$name]')" || {
  echo "$1 is not one of this project's secrets" >&2
  exit 2
}

if [ -t 0 ]; then
  read -r -s -p "value for $1 (input is hidden): " value
  echo
else
  read -r value
fi

if [ -z "$value" ]; then
  echo "empty value, $parameter is unchanged" >&2
  exit 1
fi

version="$(aws ssm put-parameter --name "$parameter" --type SecureString --overwrite --value "$value" --query Version --output text)"
echo "$parameter is now at version $version"
