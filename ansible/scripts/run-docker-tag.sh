#!/usr/bin/env bash
# Запускает только роль docker через тег --tags docker.
# Использование:
#   ansible/scripts/run-docker-tag.sh [staging|production] [доп. аргументы ansible-playbook]
# Примеры:
#   ansible/scripts/run-docker-tag.sh staging
#   ansible/scripts/run-docker-tag.sh staging --list-tasks
#   ansible/scripts/run-docker-tag.sh production --check

set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
ANSIBLE_DIR="$REPO_ROOT/ansible"
ENVIRONMENT="${1:-staging}"
shift || true

if [[ "$ENVIRONMENT" != "staging" && "$ENVIRONMENT" != "production" ]]; then
    echo "Окружение должно быть staging или production" >&2
    exit 2
fi

INVENTORY="$ANSIBLE_DIR/inventories/$ENVIRONMENT/hosts.yml"
PLAYBOOK="$ANSIBLE_DIR/playbooks/site.yml"
CONFIG="$ANSIBLE_DIR/ansible.cfg"

if [[ ! -f "$INVENTORY" ]]; then
    echo "Не найден inventory: $INVENTORY" >&2
    exit 2
fi

if [[ ! -f "$PLAYBOOK" ]]; then
    echo "Не найден playbook: $PLAYBOOK" >&2
    exit 2
fi

if [[ ! -f "$CONFIG" ]]; then
    echo "Не найден конфиг: $CONFIG" >&2
    exit 2
fi

ANSIBLE_BIN="${ANSIBLE_PLAYBOOK_BIN:-$REPO_ROOT/.venv-infra/bin/ansible-playbook}"
if [[ ! -x "$ANSIBLE_BIN" ]]; then
    ANSIBLE_BIN="$(command -v ansible-playbook || true)"
fi
if [[ -z "$ANSIBLE_BIN" || ! -x "$ANSIBLE_BIN" ]]; then
    echo "ansible-playbook не найден. Выполните make infra-setup." >&2
    exit 2
fi

export ANSIBLE_CONFIG="$CONFIG"
export ANSIBLE_VAULT_PASSWORD_FILE="${ANSIBLE_VAULT_PASSWORD_FILE:-$HOME/.config/auctions/lr7-vault-pass}"
export ANSIBLE_PRIVATE_KEY_FILE="${ANSIBLE_PRIVATE_KEY_FILE:-$HOME/.ssh/auctions-lr7-ansible}"

if [[ ! -f "$ANSIBLE_VAULT_PASSWORD_FILE" ]]; then
    echo "Не найден файл пароля Vault: $ANSIBLE_VAULT_PASSWORD_FILE" >&2
    exit 2
fi

if [[ ! -f "$ANSIBLE_PRIVATE_KEY_FILE" ]]; then
    echo "Не найден SSH-ключ: $ANSIBLE_PRIVATE_KEY_FILE" >&2
    exit 2
fi

echo "Ansible:     $ANSIBLE_BIN"
echo "Окружение:   $ENVIRONMENT"
echo "Inventory:   $INVENTORY"
echo "Playbook:    $PLAYBOOK"
echo "Тег:         docker"
echo

exec "$ANSIBLE_BIN" \
    -i "$INVENTORY" \
    "$PLAYBOOK" \
    --tags docker \
    "$@"
