#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
ENV="${1:-staging}"
shift || true

export ANSIBLE_VAULT_PASSWORD_FILE="${ANSIBLE_VAULT_PASSWORD_FILE:-$HOME/.config/auctions/lr7-vault-pass}"
export ANSIBLE_PRIVATE_KEY_FILE="${ANSIBLE_PRIVATE_KEY_FILE:-$HOME/.ssh/auctions-lr7-ansible}"

exec ../.venv-infra/bin/ansible-playbook \
  -i "inventories/$ENV/hosts.yml" \
  playbooks/site.yml \
  --tags docker \
  "$@"
