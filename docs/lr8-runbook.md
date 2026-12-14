# ЛР8: инструкция диагностики и восстановления

## Доступ к наблюдаемости

Центральный узел — production (`192.168.64.35`). Grafana, Prometheus,
Alertmanager и приёмник оповещений слушают только `127.0.0.1`. Для доступа с
рабочего компьютера откройте SSH-туннель:

```bash
ssh -i ~/.ssh/auctions-lr7-ansible -o UserKnownHostsFile=ansible/known_hosts \
  -L 3000:127.0.0.1:3000 -L 9090:127.0.0.1:9090 -L 9093:127.0.0.1:9093 \
  -L 5005:127.0.0.1:5005 ansible@192.168.64.35
```

| Адрес | Назначение |
| --- | --- |
| http://localhost:3000 | Grafana, дашборд «Auctions — наблюдаемость, нагрузка и ресурсы» |
| http://localhost:9090 | Prometheus: выражения, цели, правила |
| http://localhost:9093 | Alertmanager: активные оповещения |
| http://localhost:5005/alerts | Приёмник webhook: последние доставленные оповещения |
| http://192.168.64.33:18061/metrics | метрики staging (только из лабораторной сети) |
| http://192.168.64.35:18061/metrics | метрики production (только из лабораторной сети) |

Пароль администратора Grafana хранится в Ansible Vault
(`vault_grafana_admin_password`) и в файле `/opt/auctions-monitoring/.env`
на production с правами `0600`.

### Порядок диагностики

1. **Оповещение.** Откройте Alertmanager или `GET /alerts` приёмника: имя
   правила, окружение, компонент, время срабатывания.
2. **Панель.** В Grafana посмотрите ряд «Доступность», затем «Нагрузка и
   ошибки», «Ресурсы» и предметную метрику.
3. **Журналы.** В панели «Журналы приложения (JSON)» найдите записи по
   `request_id` из ответа или по уровню `ERROR`/`WARNING`. Поля записи:
   `timestamp`, `level`, `event`, `route`, `status`, `result`, `duration_ms`,
   `request_id`.
4. **Компонент.** Проверьте, какие цели живы:
   ```bash
   curl -s 'http://localhost:9090/api/v1/query?query=up'
   ```
   Цели: `auctions-staging-app`, `auctions-production-app`, `node`, `cadvisor`,
   `postgres`. Отдельно проверьте `app_ready` и `db_up`.
5. **Восстановление.** Выполните шаги из раздела ниже и подтвердите:
   оповещение перешло в `resolved`, панель зелёная, `/ready` возвращает
   `{"status":"ready"}`, `/version` совпадает с ожидаемой ревизией.

Команды на узлах (через `ssh -i ~/.ssh/auctions-lr7-ansible ansible@<узел>`):

```bash
sudo docker compose --env-file /etc/auctions-<env>/app.env \
  -f /opt/auctions-<env>/compose.yml ps
sudo docker compose --env-file /etc/auctions-<env>/app.env \
  -f /opt/auctions-<env>/compose.yml logs --tail=100 app
sudo journalctl -u auctions-<env> -n 50 --no-pager
curl -s http://127.0.0.1:<app_port>/health; echo
curl -s http://127.0.0.1:<app_port>/ready; echo
curl -s http://192.168.64.35:18061/metrics | grep -E 'app_ready|db_up|http_request_errors_total'
```

Порты приложений: staging — `18060`, production — `18080`.

---

## 1. Остановка базы данных

**Обнаружение.** Алерты `AppNotReady` (`app_ready == 0`) и `DbDown`
(`db_up == 0`), рост доли `5xx` (`HighErrorRate`). На панели «База данных
доступна» — 0.

**Диагностика.**

- В журналах приложения события `http_request` со `status: 500` и
  `result: server_error`; `readiness_check_failed` с `error_type`.
- `docker compose ps` показывает контейнер `db` остановленным или
  `unhealthy`.
- `docker compose logs db` содержит причину остановки.

**Восстановление.**

```bash
cd /opt/auctions-staging   # или /opt/auctions-production
sudo docker compose --env-file /etc/auctions-staging/app.env -f compose.yml up -d db
sudo docker compose --env-file /etc/auctions-staging/app.env -f compose.yml ps
```

Если база повреждена — восстановить резервную копию по `docs/backup.md` до
запуска приложения. После старта БД приложение само восстанавливает
готовность в течение 15 секунд (фоновая проверка) либо после запроса `/ready`.

**Проверка.** `app_ready == 1`, `db_up == 1`, алерты `resolved`, `GET /ready`
возвращает 200.

## 2. Неверная конфигурация

