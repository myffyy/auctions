# ЛР8: наблюдаемость, диагностика и итоговый процесс

## 1. Что добавлено

### Структурированные журналы (`src/auctions/observability.py`)

- JSON-вывод в stdout для приложения и uvicorn; access-лог uvicorn отключён,
  HTTP-запросы пишет middleware `observe_request`.
- Поля записи: `timestamp`, `level`, `event` (тип события: `http_request`,
  `unhandled_error`, `readiness_check`, `auth_login`, `sale_registered`,
  `application_startup`/`application_shutdown`), `route` (шаблон маршрута, для
  404 — `unmatched`), `status`, `result` (`success`/`client_error`/`server_error`),
  `request_id`, `method`, `duration_ms`, `error_type`.
- `X-Request-ID`: принимается от клиента (с проверкой формата) или
  генерируется; возвращается в ответе и попадает во все записи запроса.
- Редакция секретов: ключи `password`/`secret`/`token`/`authorization`/`cookie`/
  `session`/`database_url` маскируются; значения секретов из настроек и пароли
  в URL и строках `password=...` вычищаются из сообщений; исключения пишутся
  только типом ошибки (`error_type`), без текста и стектрейса с параметрами.
- Тесты: `tests/test_observability.py` (request_id, отсутствие query/path в
  логах, редакция секретов, ошибка 500 без секрета, неуспешный вход без пароля).

### Метрики приложения

- `http_requests_total{method,route,status}` — запросы;
- `http_request_errors_total{method,route,class}` — ошибки 4xx/5xx;
- `http_request_duration_seconds{method,route}` — histogram времени ответа;
- `app_build_info{revision}` — состояние/версия приложения;
- `app_ready`, `db_up` — готовность и доступность БД (фоновая проверка каждые 15 с);
- предметные: `auctions_sales_completed_total`, `auctions_sales_amount_total`,
  `auctions_commission_total`.
- `/metrics` отдаётся отдельным HTTP-сервером на `METRICS_PORT=8001`; в Compose
  порт публикуется как `{{ ansible_host }}:18061`, доступ ограничен UFW с узла
  мониторинга. `/health` остаётся liveness, `/ready` проверяет `SELECT 1`.
- Метрики подключены как зависимость `prometheus-client==0.26.0`.

### Стек наблюдаемости (`observability/`)

| Компонент | Назначение |
| --- | --- |
| Prometheus | сбор метрик приложений, postgres_exporter, node_exporter, cAdvisor |
| Alertmanager | маршрутизация алертов |
| alert-sink | webhook-приёмник Alertmanager, `GET /alerts` (история), `/data/alerts.jsonl` |
| Grafana | дашборд, провижининг datasource и dashboard из репозитория |
| Loki + Promtail | сбор JSON-журналов контейнеров (staging и production) |
| postgres_exporter | метрики БД (в compose приложения) |

Центральный узел — production (`192.168.64.35`, `obs_server: true`); на обоих
узлах роль `observability` разворачивает агент (node_exporter, cAdvisor,
Promtail), на production — центральный стек. Grafana (3000), Prometheus (9090),
Alertmanager (9093), alert-sink (5005) слушают `127.0.0.1`; Loki — 3100 с UFW
только из лабораторной сети. Секрет Grafana хранится в Ansible Vault
(`vault_grafana_admin_password`) и в `/opt/auctions-monitoring/.env` (0600).

### Дашборд и оповещения

`observability/grafana/dashboards/auctions.json` — 24 панели: доступность
приложений/готовность/БД/цели, RPS, ошибки 5xx и их доля, p95/p99, CPU, память,
свободное место, перезапуски, память к лимиту, продажи, сумма продаж, комиссия,
журналы JSON и ошибки/предупреждения. Переменная `environment` фильтрует
окружение.

Правила (`observability/prometheus/alerts.yml`, 11 правил): `AppDown`,
`AppNotReady`, `DbDown`, `TargetsDown`, `HighErrorRate`, `HighLatency`,
`HighClientErrorRate`, `DiskSpaceLow`, `DiskWillFillIn4Hours`,
`ContainerMemoryNearLimit`, `ContainerRestarted`. У каждого есть `severity`,
`component`, аннотации и ссылка на `docs/lr8-runbook.md`.

