# ЛР6: Jenkins CD на staging

`Jenkinsfile` публикует `ghcr.io/myffyy/auctions:<SHA>` только после CI, затем
по SSH запускает выпуск проверенного digest на VM `192.168.64.24`. В задаче
`auctions` CD доступен для любой обнаруженной ветки с этим Jenkinsfile, но не
для отдельных сборок PR и Git-тегов. Для `AUTO` перед публикацией нужно подтвердить
выпуск в Jenkins; после публикации деплой запускается автоматически.
Запускайте в задаче с доступом к CD-credentials только доверенные Jenkinsfile:
условия и подтверждение в Jenkinsfile не ограничивают доступ другого pipeline к секретам.

## Подготовка

- Установите в защищённый от записи каталог `/opt/auctions-lr6` под `root` файлы
  `compose.yml`, `smoke.py`, `ssh-command.sh`, а `release.sh` — под именем
  `staging.sh`. Jenkins подключается как `auctions-deploy` по ключу с принудительной
  командой `/opt/auctions-lr6/ssh-command.sh` и запретом forwarding. Через `sudo`
  обёртка запускает только `staging.sh`; Docker-группа и обычный shell для ключа не нужны.
  Команда `status` проверяет SSH, `sudo` и Docker без изменения релиза.
- Если пакет приватный, под администратором выполните
  `sudo docker --config /opt/auctions-lr6/registry-auth login ghcr.io` с отдельным
  токеном с доступом только на чтение пакетов.
- Создайте в этом каталоге `staging.env` (права `0600`): `POSTGRES_PASSWORD`,
  `DATABASE_URL=postgresql+psycopg://auctions:<пароль>@db:5432/auctions`,
  `SESSION_SECRET`, `ADMIN_PASSWORD`. Используйте URL-кодирование пароля в URL.
- Создайте `smoke.json` (права `0600`): поля `username`, `password`, `lot_id`
  (число). Для первого запуска подготовьте в staging БД контрольную учётную запись
  и тестовый лот. Если набор данных подготовлен уже после первого запуска,
  повторите `DEPLOY_TAG` на тот же SHA, чтобы выполнить приёмку.
- Jenkins credentials: `auctions-lr6-registry-push` (Username with password,
  токен с доступом на запись GHCR), `auctions-lr6-staging-ssh` (SSH Username with
  private key, `auctions-deploy`), `auctions-lr6-known-hosts` (Secret file с
  проверенным ключом хоста VM). SSH запускается с CI-агента.

## Выпуск и защита

- `AUTO`: CI → подтверждение → публикация → деплой → контейнеры, `/health`, `/version`, вход,
  список лотов и карточка контрольного лота. Логи доступны в `reports/`.
- `DEPLOY_TAG`: полное значение SHA, пересборки нет. `ROLLBACK`: если применён,
  но не принят кандидат — возврат к последнему принятому digest; иначе — к
  предыдущему принятому. Для возврата нужен хотя бы один принятый релиз. Схема
  БД должна оставаться совместимой с предыдущим образом; откат данных не выполняется.
- После двух успешных выпусков на тестовой VM проверить несуществующий SHA,
  временно отсутствующую обязательную переменную, неуспешный healthcheck,
  отсутствующий контрольный лот при живом приложении и недоступность registry.
  Для каждого случая проверить `FAILURE` и неизменность файла `accepted`.
  Убрать имитацию отказа, запустить `ROLLBACK` и сверить `/version` и smoke-тест.
  Результаты вносить после фактического прогона.

## Негативные сценарии

В задаче `auctions` выберите **Build with Parameters → `RELEASE_ACTION=NEGATIVE_TESTS`**.
Jenkins не собирает и не публикует образ, а запускает `deploy/negative-scenarios.sh`
на staging. Проверяются четыре отказа: неверный тег, отсутствие `SESSION_SECRET`,
неуспешный healthcheck и недоступный registry. Скрипт сохраняет резервные копии
`compose.yml`, `staging.env` и `staging.sh` и восстанавливает их при любом выходе.
Для healthcheck он временно подменяет проверку контейнера, затем возвращает рабочий
образ и выполняет smoke-проверку.

Результат виден в **Console Output** и в артефакте **`reports/negative.md`**.
Сборка получает `FAILURE`, если хотя бы одна строка не `PASS` или изменился
`accepted`. Скрипт также пишет таблицу в `/home/app-server/lr6-negative-results.md`.
Файл `ssh-command.sh` должен разрешать команду `negative`, а скрипт — лежать в
`/opt/auctions-lr6/negative-scenarios.sh`. После прогона выполните `ROLLBACK`
через Jenkins и убедитесь, что `/version` показывает последнюю принятую версию.
