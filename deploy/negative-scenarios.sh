#!/usr/bin/env bash
# Проверка отказа выпусков на staging. Запускать на VM под root.
set -euo pipefail
[[ "${EUID}" == 0 ]] || { echo "Запустите скрипт под root" >&2; exit 1; }
cd /opt/auctions-lr6

results=$(mktemp)
compose_backup=$(mktemp)
env_backup=$(mktemp)
script_backup=$(mktemp)
cp -a compose.yml "$compose_backup"
cp -a staging.env "$env_backup"
cp -a staging.sh "$script_backup"

# Проверяем целевой отказ, а не доступность GHCR: если образ уже скачан,
# используем его без обращения к registry.
sed -i 's#^docker pull "\$APP_IMAGE"$#docker image inspect "$APP_IMAGE" >/dev/null 2>\&1 || docker pull "$APP_IMAGE"#' staging.sh

restore() {
    cp -a "$compose_backup" compose.yml
    cp -a "$env_backup" staging.env
    cp -a "$script_backup" staging.sh
    rm -f "$compose_backup" "$env_backup" "$script_backup"
}
trap restore EXIT

accepted_before=$(sha256sum accepted | awk '{print $1}')
failures=0
read -r sha digest < <(head -n 1 accepted)
[[ "$sha" =~ ^[0-9a-f]{40}$ && "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]

expected_failure() {
    local name=$1 code=$2 output=$3
    local accepted_now
    accepted_now=$(sha256sum accepted | awk '{print $1}')
    local verdict=FAIL
    if [[ "$code" -ne 0 && "$accepted_now" == "$accepted_before" ]]; then
        verdict=PASS
    else
        failures=$((failures + 1))
    fi
    local stage
    stage=$(grep -oE 'Release failed at: [a-z]+' <<<"$output" | tail -n 1)
    printf '| %s | %s | %s | %s | %s |\n' \
        "$name" "$code" "${stage:-—}" "$([[ "$accepted_now" == "$accepted_before" ]] && echo да || echo НЕТ)" "$verdict" \
        >>"$results"
}

printf '| Сценарий | Код | Этап отказа | accepted не изменён | Итог |\n' >"$results"
printf '| --- | --- | --- | --- | --- |\n' >>"$results"

set +e
output=$(./staging.sh deploy 'not-a-sha' 2>&1)
code=$?
set -e
expected_failure 'Неверный тег' "$code" "$output"

cp -a staging.env staging.env.negative
grep -v '^SESSION_SECRET=' staging.env.negative >staging.env
set +e
output=$(./staging.sh deploy "$sha" "$digest" 2>&1)
code=$?
set -e
cp -a staging.env.negative staging.env
rm -f staging.env.negative
expected_failure 'Отсутствует обязательная переменная SESSION_SECRET' "$code" "$output"

sed -i 's|test: \[CMD, python, -c, .*\]|test: [CMD, "false"]|' compose.yml
grep -q 'test: \[CMD, "false"\]' compose.yml
set +e
output=$(./staging.sh deploy "$sha" "$digest" 2>&1)
code=$?
set -e
expected_failure 'Неуспешный healthcheck' "$code" "$output"
cp -a "$compose_backup" compose.yml
repo=$(sed -n 's/^repo=//p' staging.sh)
APP_IMAGE="$repo@$digest" docker compose --env-file staging.env -f compose.yml \
    up -d --no-build --wait --wait-timeout 120 >/dev/null
python3 smoke.py "$sha" smoke.json

sed -i 's|^repo=.*|repo=127.0.0.1:1/auctions|' staging.sh
set +e
output=$(./staging.sh deploy "$sha" 2>&1)
code=$?
set -e
cp -a "$script_backup" staging.sh
expected_failure 'Недоступный registry' "$code" "$output"

cp -a "$results" /home/app-server/lr6-negative-results.md
chown app-server:app-server /home/app-server/lr6-negative-results.md
cat "$results"
[[ "$failures" == 0 ]]