**Обнаружение.** Контейнер приложения перезапускается или не стартует:
`AppDown` (`up == 0`), `ContainerRestarted`. В журналах `app` —
`application_startup` отсутствует, есть ошибка валидации настроек.

**Диагностика.**

- `docker compose config --quiet` — синтаксис Compose.
- `docker compose logs app` — текст ошибки Pydantic/переменных окружения.
- `systemctl status auctions-<env>` — код выхода `ExecStartPre`.
- Сравните `/etc/auctions-<env>/app.env` с ожидаемыми значениями из
  `ansible/inventories/<env>/group_vars/all/env.yml` и Vault.

**Восстановление.** Исправить переменную в `env.yml`/Vault и применить
конфигурацию через Ansible (`make infra-deploy ENV=<env>`), либо вручную
исправить `app.env` и выполнить `sudo systemctl restart auctions-<env>`.
Не редактируйте секреты в Git.

**Проверка.** `systemctl is-active auctions-<env>` — `active`,
`/version` = ожидаемая ревизия, `app_build_info` обновилась.

## 3. Нехватка места на диске

**Обнаружение.** Алерты `DiskSpaceLow` (меньше 15% свободно) и
`DiskWillFillIn4Hours`. На панели «Свободное место на диске» — падение.

**Диагностика.**

```bash
df -h /
sudo du -xh --max-depth=1 /var/lib/docker /var/log /opt 2>/dev/null | sort -h | tail
sudo docker system df
```

**Восстановление.** Очистить безопасные артефакты: старые образы и
остановленные контейнеры (`sudo docker image prune -a`), ротацию журналов
(`sudo journalctl --vacuum-size=200M`), старые отчёты в `/home/ansible`.
Не удаляйте volume `db-data`. Если места по-прежнему мало — расширить диск VM.

**Проверка.** Свободно больше 15%, прогноз `predict_linear` положительный,
алерты сняты.

## 4. Перезапуск контейнера

**Обнаружение.** Алерт `ContainerRestarted`
(`changes(container_start_time_seconds[15m]) > 0`), на панели «Перезапуски
контейнеров» — рост, возможен кратковременный `AppDown`.

**Диагностика.**

```bash
sudo docker inspect --format '{{.Name}} restarts={{.RestartCount}} exit={{.State.ExitCode}} oom={{.State.OOMKilled}}' $(sudo docker ps -aq)
sudo docker compose -f /opt/auctions-staging/compose.yml logs --tail=100 app
sudo journalctl -u auctions-staging -n 50 --no-pager
```

Причина в журналах: `OOMKilled` → раздел 5; ошибка конфигурации → раздел 2;
ручной перезапуск → зафиксировать в журнале инцидента.

**Восстановление.** Устранить причину (лимит памяти, конфигурация) и
перезапустить сервис: `sudo systemctl restart auctions-<env>`. Убедиться, что
`RestartCount` не растёт.

**Проверка.** `/health` 200, `/ready` 200, `app_ready == 1`, счётчик
перезапусков стабилен 15 минут.

## 5. Превышение ограничения памяти

**Обнаружение.** Алерт `ContainerMemoryNearLimit` (рабочий набор > 90% лимита),
рост `HighLatency`, возможен перезапуск с `OOMKilled` и `ContainerRestarted`.

**Диагностика.** Панели «Память контейнеров» и «Память к лимиту»; проверьте
`container_memory_working_set_bytes{name=~".*auctions-.*"}` и
`container_oom_events_total`. В логах — рост времени ответа, ошибки 5xx.

**Восстановление.** Временно увеличить `app_memory_limit` в
`ansible/inventories/<env>/group_vars/all/env.yml` и применить роль `app`
(`make infra-deploy ENV=<env>`), либо перезапустить сервис, если утечка
прогрессирует. Долгосрочно — исправить утечку в коде.

**Проверка.** Память ниже 90% лимита, отсутствуют `OOMKilled`, p95 вернулся к
норме.

## 6. Ошибка новой версии

**Обнаружение.** После выпуска срабатывает `HighErrorRate` или `HighLatency`;
`/version` показывает новую ревизию; панель ошибок растёт.

**Диагностика.**

- Найдите `request_id` упавшего запроса и его записи в Loki: `route`,
  `status`, `result`, `error_type`.
- Сравните `app_build_info{revision}` с предыдущим релизом.
- Проверьте, что smoke-проверка после деплоя не прошла.

**Восстановление.** Вернуть предыдущую ревизию:
`ansible/inventories/<env>/group_vars/all/env.yml` содержит `app_image` и
`app_revision`; верните предыдущие значения через PR и `make infra-deploy
ENV=<env>`, либо выполните ручной откат прошлым digest. После отката
проверьте `/version`.

