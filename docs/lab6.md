# ЛР6: Jenkins CD на staging

`Jenkinsfile` публикует `ghcr.io/myffyy/auctions:<SHA>` только после CI, затем
по SSH запускает выпуск проверенного digest на VM `192.168.64.24`. CD разрешён
только для `feat/lr6-jenkins-delivery`, не для PR. Jenkins-credentials для CD
должны быть доступны только доверенной задаче. Условие в Jenkinsfile не защищает
секрет от другой ветки, если та может исполнить собственный Jenkinsfile в той же папке.
Используйте отдельную папку/Multibranch для доверенной ветки с фильтром discovery
только по её имени, без discovery PR, и credentials на уровне этой папки.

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

- `AUTO`: CI → публикация → деплой → контейнеры, `/health`, `/version`, вход,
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
