.PHONY: setup test-setup run test test-unit test-mutations quality sast format migrate check-migrations backup restore check-backup verify up down logs container-check docker-linter obs-check obs-up obs-down healthcheck-check \
	infra-setup infra-lint infra-deploy infra-verify infra-idempotence infra-check infra-vault-edit

export BACKUP_FILE

setup:
	uv sync --locked
	PYTHONPATH=src:. uv run --locked python scripts/setup.py

run:
	uv run --locked uvicorn auctions.main:app --app-dir src \
		--host "$${APP_HOST:-127.0.0.1}" \
		--port "$${APP_PORT:-8000}" \
		--reload

test-setup:
	uv sync --locked
	PYTHONPATH=src:. uv run --locked python scripts/setup.py --test

test: test-setup
	uv run --locked pytest --cov=auctions --cov-branch \
		--cov-report=term-missing --cov-report=xml:reports/coverage.xml \
		--cov-report=html:reports/htmlcov --junitxml=reports/tests.xml

test-unit:
	uv run --locked pytest tests/test_sales_unit.py tests/test_schemas.py \
		tests/test_test_configuration.py tests/test_health.py tests/test_backup_commands.py \
		--junitxml=reports/unit-tests.xml

test-mutations:
	uv run --locked python scripts/check_mutations.py

migrate:
	uv run --locked alembic upgrade head

check-migrations: test-setup
	PYTHONPATH=src:. uv run --locked python scripts/check_migrations.py

backup:
	PYTHONPATH=src:. uv run --locked python scripts/backup.py create

restore:
	PYTHONPATH=src:. uv run --locked python scripts/backup.py restore

check-backup: test-setup
	PYTHONPATH=src:. uv run --locked python scripts/check_backup.py

quality:
	uv lock --check
	uv run --locked ruff format --check .
	uv run --locked ruff check .

sast:
	mkdir -p reports
	uv run --locked bandit -r src scripts ci migrations tests/configuration.py --severity-level all \
		--confidence-level all -f json -o reports/sast.json
	uv run --locked python scripts/check_sast_report.py

format:
	uv run --locked ruff format .
	uv run --locked ruff check . --fix

verify: quality sast test test-mutations check-migrations check-backup

up:
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f

# Наблюдаемость: конфигурация проверяется без доступа к целевым узлам.
healthcheck-check:
	python3 scripts/check_healthcheck.py

obs-check: healthcheck-check
	python3 scripts/check_observability.py
	docker run --rm --entrypoint promtool -v "$(CURDIR)/observability/prometheus:/etc/prometheus:ro" prom/prometheus:v2.53.1 check rules /etc/prometheus/alerts.yml
	docker run --rm --entrypoint promtool -v "$(CURDIR)/observability/prometheus:/etc/prometheus:ro" prom/prometheus:v2.53.1 check config /etc/prometheus/prometheus.yml

obs-up:
	OBS_HOST_IP=127.0.0.1 GRAFANA_ADMIN_PASSWORD="$${GRAFANA_ADMIN_PASSWORD:?set GRAFANA_ADMIN_PASSWORD}" docker compose -f observability/compose.yml up -d

obs-down:
	docker compose -f observability/compose.yml down

container-check:
	bash scripts/container_check.sh

# Автоматические исправления Tally и последующая проверка Hadolint.
docker-linter:
	uv run --locked tally lint --fix --fix-unsafe --ignore tally/labels/no-buildx-git-overlap --ignore tally/prefer-copy-heredoc --fail-level error Dockerfile
	docker run --rm -i hadolint/hadolint:v2.12.0 < Dockerfile

# Проверки CI не изменяют исходные файлы и возвращают ненулевой код при ошибке.
.PHONY: docker-lint-check secrets-check dependencies-check image-check

docker-lint-check:
	uv run --locked tally lint --ignore tally/labels/no-buildx-git-overlap --ignore tally/prefer-copy-heredoc --fail-level error Dockerfile
	docker run --rm -i hadolint/hadolint:v2.12.0 < Dockerfile

dependencies-check:
	mkdir -p reports
	docker run --rm -v "$(CURDIR):/src:ro" -v "$(CURDIR)/reports:/reports" -v auctions-trivy-cache:/root/.cache/ aquasec/trivy:0.60.0 fs --scanners vuln --include-dev-deps --severity HIGH,CRITICAL --exit-code 1 --format json --output /reports/dependencies.json /src/uv.lock

