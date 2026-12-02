pipeline {
    agent { label 'auctions-ci' }
    parameters {
        choice(name: 'RELEASE_ACTION', choices: ['AUTO', 'DEPLOY_TAG', 'ROLLBACK'], description: 'Режим выпуска staging')
        string(name: 'RELEASE_TAG', defaultValue: '', description: 'Полный SHA коммита для DEPLOY_TAG')
    }
    options { skipDefaultCheckout(); timestamps(); timeout(time: 90, unit: 'MINUTES'); disableConcurrentBuilds(); buildDiscarder(logRotator(daysToKeepStr: '14')) }
    stages {
        stage('Режим выпуска') {
            steps {
                deleteDir()
                checkout scm
                script {
                    env.NEGATIVE_CASE = fileExists('.lr6-negative-case') ? readFile('.lr6-negative-case').trim() : ''
                    if (env.NEGATIVE_CASE) {
                        currentBuild.description = "Негативный сценарий: ${env.NEGATIVE_CASE}"
                    }
                    if (params.RELEASE_ACTION != 'AUTO' && (env.CHANGE_ID || env.TAG_NAME)) {
                        error('Ручной выпуск запускается из сборки ветки, а не PR или Git-тега')
                    }
                    if (params.RELEASE_ACTION == 'DEPLOY_TAG' && !(params.RELEASE_TAG ==~ /[0-9a-f]{40}/)) {
                        error('RELEASE_TAG должен содержать полный SHA коммита')
                    }
                }
            }
        }
        stage('CI') {
            when { expression { params.RELEASE_ACTION == 'AUTO' && !env.NEGATIVE_CASE } }
            stages {
        stage('Подготовка') {
            steps {
                checkout scm
                script { env.CI_DB = 'auctions-ci-' + java.util.UUID.randomUUID().toString() }
                sh(label: 'Подготовка PostgreSQL и установка зависимостей', script: '''
                set -eu
                mkdir -p reports
                docker run -d --name "$CI_DB" -p 127.0.0.1::5432 -e POSTGRES_PASSWORD=ci-test-only postgres:14-alpine
                i=0
                until docker exec "$CI_DB" pg_isready -U postgres; do
                    i=$((i+1)); [ "$i" -lt 60 ] || exit 1; sleep 1
                done
                uv sync --locked
            ''')
                script {
                    def port = sh(label: 'Определение порта PostgreSQL', script: 'docker port "$CI_DB" 5432 | head -n 1 | cut -d: -f2', returnStdout: true).trim()
                    env.TEST_DATABASE_URL = "postgresql+psycopg://postgres:ci-test-only@127.0.0.1:${port}/auctions_test"
                    env.SETUP_DATABASE_URL = "postgresql+psycopg://postgres:ci-test-only@127.0.0.1:${port}/postgres"
                    env.DATABASE_URL = "postgresql+psycopg://postgres:ci-test-only@127.0.0.1:${port}/auctions"
                }
            }
        }
        stage('Стиль') { steps { sh 'make quality docker-lint-check' } }
        stage('Тесты') { steps { sh 'make test test-mutations' } }
        stage('Миграции') { steps { sh 'make check-migrations' } }
        stage('Резервное копирование') { steps { sh 'make check-backup' } }
        stage('Безопасность') { steps { sh 'make sast secrets-check dependencies-check' } }
        stage('Контейнер') {
            environment {
                POSTGRES_PASSWORD = credentials('auctions-ci-postgres-password')
                SESSION_SECRET = credentials('auctions-ci-session-secret')
                ADMIN_PASSWORD = credentials('auctions-ci-admin-password')
            }
            steps { sh 'make container-check' }
        }
        stage('Сборка и анализ') {
            steps { sh(label: 'Сборка и проверка Docker-образа', script: '''
                set -eu
                SHA=$(git rev-parse HEAD)
                docker build --build-arg "RELEASE_REVISION=$SHA" --label "org.opencontainers.image.revision=$SHA" -t "auctions-ci:$SHA" .
                make image-check IMAGE="auctions-ci:$SHA"
            ''') }
        }
            }
        }
        stage('CD') {
            when { allOf { not { changeRequest() }; not { buildingTag() } } }
            stages {
                stage('Подтверждение выпуска') {
                    when { expression { params.RELEASE_ACTION == 'AUTO' && !env.NEGATIVE_CASE } }
                    steps {
                        timeout(time: 15, unit: 'MINUTES') {
                            input message: "Опубликовать и развернуть на staging образ из ветки ${env.BRANCH_NAME}?", ok: 'Выпустить'
                        }
                    }
                }
                stage('Публикация') {
                    when { expression { params.RELEASE_ACTION == 'AUTO' && !env.NEGATIVE_CASE } }
                    steps {
                        withCredentials([usernamePassword(credentialsId: 'auctions-lr6-registry-push', usernameVariable: 'REG_USER', passwordVariable: 'REG_TOKEN')]) {
                            sh(label: 'Публикация Docker-образа в GHCR', script: '''#!/usr/bin/env bash
set -euo pipefail
export DOCKER_CONFIG=$(mktemp -d)
trap 'rm -r -- "$DOCKER_CONFIG"' EXIT
sha=$(git rev-parse HEAD)
repo=ghcr.io/myffyy/auctions
printf '%s' "$REG_TOKEN" | docker login ghcr.io --username "$REG_USER" --password-stdin
docker tag "auctions-ci:$sha" "$repo:$sha"
for attempt in 1 2 3; do
    if docker push "$repo:$sha" 2>&1 | tee "reports/push-$attempt.log"; then
        break
    fi
    if [[ "$attempt" == 3 ]] || ! grep -Eqi 'TLS handshake timeout|i/o timeout|connection reset|unexpected EOF' "reports/push-$attempt.log"; then
        exit 1
    fi
    sleep "$((attempt * 10))"
done
digest=$(sed -nE 's/.* digest: (sha256:[0-9a-f]{64}) .*/\\1/p' "reports/push-$attempt.log")
[[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]
printf '%s\\n' "$digest" > reports/release-digest.txt
''')
                        }
                    }
                }
                stage('Staging и приёмка') {
                    steps {
                        withCredentials([
                            sshUserPrivateKey(credentialsId: 'auctions-lr6-staging-ssh', keyFileVariable: 'STAGING_KEY', usernameVariable: 'STAGING_USER'),
                            file(credentialsId: 'auctions-lr6-known-hosts', variable: 'STAGING_HOSTS')
                        ]) {
                            sh(label: 'Выкладка на staging и проверка', script: '''#!/usr/bin/env bash
set -euo pipefail
mkdir -p reports
if [[ -n "${NEGATIVE_CASE:-}" ]]; then
    args="negative-demo $NEGATIVE_CASE"
else
    case "${RELEASE_ACTION:-AUTO}" in
        AUTO) args="deploy $(git rev-parse HEAD) $(cat reports/release-digest.txt)" ;;
        DEPLOY_TAG) [[ "$RELEASE_TAG" =~ ^[0-9a-f]{40}$ ]]; args="deploy $RELEASE_TAG" ;;
        ROLLBACK) args=rollback ;;
        *) exit 1 ;;
    esac
fi
set +e
ssh -i "$STAGING_KEY" -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=10 \\
    -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$STAGING_HOSTS" \\
    "$STAGING_USER@192.168.64.24" "$args" |& tee reports/staging.log
status=$?
set -e
if [[ "$args" == negative* ]]; then
    grep -E '^\\|' reports/staging.log > reports/negative.md || true
fi
exit "$status"
''')
                        }
                    }
                }
            }
        }
    }
    post {
        always {
            archiveArtifacts artifacts: 'reports/**', allowEmptyArchive: true
            junit allowEmptyResults: true, testResults: 'reports/tests.xml'
            sh(label: 'Удаление тестового контейнера PostgreSQL', script: 'if [ -n "${CI_DB:-}" ]; then docker rm -f "$CI_DB" >/dev/null 2>&1 || true; fi')
        }
    }
}