**Проверка.** Доля 5xx ниже порога, p95 в норме, алерт снят, `/version`
соответствует возвращённой ревизии.

## 7. Нарушение прав доступа

**Обнаружение.** Рост 4xx, алерт `HighClientErrorRate`; на панели ошибок —
всплеск 401/403. В журналах события `auth_login` с `result: failure` и
причина `invalid_credentials`, либо ответы 403 на маршрутах.

**Диагностика.**

- `docker compose logs app | grep auth_login`.
- Проверить права на `/etc/auctions-<env>/app.env` (`0600 root:root`),
  владельца `app_data_dir`, членство пользователя `ansible` в sudo.
- `ufw status verbose`, `sshd -T`.

**Восстановление.** Вернуть права: `sudo chmod 600
/etc/auctions-<env>/app.env`, `sudo chown root:root ...`, `sudo chmod 600
/home/ansible/.ssh/authorized_keys`; при необходимости переприменить роль
`common`/`ssh`/`app` через Ansible.

**Проверка.** Нет массовых 401/403, вход администратора успешен, права
соответствуют `roles/verify`.

## 8. Недоступный порт

**Обнаружение.** `AppDown` или `TargetsDown`: Prometheus не может опросить
`192.168.64.33:18061`, `:9100`, `:8080`, `:9187` или порт приложения.
`curl: connection refused`.

**Диагностика.**

```bash
sudo ss -ltnp | grep -E ':(18060|18061|9100|8080|9187)\b'
sudo ufw status numbered
sudo docker ps --format '{{.Names}} {{.Status}} {{.Ports}}'
```

Проверьте, что контейнер запущен, порт слушается на адресе узла, а UFW
разрешает подключение только с `192.168.64.35`. Docker публикует порты в
обход UFW, поэтому привязка идёт к `192.168.64.x`, а не к `0.0.0.0`.

**Восстановление.** Перезапустить контейнер/сервис, при необходимости
переприменить роль `observability` или `app` (Ansible восстановит порты и
правила UFW). Не открывайте порты для всей сети.

**Проверка.** `curl http://<узел>:<порт>/metrics` отвечает 200, все цели
Prometheus `up == 1`, алерт снят.

## 9. Ошибка служебной проверки

**Обнаружение.** `infra-verify`/smoke падает после выпуска: `/version` не
совпадает, `/ready` 503, контейнер `unhealthy`, неверная ревизия. Выпуск
считается неуспешным.

**Диагностика.**

```bash
curl -s http://127.0.0.1:<app_port>/version; echo
curl -s http://127.0.0.1:<app_port>/ready; echo
sudo docker inspect --format '{{.State.Health.Status}}' $(sudo docker ps -q --filter name=auctions-<env>-app)
sudo docker compose -f /opt/auctions-<env>/compose.yml logs --tail=100 migrate app
```

**Восстановление.** Если образ не прошёл приёмку — вернуть предыдущий
`app_image`/`app_revision` (раздел 6). Если миграция упала — разобрать журнал
`migrate`, восстановить БД из резервной копии и повторить выпуск.

**Проверка.** `make infra-verify ENV=<env>` завершается успешно, `/version`
совпадает с `app_revision`.

## 10. Утечка секрета в журнал

**Обнаружение.** `make secrets-check` (Gitleaks) находит секрет в изменении;
тесты `test_redaction_masks_secret_keys_and_values` и
`test_formatter_masks_settings_secrets` падают; в Loki найдена запись с
`password=`/`token=`/`DATABASE_URL` с паролем.

**Диагностика.**

- Запустите `make secrets-check` и `make obs-check`.
- Проверьте, какие поля попали в запись: используются ли `extra` только с
  безопасными полями, не логируется ли `request.headers`/query/`str(settings)`.
- В Loki: `{job="docker"} |~ "(?i)(password|secret|token|authorization)="`.

**Восстановление.** Немедленно отозвать/заменить скомпрометированный секрет
(пароль БД, `SESSION_SECRET`, пароль администратора, токен registry) в
Vault и переприменить конфигурацию. Очистить затронутые журналы/индексы.
Исправить код: добавить ключ в `_SECRET_KEY_RE` и тест на редакцию.

**Проверка.** `make secrets-check` и `make obs-check` зелёные, в новых
записях журнала секретов нет, старый секрет недействителен.

---

## Профилактика после инцидента

После инцидента с остановкой БД в процесс добавлены: переход healthcheck
контейнера на `/ready`, тест готовности при недоступной БД, проверка CI
`scripts/check_healthcheck.py` (healthcheck должен обращаться к `/ready`) и
алерт `AppNotReady`. Это позволяет обнаружить проблему до того, как она
повлияет на пользователей, и не принять конфигурацию с недостаточной
проверкой.