image-check:
	@test -n "$(IMAGE)" || (echo 'Set IMAGE to the image to scan' >&2; exit 2)
	mkdir -p reports
	docker run --rm -v /var/run/docker.sock:/var/run/docker.sock -v "$(CURDIR)/reports:/reports" -v auctions-trivy-cache:/root/.cache/ aquasec/trivy:0.60.0 image --scanners vuln --severity HIGH,CRITICAL --exit-code 1 --format json --output /reports/image.json "$(IMAGE)"

secrets-check:
	python3 scripts/check_secrets.py

# Infrastructure as code. Секреты хранятся только в Ansible Vault.
ENV ?= staging
INFRA_ENV ?= $(ENV)
INFRA_DIR := ansible
INFRA_VENV := .venv-infra
INFRA_PYTHON := $(INFRA_VENV)/bin/python
INFRA_ANSIBLE := $(INFRA_VENV)/bin/ansible-playbook
INFRA_VAULT_PASSWORD_FILE ?= $(HOME)/.config/auctions/lr7-vault-pass
INFRA_EXTRA_ARGS ?=
ifneq ($(wildcard $(INFRA_VAULT_PASSWORD_FILE)),)
export ANSIBLE_VAULT_PASSWORD_FILE ?= $(INFRA_VAULT_PASSWORD_FILE)
endif
ifneq ($(wildcard $(HOME)/.ssh/auctions-lr7-ansible),)
export ANSIBLE_PRIVATE_KEY_FILE ?= $(HOME)/.ssh/auctions-lr7-ansible
endif

infra-setup:
	uv venv --clear --python 3.12 $(INFRA_VENV)
	uv pip install --python $(INFRA_PYTHON) -r $(INFRA_DIR)/requirements.txt
	cd $(INFRA_DIR) && SSL_CERT_FILE=$$(../$(INFRA_PYTHON) -m certifi) ../$(INFRA_VENV)/bin/ansible-galaxy collection install -r requirements.yml -p ./collections

infra-lint:
	cd $(INFRA_DIR) && ../$(INFRA_VENV)/bin/ansible-lint
	cd $(INFRA_DIR) && ../$(INFRA_VENV)/bin/yamllint .
	cd $(INFRA_DIR) && ../$(INFRA_VENV)/bin/ansible-playbook -i inventories/$(INFRA_ENV)/hosts.yml --syntax-check playbooks/bootstrap.yml
	cd $(INFRA_DIR) && ../$(INFRA_VENV)/bin/ansible-playbook -i inventories/$(INFRA_ENV)/hosts.yml --syntax-check playbooks/site.yml
	cd $(INFRA_DIR) && ../$(INFRA_VENV)/bin/ansible-playbook -i inventories/$(INFRA_ENV)/hosts.yml --syntax-check playbooks/verify.yml

infra-deploy:
	@mkdir -p reports
	@bash -o pipefail -c 'cd $(INFRA_DIR) && ../$(INFRA_VENV)/bin/ansible-playbook -i inventories/$(INFRA_ENV)/hosts.yml playbooks/site.yml $(INFRA_EXTRA_ARGS) 2>&1 | tee ../reports/infra-deploy-$(INFRA_ENV).log'

infra-verify:
	@mkdir -p reports
	@bash -o pipefail -c 'cd $(INFRA_DIR) && ../$(INFRA_VENV)/bin/ansible-playbook -i inventories/$(INFRA_ENV)/hosts.yml playbooks/verify.yml $(INFRA_EXTRA_ARGS) 2>&1 | tee ../reports/infra-verify-$(INFRA_ENV).log'

infra-idempotence:
	@mkdir -p reports
	@bash -o pipefail -c 'cd $(INFRA_DIR) && ../$(INFRA_VENV)/bin/ansible-playbook -i inventories/$(INFRA_ENV)/hosts.yml playbooks/site.yml $(INFRA_EXTRA_ARGS) 2>&1 | tee ../reports/infra-idempotence-$(INFRA_ENV).log'
	$(INFRA_PYTHON) $(INFRA_DIR)/scripts/check_idempotence.py reports/infra-idempotence-$(INFRA_ENV).log

infra-check: infra-deploy infra-verify infra-idempotence

infra-vault-edit:
	cd $(INFRA_DIR) && ../$(INFRA_VENV)/bin/ansible-vault edit inventories/$(INFRA_ENV)/group_vars/all/vault.yml