### Инструкция

`docs/lr8-runbook.md`: доступ к Grafana/Prometheus/Alertmanager через SSH-туннель,
порядок диагностики, команды узлов и разборы всех 10 сценариев защиты.

## 2. Конфигурация и проверки в репозитории

- `observability/` — compose, Prometheus, Alertmanager, Loki, Grafana, alert-sink,
  agent compose; `ansible/roles/observability` — развёртывание и шаблоны;
- `Makefile`: `make obs-check` (`scripts/check_observability.py`,
  `scripts/check_healthcheck.py`, `promtool check rules/config`),
  `make obs-up`/`obs-down`; `INFRA_EXTRA_ARGS` для деплоя ревизии;
- `.github/workflows/observability.yml` — `obs-check` на PR и main;
- `Jenkinsfile`: этап «Наблюдаемость» (`make obs-check`) в CI; CD на main
  публикует образ, затем разворачивает staging и production через Ansible с
  проверкой (`make infra-deploy` + `make infra-verify`);
- `CODEOWNERS`: `/observability/`, `/ansible/`, `/scripts/`, `Jenkinsfile` и
  другие критические файлы требуют согласования CODEOWNERS.

## 3. Изменения и процесс

| Задача | Ветка | PR | Содержание |
| --- | --- | --- | --- |
| #61 | `feat/lr8-app-observability` | #62 | журналы, request_id, редакция секретов, метрики, `/ready`, тесты |
| #63 | `feat/lr8-observability-stack` | #64 | стек наблюдаемости, Ansible-роль, дашборд, алерты, runbook, CI |
| #65 | `feat/lr8-sales-summary` | #68 | финальное изменение: `GET /sales/summary`, `auctions_sales_amount_total`, панель |
| #66 | `fix/lr8-post-incident-healthcheck` | #67 | после инцидента: healthcheck по `/ready`, тест, проверка CI |

Все PR проходят GitHub Actions (`container-check`, `infra-lint`, `obs-check`),
Jenkins CI (`ci/jenkins-pr`), доверенный `jenkins-gate`, затем одобрение
CODEOWNERS и слияние в защищённую `main`. Изменения критических файлов
(`tests/`, `Makefile`, `pyproject.toml`, `uv.lock`, `Jenkinsfile`, `scripts/`,
`ansible/`, `observability/`) видны в PR и требуют независимого согласования.

