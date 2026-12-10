# Ansible: воспроизводимая инфраструктура

Каталог описывает два независимых окружения приложения Auctions:

| Окружение | Узел | IP | Порт приложения | Каталог |
| --- | --- | --- | --- | --- |
| staging | `staging` | `192.168.64.33` | `127.0.0.1:18060` | `/opt/auctions-staging` |
| production | `production` | `192.168.64.35` | `127.0.0.1:18080` | `/opt/auctions-production` |

Оба узла — Debian 12. Ansible приводит чистую машину к одному и тому же
состоянию: пакеты, пользователи, SSH, firewall, Docker, каталоги, конфигурация,
systemd-сервис и проверка приложения.

## Быстрый старт

Если на чистой машине ещё нет пользователя `ansible`, сначала выполните
`playbooks/bootstrap.yml` от root или от пользователя с sudo:

```bash
cd ansible
ANSIBLE_VAULT_PASSWORD_FILE=~/.config/auctions/lr7-vault-pass \
  ../.venv-infra/bin/ansible-playbook -i inventories/staging/hosts.yml \
  playbooks/bootstrap.yml -u root -k
```

Дальше основные команды выполняются из корня репозитория:

```bash
make infra-setup
make infra-lint
make infra-deploy ENV=staging
make infra-verify ENV=staging
make infra-idempotence ENV=staging
make infra-check ENV=staging
```

Для production замените `ENV=staging` на `ENV=production`.

Пароль Ansible Vault хранится вне репозитория:

```text
~/.config/auctions/lr7-vault-pass
```

Права файла — `0600`. В CI используется Jenkins credential
`auctions-lr7-vault-password`.

Приватный SSH-ключ автоматизации хранится вне репозитория:

```text
~/.ssh/auctions-lr7-ansible
```

Публичная часть — `files/authorized_keys/ansible.pub`, host key узлов закреплены в
`known_hosts`.

## Разделение параметров

| Тип | Файл | Содержимое |
| --- | --- | --- |
| Общие | `playbooks/group_vars/all/common.yml` | пакеты, версии Docker, время, администраторы, SSH-сеть |
| Окружественные | `inventories/<env>/group_vars/all/env.yml` | порт, БД, образ, ревизия, лимиты, log level, комиссия |
| Узловые | `inventories/<env>/host_vars/<host>.yml` | имя узла и его роль |
| Секретные | `inventories/<env>/group_vars/all/vault.yml` | пароли, `SESSION_SECRET`, GHCR token |

Не добавляйте секреты в `env.yml`, `host_vars`, README или сообщения коммитов.
Файлы `vault.yml` зашифрованы целиком и начинаются с `$ANSIBLE_VAULT;1.1;AES256`.

Просмотр и изменение vault:

```bash
ANSIBLE_VAULT_PASSWORD_FILE=~/.config/auctions/lr7-vault-pass \
  ansible-vault view ansible/inventories/staging/group_vars/all/vault.yml

make infra-vault-edit ENV=staging
```

## Запуск отдельной роли

Роли размечены тегами: `common`, `ssh`, `firewall`, `docker`, `app`, `verify`.

Только Docker:

```bash
cd ansible
../.venv-infra/bin/ansible-playbook -i inventories/staging/hosts.yml \
  playbooks/site.yml --tags docker
```

Приложение вместе с обязательными зависимостями:

```bash
../.venv-infra/bin/ansible-playbook -i inventories/staging/hosts.yml \
  playbooks/site.yml --tags "common,docker,app"
```

Только проверка:

```bash
../.venv-infra/bin/ansible-playbook -i inventories/staging/hosts.yml \
  playbooks/verify.yml --tags verify
```

Готовый скрипт только для Docker:

```bash
ansible/scripts/run-docker-tag.sh staging
ansible/scripts/run-docker-tag.sh staging --list-tasks
ansible/scripts/run-docker-tag.sh production --check
```

Не запускайте `app` отдельно на чистой машине: ей нужны пользователь,
Docker и базовые пакеты из `common`/`docker`.

## Роли

- `common` — apt, пакеты, timezone, hostname, системный пользователь `auctions`
  (UID/GID 10001, `nologin`), каталоги данных;
- `ssh` — ключ пользователя `ansible`, sudoers, запрет root/паролей, ограничение
  forwarding, проверка `sshd -t`, reload;
- `firewall` — UFW, default deny incoming, SSH только из `192.168.64.0/24`,
  удаление правил для PostgreSQL и прямого порта приложения;
