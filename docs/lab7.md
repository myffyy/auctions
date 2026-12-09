# ЛР7: управление конфигурацией и воспроизводимая инфраструктура

## 1. Что сделано

Добавлен Ansible-контур `ansible/` для двух окружений приложения Auctions:

| Окружение | Узел | IP | Приложение |
| --- | --- | --- | --- |
| staging | `staging` | `192.168.64.33` | `127.0.0.1:18060` |
| production | `production` | `192.168.64.35` | `127.0.0.1:18080` |

Оба узла — чистые Debian 12 (aarch64). Ansible устанавливает пакеты, создаёт
пользователей и каталоги, настраивает SSH, UFW, Docker, шаблоны конфигурации,
systemd-сервис, применяет миграции и проверяет приложение.

Образ приложения не пересобирается на сервере: используется закреплённый digest
`ghcr.io/myffyy/auctions@sha256:5c4152bf386c2238a220c2925eb3458dee1177fae51aa73e42f4dec2c9cc08d7`.
Ревизия приложения — `3be5677ea725051ca5c88896b5ef455d77f2ebc0`.

## 2. Структура

```text
ansible/
  ansible.cfg
  requirements.txt / requirements.yml
  .ansible-lint / .yamllint
  playbooks/group_vars/all/common.yml
  inventories/staging/... / inventories/production/...
  playbooks/bootstrap.yml
  playbooks/site.yml
  playbooks/verify.yml
  roles/common / ssh / firewall / docker / app / verify
  scripts/check_idempotence.py
  README.md
Jenkinsfile.infra
.github/workflows/infra.yml
```

Подробное описание ролей, переменных и эксплуатации — в
[ansible/README.md](../ansible/README.md).

## 3. Разделение настроек

- общие: `playbooks/group_vars/all/common.yml`;
- окружественные: `inventories/<env>/group_vars/all/env.yml`;
- узловые: `inventories/<env>/host_vars/<host>.yml`;
- секретные: `inventories/<env>/group_vars/all/vault.yml`.

Окружения различаются портом, именем БД, уровнем логирования, ставкой комиссии,
лимитами ресурсов и секретами. Staging использует `COMMISSION_RATE=10.00` и
`LOG_LEVEL=DEBUG`, production — `COMMISSION_RATE=12.50` и `LOG_LEVEL=INFO`.

## 4. Секреты

Файлы `vault.yml` зашифрованы Ansible Vault. В репозитории нет открытых паролей
или GHCR-токена. Пароль vault хранится вне Git:

```text
~/.config/auctions/lr7-vault-pass
```

В Jenkins используется credential `auctions-lr7-vault-password`, приватный ключ —
`auctions-lr7-ssh-key`. Задачи с секретами помечены `no_log: true`. Обычный
поиск секретов `make secrets-check` остаётся обязательным.

## 5. Подготовка чистой машины

`playbooks/bootstrap.yml` устанавливает Python, sudo и SSH, создаёт пользователя
`ansible`, добавляет публичный ключ и ограниченный sudoers. Дальше `site.yml`
выполняет полную настройку. Для стенда базовые VM были установлены как Debian 12
minimal; повторная проверка выполняется клонированием базовой VM и запуском
playbook без ручных действий.

## 6. Проверка после применения

`playbooks/verify.yml` проверяет:

- systemd-сервис `auctions-<env>.service`;
- контейнеры `app` и `db`: health, non-root пользователи;
- `GET /health` и `GET /version`;
- вход администратора через настоящую БД;
- действующее значение `COMMISSION_RATE`;
- отсутствие публикации PostgreSQL и прямого порта приложения;
- UFW: active, default deny incoming, нет правила `5432`;
- SSH: `permitrootlogin no`, `passwordauthentication no`, `allowusers ansible`;
- права `app.env` (`0600`, root) и `authorized_keys` (`0600`, ansible).

Успешный прогон staging:

```text
PLAY RECAP
staging : ok=23 changed=0 unreachable=0 failed=0
Проверка staging пройдена
Ревизия: 3be5677ea725051ca5c88896b5ef455d77f2ebc0
Health: http://127.0.0.1:18060/health
```

Успешный прогон production:

```text
PLAY RECAP
production : ok=23 changed=0 unreachable=0 failed=0
Проверка production пройдена
Health: http://127.0.0.1:18080/health
```

После перезагрузки staging сервис `auctions-staging.service` поднялся
автоматически: `systemctl is-active` вернул `active`, `/health` — `{"status":"ok"}`.
Проверка `make infra-verify ENV=staging` после reboot прошла без изменений.

## 7. Идемпотентность

Повторный запуск `site.yml` дал:

```text
staging    : ok=41 changed=0 unreachable=0 failed=0
production : ok=41 changed=0 unreachable=0 failed=0
```

Проверка автоматизирована:

```bash
make infra-idempotence ENV=staging
```

Скрипт `ansible/scripts/check_idempotence.py` читает recap Ansible и падает, если
`changed`, `failed` или `unreachable` не равны нулю.

## 8. Восстановление после ручного изменения

На staging вручную изменён `COMMISSION_RATE` на `99.99` и открыт порт `5432/tcp`.
`make infra-verify ENV=staging` завершился ошибкой на проверке firewall. После
`make infra-deploy ENV=staging` шаблон вернул `COMMISSION_RATE=10.00`, правило
`5432` удалено. Повторные `make infra-verify` и `make infra-idempotence` прошли
без изменений.

## 9. CD и согласование

- GitHub Actions `.github/workflows/infra.yml` выполняет обязательный
  `make infra-lint` на каждом PR; результат входит в required checks.
- Отдельный Jenkins-пайплайн `Jenkinsfile.infra` выполняет lint, обязательное
  подтверждение, применение, приёмку и повторный запуск без изменений.
- Применение staging и production разрешено только из `main`.
- CD в обычном `Jenkinsfile` также разрешён только для `main`; feature-ветки
  выполняют только CI и не деплоят в LR6 staging.
- Одновременные сборки запрещены.
- Изменения `ansible/**` и `Jenkinsfile.infra` защищены `.github/CODEOWNERS`.
- Перед применением Jenkins запрашивает `input` у `myffy` или `nast2007`.

## 10. Требования к инфраструктурному коду

| Требование | Как выполнено |
| --- | --- |
| Нет лишних портов | наружу только SSH; приложение на loopback; PostgreSQL без host-порта; UFW удаляет `5432` |
| Минимальные права | root SSH и пароли запрещены; `auctions` без shell; контейнеры non-root; `no-new-privileges`, `cap_drop` для app/migrate |
| Нет необъяснимых shell-команд | используются модули; пять read-only/миграционных `command` обоснованы в `ansible/README.md` |
| Повторяемость | закреплены Ansible, коллекции, Docker CE, Compose, postgres и app digest; проверка `changed=0` |
| Секреты не в Git | Ansible Vault, пароль вне репозитория, CI credentials |
| Согласование | CODEOWNERS + Jenkins input + branch protection |

## 11. Ограничения

- базовая VM Debian 12 устанавливается один раз; клоны настраиваются полностью
  кодом;
- статические IP и hostname задаются при клонировании, чтобы смена сети не
  обрывала текущую SSH-сессию;
- версии Docker закреплены для Debian 12 arm64;
- Docker и UFW не являются полностью независимыми; поэтому приложение и БД
  слушают только loopback/внутреннюю сеть, а лишние правила UFW удаляются;
- откат данных БД не автоматизирован: миграции применяются вперёд.
