#!/usr/bin/env bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
unset APP_IMAGE COMPOSE_FILE COMPOSE_PROJECT_NAME
export COMPOSE_DISABLE_ENV_FILE=1 DOCKER_CONFIG="$PWD/registry-auth"
repo=ghcr.io/myffyy/auctions
if [[ "${1:-}" == negative ]]; then
    shift
    exec /opt/auctions-lr6/negative-scenarios.sh "$@"
fi
if [[ $# == 1 && "$1" == status ]]; then
    docker info --format 'Docker server: {{.ServerVersion}}'
    exit
fi
phase=lock
trap 'printf "Release failed at: %s\n" "$phase" >&2' ERR
exec 9>release.lock
flock -n 9

phase=select
current= previous= digest=
if [[ -f accepted ]]; then
    current=$(sed -n '1p' accepted)
    previous=$(sed -n '2p' accepted)
fi
case "${1:-}" in
    deploy)
        [[ $# == 2 || $# == 3 ]]
        revision=$2 digest=${3:-}
        ;;
    rollback)
        [[ $# == 1 ]]
        target=$previous
        if [[ -f attempted ]]; then target=$current; fi
        read -r revision digest <<< "$target"
        [[ -n "$digest" ]]
        ;;
    *) exit 2 ;;
esac
[[ "$revision" =~ ^[0-9a-f]{40}$ ]]
[[ -z "$digest" || "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]

phase=configuration
export APP_IMAGE="$repo:$revision"
compose=(docker compose --env-file staging.env -f compose.yml)
"${compose[@]}" config --quiet
test -r smoke.json

phase=pull
if [[ -z "$digest" ]]; then
    docker pull "$APP_IMAGE"
    refs=$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$APP_IMAGE")
    digest=$(awk -v prefix="$repo@" 'index($0,prefix)==1 {print substr($0,length(prefix)+1); exit}' <<< "$refs")
    [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]
fi
export APP_IMAGE="$repo@$digest"
docker pull "$APP_IMAGE"
[[ "$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$APP_IMAGE")" == "$revision" ]]

phase=apply
candidate="$revision $digest"
printf '%s\n' "$candidate" > attempted.tmp
mv -f attempted.tmp attempted
"${compose[@]}" up -d --no-build --wait --wait-timeout 120

phase=containers
for service in db app; do
    id=$("${compose[@]}" ps -q "$service")
    [[ "$(docker inspect --format '{{.State.Health.Status}}' "$id")" == healthy ]]
done
id=$("${compose[@]}" ps -a -q migrate)
[[ "$(docker inspect --format '{{.State.Status}}:{{.State.ExitCode}}' "$id")" == exited:0 ]]

phase=smoke
python3 smoke.py "$revision" smoke.json
phase=accept
if [[ "$candidate" != "$current" ]]; then
    printf '%s\n%s\n' "$candidate" "$current" > accepted.tmp
    mv -f accepted.tmp accepted
fi
rm -f attempted
printf 'Accepted %s\n' "$candidate"
