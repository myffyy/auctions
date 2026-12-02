#!/usr/bin/env bash
# Негативные сценарии выпуска. Запускается на staging VM под root.
#   negative-scenarios.sh all                 — проверить все сценарии, PASS/FAIL
#   negative-scenarios.sh demo <сценарий>     — воспроизвести один отказ для Jenkins
set -euo pipefail
[[ "${EUID}" == 0 ]] || { echo "Запустите скрипт под root" >&2; exit 1; }
cd /opt/auctions-lr6

mode=${1:-all}
case_name=${2:-}
if [[ "$mode" == demo ]]; then
    [[ -n "$case_name" ]] || { echo "Не указан сценарий" >&2; exit 2; }
else
    mode=all
    case_name=all
fi
case "$case_name" in
    all|bad-tag|missing-env|healthcheck|registry) ;;
    *) echo "Неизвестный сценарий: $case_name" >&2; exit 2 ;;
esac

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

record() {
    local name=$1 code=$2 output=$3 accepted_now=$4
    local verdict=FAIL
    printf '%s\n' "$output"
    if [[ "$code" -ne 0 && "$accepted_now" == "$accepted_before" ]]; then
        verdict=PASS
    else
        failures=$((failures + 1))
    fi
    local stage
    stage=$(grep -oE 'Release failed at: [a-z]+' <<<"$output" | tail -n 1)
    printf '| %s | %s | %s | %s | %s |\n' \
        "$name" "$code" "${stage:-—}" \
        "$([[ "$accepted_now" == "$accepted_before" ]] && echo да || echo НЕТ)" \
        "$verdict" >>"$results"
}

scenario_bad_tag() {
    local output code
    set +e
    output=$(./staging.sh deploy 'not-a-sha' 2>&1)
    code=$?
    set -e
    record 'Неверный тег' "$code" "$output" "$(sha256sum accepted | awk '{print $1}')"
}

scenario_missing_env() {
    local output code
    cp -a staging.env staging.env.negative
    grep -v '^SESSION_SECRET=' staging.env.negative >staging.env
    set +e
    output=$(./staging.sh deploy "$sha" "$digest" 2>&1)
    code=$?
    set -e
    cp -a staging.env.negative staging.env
    rm -f staging.env.negative
    record 'Отсутствует обязательная переменная SESSION_SECRET' "$code" "$output" \
        "$(sha256sum accepted | awk '{print $1}')"
}

scenario_healthcheck() {
    local output code
    sed -i 's|test: \[CMD, python, -c, .*\]|test: [CMD, "false"]|' compose.yml
    grep -q 'test: \[CMD, "false"\]' compose.yml
    set +e
    output=$(./staging.sh deploy "$sha" "$digest" 2>&1)
    code=$?
    set -e
    cp -a "$compose_backup" compose.yml
    local accepted_now
    accepted_now=$(sha256sum accepted | awk '{print $1}')
    record 'Неуспешный healthcheck' "$code" "$output" "$accepted_now"
    # Возвращаем рабочий образ и снимаем attempted, сохраняя accepted.
    if ! ./staging.sh rollback >/dev/null; then
        echo "Не удалось вернуть рабочий образ после healthcheck" >&2
        failures=$((failures + 1))
    fi
}

scenario_registry() {
    local output code
    sed -i 's|^repo=.*|repo=127.0.0.1:1/auctions|' staging.sh
    set +e
    output=$(./staging.sh deploy "$sha" 2>&1)
    code=$?
    set -e
    cp -a "$script_backup" staging.sh
    record 'Недоступный registry' "$code" "$output" "$(sha256sum accepted | awk '{print $1}')"
}

printf '| Сценарий | Код | Этап отказа | accepted не изменён | Итог |\n' >"$results"
printf '| --- | --- | --- | --- | --- |\n' >>"$results"

if [[ "$mode" == demo ]]; then
    "scenario_${case_name//-/_}"
    cat "$results"
    if [[ "$failures" != 0 ]]; then
        echo "Сценарий не воспроизвёлся: выпуск не был отклонён" >&2
        exit 2
    fi
    echo "ОЖИДАЕМЫЙ ОТКАЗ: ${case_name}. Выпуск отклонён, accepted не изменён." >&2
    exit 1
fi

scenario_bad_tag
scenario_missing_env
scenario_healthcheck
scenario_registry

cp -a "$results" /home/app-server/lr6-negative-results.md
chown app-server:app-server /home/app-server/lr6-negative-results.md
cat "$results"
[[ "$failures" == 0 ]]
