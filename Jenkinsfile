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
                script {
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
            when { expression { params.RELEASE_ACTION == 'AUTO' } }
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
        stage('Наблюдаемость') { steps { sh 'make obs-check' } }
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
            // Ветки feature/* выполняют только CI. Релиз и staging-деплой — только из main.
            when { allOf { not { changeRequest() }; not { buildingTag() }; branch 'main' } }
            stages {
                stage('Подтверждение выпуска') {
                    when { expression { params.RELEASE_ACTION == 'AUTO' } }
                    steps {
                        timeout(time: 15, unit: 'MINUTES') {
                            input message: "Опубликовать и развернуть на staging образ из ветки ${env.BRANCH_NAME}?", ok: 'Выпустить'
                        }
                    }
                }
                stage('Публикация') {
                    when { expression { params.RELEASE_ACTION == 'AUTO' } }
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
                stage('Развёртывание через Ansible и приёмка') {
                    steps {
                        withCredentials([
                            string(credentialsId: 'auctions-lr7-vault-password', variable: 'VAULT_PASSWORD'),
                            sshUserPrivateKey(credentialsId: 'auctions-lr7-ssh-key', keyFileVariable: 'INFRA_KEY', usernameVariable: 'INFRA_USER')
                        ]) {
                            withEnv([
                                "ANSIBLE_VAULT_PASSWORD_FILE=${WORKSPACE}/reports/.vault-pass",
                                "ANSIBLE_PRIVATE_KEY_FILE=${INFRA_KEY}"
                            ]) {
                                sh(label: 'Подготовить временный vault-пароль', script: '''
                                    set -euo pipefail
                                    mkdir -p reports
                                    printf '%s' "$VAULT_PASSWORD" > reports/.vault-pass
                                    chmod 600 reports/.vault-pass
                                ''')
                                script {
                                try {
                                    sh(label: 'Выкладка на staging и production с проверкой', script: '''#!/usr/bin/env bash
set -euo pipefail
mkdir -p reports
sha=$(git rev-parse HEAD)
case "${RELEASE_ACTION:-AUTO}" in
    AUTO)
        digest=$(cat reports/release-digest.txt)
        [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]
        revision="$sha"
        image="ghcr.io/myffyy/auctions@$digest"
        extra="-e app_image=$image -e app_revision=$revision"
        ;;
    DEPLOY_TAG)
        [[ "$RELEASE_TAG" =~ ^[0-9a-f]{40}$ ]]
        revision="$RELEASE_TAG"
        extra="-e app_image=ghcr.io/myffyy/auctions:$revision -e app_revision=$revision"
        ;;
    ROLLBACK)
        extra=""
        ;;
    *) exit 1 ;;
esac
make infra-setup
for environment in staging production; do
    make infra-deploy ENV="$environment" INFRA_EXTRA_ARGS="$extra"
    make infra-verify ENV="$environment" INFRA_EXTRA_ARGS="$extra"
done
''')
                                } finally {
                                    sh(label: 'Удалить временный vault-пароль', script: 'rm -f reports/.vault-pass')
                                }
                                }
                            }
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