- `docker` — официальный Docker CE repo, закреплённые версии пакетов,
  `daemon.json`, включённый `docker.service`;
- `app` — каталоги, `app.env`, Compose, systemd unit, pull закреплённого образа,
  миграции, запуск и healthcheck;
- `verify` — приёмка приложения, контейнеров, портов, firewall, SSH и прав.

## Сетевые порты

| Порт | Где слушает | Назначение |
| --- | --- | --- |
| `22/tcp` | `0.0.0.0` | SSH, разрешён UFW только из `192.168.64.0/24` |
| `18060/tcp` | `127.0.0.1` | staging-приложение, доступ через SSH-туннель |
| `18080/tcp` | `127.0.0.1` | production-приложение, доступ через SSH-туннель |
| `5432/tcp` | сеть Docker | PostgreSQL, наружу не публикуется |

Проверка доступности с Mac:

```bash
ssh -i ~/.ssh/auctions-lr7-ansible -L 18060:127.0.0.1:18060 ansible@192.168.64.33
# затем http://127.0.0.1:18060
```

## Права

- `ansible` — SSH только по ключу и sudo для provisioning; отдельный служебный
  аккаунт автоматизации;
- `auctions` — системный пользователь без интерактивного входа, UID/GID 10001;
- контейнеры приложения — `10001:10001`, БД — `70:70`;
- `app.env` — `root:root 0600`;
- `authorized_keys` — `ansible:ansible 0600`;
- каталог конфигурации — `root:root 0750`;
- root SSH и парольный SSH запрещены.

## Идемпотентность и дрейф

Повторный запуск playbook не меняет систему. Проверка:

```bash
make infra-idempotence ENV=staging
```

Скрипт читает recap Ansible и завершается ошибкой, если `changed`, `failed` или
`unreachable` не равны нулю.

Демонстрация восстановления:

```bash
# На staging вручную изменить параметр и открыть лишний порт
ssh ansible@192.168.64.33 \
  'sudo sed -i "s/^COMMISSION_RATE=.*/COMMISSION_RATE=99.99/" /etc/auctions-staging/app.env; sudo ufw allow 5432/tcp'

make infra-verify ENV=staging    # должен завершиться ошибкой
make infra-deploy ENV=staging    # возвращает шаблон и firewall
make infra-verify ENV=staging    # проходит
make infra-idempotence ENV=staging
```

## Команды в ролях

Почти все действия выполняются модулями Ansible. Явные `command` используются
только там, где модуль не даёт нужного результата:

| Команда | Причина |
| --- | --- |
| `systemctl is-active` в `verify` | модуль `service_facts` неверно показывает oneshot-сервис |
| `ss -ltnH` в `verify` | проверка фактически опубликованных сокетов |
| `ufw status verbose` в `verify` | проверка действующих правил, а не только намерения |
| `sshd -T` в `verify` | проверка эффективной конфигурации после reload |
| `docker compose run --rm --no-deps migrate` | однократное применение Alembic-миграций, не сервис |

Для read-only команд указано `changed_when: false`. Для миграции — тоже:
повторный запуск не считается изменением конфигурации, но ошибка миграции
останавливает playbook.

## Обязательное согласование

Изменения `ansible/**` и `Jenkinsfile.infra` защищены `.github/CODEOWNERS`.
На каждом PR GitHub Actions выполняет обязательный `infra-lint`:
`ansible-lint`, `yamllint`, `--syntax-check` и проверку отсутствия открытых
секретов. Это не требует доступа к VM.

Применение Ansible (`DEPLOY`) не выполняется на PR. Оно запускается отдельным
Jenkins-job `auctions-infra` только из `main`, после `input` от `myffy` или
`nast2007`. Параллельные запуски запрещены. Feature-ветки не деплоят
инфраструктуру.

## Ограничения

- базовая Debian 12 устанавливается один раз; дальнейшие узлы создаются
  клонированием и полностью настраиваются Ansible;
- сетевые адреса и hostname задаются при клонировании, чтобы Ansible не обрывал
  SSH-сессию сменой IP;
- пакеты Docker закреплены под Debian 12 arm64; для другой архитектуры версии
  нужно пересчитать;
- Docker и UFW не являются полностью независимыми: приложение и БД специально
  слушают loopback/внутреннюю сеть Docker, а лишние правила UFW удаляются;
- пересборка образа на целевой машине не выполняется: используется digest из
  GHCR.