Финальное изменение (#65): `GET /sales/summary` возвращает администратору
`sales_count`, `total_sales`, `total_commission`; регистрация продажи
увеличивает `auctions_sales_amount_total`. Тесты — `tests/test_sales_summary.py`.

Локальные проверки перед PR: `make quality`, `make sast`, `make test`,
`make test-mutations`, `make check-migrations`, `make check-backup`,
`make obs-check`, `make secrets-check`, `make infra-lint`.

## 4. Состояние до и после выпуска

Артефакты находятся в `reports/lr8/before/` и `reports/lr8/after/`:

- до: ревизия `3be5677…`, есть только `/health`, нет `/ready`, `/metrics`,
  журналы неструктурированы, мониторинг отсутствует (`before/baseline.md`);
- после: ревизия `5a15bec…` на staging и production (образ `ghcr.io/myffyy/auctions@sha256:dc651454…` из основной ветки), `/ready` 200,
  `/sales/summary` 200, метрики отдаются, 11 целей Prometheus `up`,
  дашборд из 24 панелей загружен, журналы в Loki, активных алертов 0
  (`after/summary.md`, `after/evidence.txt`, `after/grafana.txt`,
  `after/prometheus_targets.json`, `after/app-*.txt`).

## 5. Инцидент и улучшение процесса

Сценарий: остановка БД staging. Обнаружено через `DbDown`/`AppNotReady`
(21:45:04 UTC), webhook доставлен в 21:45:14; причина подтверждена метриками
(`app_ready=0`, `db_up=0`) и журналами `readiness_check` с `OperationalError`;
восстановление — запуск `db`, алерты сняты в 21:46:14. Полная хронология и
доказательства — `reports/lr8/incident/incident.md`.

Выявленный пробел: контейнер оставался `healthy`, т.к. healthcheck смотрел на
`/health`. После инцидента (PR #67): healthcheck переведён на `/ready`, добавлен
тест `test_readiness_failure_updates_state_metrics`, проверка
`scripts/check_healthcheck.py` в `make obs-check`/CI, алерт `AppNotReady`,
раздел профилактики в runbook. Повторная проверка: при остановленной БД
контейнер стал `unhealthy`, после запуска БД — `healthy`, алерты разрешились.

## 6. Сценарии защиты

| № | Сценарий | Как показать | Обнаружение | Восстановление |
| --- | --- | --- | --- | --- |
| 1 | Остановка БД | `docker compose stop db` на staging | `AppNotReady`, `DbDown`, `/ready` 503, `readiness_check_failed` | `docker compose start db`, ждать `app_ready=1` |
| 2 | Неверная конфигурация | испортить переменную в `app.env`/`env.yml` | `AppDown`, `ContainerRestarted`, ошибка в журнале `app` | исправить через Ansible/Vault, `systemctl restart` |
| 3 | Нехватка места | заполнить диск/уменьшить квоту | `DiskSpaceLow`, `DiskWillFillIn4Hours`, панель диска | очистка образов/журналов, расширение диска |
| 4 | Перезапуск контейнера | `docker restart auctions-staging-app-1` | `ContainerRestarted`, счётчик start time | устранить причину, `systemctl restart` |
| 5 | Превышение памяти | `stress`/уменьшить лимит в `env.yml` | `ContainerMemoryNearLimit`, `OOMKilled`, `HighLatency` | поднять лимит через PR+Ansible или исправить утечку |
| 6 | Ошибка новой версии | выпустить/включить дефект | `HighErrorRate`/`HighLatency`, журналы по `request_id` | откат на предыдущий `app_image`/`app_revision` |
| 7 | Нарушение прав | `chmod 644 app.env`, неверный вход | `HighClientErrorRate`, `auth_login` failure | вернуть права через Ansible, проверить вход |
| 8 | Недоступный порт | закрыть 18061/9100/8080/9187 или UFW | `AppDown`/`TargetsDown`, `connection refused` | перезапуск/Ansible восстанавливает порты и UFW |
| 9 | Ошибка служебной проверки | сломать `/ready` или smoke | `make infra-verify`/smoke падает, контейнер `unhealthy` | вернуть предыдущую ревизию, проверить `/version` |
| 10 | Утечка секрета в журнал | добавить `password=` в лог | `secrets-check`/тесты редакции, поиск в Loki | отозвать секрет, исправить редакцию и тест |

## 7. Барьеры против непроверенных изменений

- **Автоматические:** защита `main` и обязательные проверки
  `container-check`, `ci/jenkins-pr`, `jenkins-gate`, `infra-lint`, `obs-check`;
  Gitleaks (`make secrets-check`), Bandit/Semgrep (`make sast`), Trivy для
  зависимостей и образа, контроль миграций, резервного копирования и
  контейнерного цикла; тесты и мутационная проверка; `promtool` для правил;
  проверка healthcheck; приёмка после деплоя (`make infra-verify`); при
  падении проверки релиз считается неуспешным; `Jenkinsfile` CD запускает
  доставку только из `main` после ручного подтверждения.
- **Организационные:** задача → ветка → PR с описанием → независимое
  одобрение CODEOWNERS → слияние → выпуск; запрет прямых пушей в `main`;
  изменения критических файлов (тесты, Makefile, зависимости, Jenkinsfile,
  Ansible, observability) видны в PR и требуют согласования; журнал инцидента
  и обязательное изменение процесса после него.

## 8. Запуск и демонстрация

```bash
# Проверка конфигурации наблюдаемости (без доступа к VM)
make obs-check

# Локальные проверки проекта
make verify

# Применение конфигурации (из main, через Jenkins auctions-infra или вручную)
make infra-deploy ENV=staging
make infra-verify ENV=staging
make infra-deploy ENV=production
make infra-verify ENV=production

# Доступ к интерфейсам мониторинга
ssh -i ~/.ssh/auctions-lr7-ansible -o UserKnownHostsFile=ansible/known_hosts \
  -L 3000:127.0.0.1:3000 -L 9090:127.0.0.1:9090 -L 9093:127.0.0.1:9093 \
  -L 5005:127.0.0.1:5005 ansible@192.168.64.35
```
