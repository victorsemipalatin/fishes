# CI/CD: сборка образов в GitHub и ручное обновление на сервере

Эта схема не подключается к серверу по SSH из GitHub Actions. GitHub Actions только собирает образы и публикует их в GitHub Container Registry (GHCR). Запуск и обновление контейнеров остаются ручными.

## 1. Что происходит после merge в `deploy`

Файл `.github/workflows/publish-images.yml` запускается при каждом `push` в ветку `deploy`. Merge Pull Request в эту ветку создаёт такой push, поэтому сборка стартует автоматически. Также workflow можно запустить вручную через GitHub Actions.

Публикуются два образа:

- `ghcr.io/OWNER/REPOSITORY/backend` — общий образ для сервисов `api` и `bot`;
- `ghcr.io/OWNER/REPOSITORY/web` — фронтенд и Nginx.

Каждый образ получает два тега:

- `latest` — последняя успешно опубликованная сборка ветки `deploy`;
- полный commit SHA — точная версия, пригодная для повторного развёртывания или отката.

PostgreSQL не собирается и продолжает использовать официальный образ `postgres:16-alpine`.

Для публикации workflow использует встроенный `GITHUB_TOKEN` с разрешением `packages: write`. Добавлять SSH-ключ сервера или отдельный GitHub secret для публикации не нужно.

## 2. Проверка GitHub

1. Добавьте этот workflow в репозиторий и слейте его в ветку `deploy`.
2. Откройте вкладку **Actions** и дождитесь успешного выполнения `Build and publish Docker images`.
3. Откройте страницу репозитория → **Packages** либо профиль/организацию → **Packages**. Там должны появиться пакеты `backend` и `web`.

Имена владельца и репозитория в URL образов приводятся к нижнему регистру. В документации ниже замените `OWNER` и `REPOSITORY` на владельца и имя своего GitHub-репозитория.

Проверьте видимость каждого пакета в его настройках. При создании пакета через workflow с `GITHUB_TOKEN` GitHub применяет модель видимости и доступа репозитория; для приватного репозитория пакет обычно остаётся приватным. Публичные контейнерные пакеты можно скачивать без авторизации, поэтому делайте их публичными только осознанно. Для приватных образов сервер должен авторизоваться в GHCR (см. следующий раздел).

## 3. Первоначальная настройка сервера

Установите Docker Engine и Docker Compose plugin. Проверьте наличие команд:

```bash
docker --version
docker compose version
```

Один раз получите на сервере файл `docker-compose.yml` и остальные файлы проекта. Например, для SSH-доступа к GitHub:

```bash
sudo mkdir -p /opt/fishes
sudo chown "$USER":"$USER" /opt/fishes
cd /opt/fishes
git clone --branch deploy git@github.com:OWNER/REPOSITORY.git .
```

Если репозиторий уже клонирован, достаточно перейти в его каталог и в дальнейшем обновлять конфигурацию командой `git pull --ff-only origin deploy`.

Создайте `.env` и отредактируйте его:

```bash
cp .env.example .env
nano .env
chmod 600 .env
```

Минимально нужно заполнить:

```dotenv
FISHES_DB_PASSWORD=СЛУЧАЙНЫЙ_ПАРОЛЬ_ИЗ_БУКВ_И_ЦИФР
TELEGRAM_BOT_TOKEN=ТОКЕН_БОТА_TELEGRAM
TELEGRAM_BOT_USERNAME=ИМЯ_БОТА_БЕЗ_СИМВОЛА_@
APP_BASE_URL=https://ВАШ_ДОМЕН
FISHES_BACKEND_IMAGE=ghcr.io/OWNER/REPOSITORY/backend:latest
FISHES_WEB_IMAGE=ghcr.io/OWNER/REPOSITORY/web:latest
```

Для пароля PostgreSQL сгенерируйте значение командой `openssl rand -hex 24`. Сохраните существующий пароль БД, если приложение уже запускалось. Если учётные записи уже связаны с Telegram, повторная привязка не требуется. Не заменяйте пароль БД при работающей базе без отдельной процедуры смены пароля.

### Доступ к сайту

В текущем Compose веб-сервер по умолчанию опубликован на `127.0.0.1:5173`. Это подходит, если перед ним будет установлен Nginx/Caddy или другой reverse proxy с HTTPS на том же сервере. В таком варианте оставьте `FISHES_WEB_BIND=127.0.0.1`, задайте `FISHES_WEB_PORT=5173`, а `APP_BASE_URL` укажите как внешний HTTPS-адрес.

Для временного прямого доступа по IP можно указать `FISHES_WEB_BIND=0.0.0.0`, `FISHES_WEB_PORT=5173` и `APP_BASE_URL=http://IP_СЕРВЕРА:5173`, затем разрешить этот порт в firewall. Не публикуйте приложение в интернет без HTTPS и настройки reverse proxy.

### Авторизация для скачивания приватных образов

Для приватных пакетов создайте на GitHub **Personal access token (classic)** с минимальным scope `read:packages`. На сервере выполните вход (токен вводится в приглашении Docker, не записывайте его в команду или Git):

```bash
docker login ghcr.io --username GITHUB_USERNAME
```

Для публичных GHCR-образов `docker login` не требуется.

## 4. Первый запуск

Перед стартом проверьте итоговую конфигурацию Compose:

```bash
docker compose config
```

Скачайте образы и запустите сервисы:

```bash
docker compose pull
docker compose up -d --no-build
docker compose ps
```

Дождитесь состояния `healthy` у `db` и `api`. Для просмотра логов:

```bash
docker compose logs --tail=100 api bot web
```

При первом запуске получите пароль первоначального администратора:

```bash
docker compose exec -T api cat /app/data/initial-admin-password.txt
```

Логин — `admin`. Сразу после входа смените пароль и создайте учётные записи пользователей.

## 5. Ручное обновление после успешной сборки GitHub Actions

После merge в `deploy` откройте GitHub → **Actions** и убедитесь, что оба шага публикации завершились успешно. На сервере выполните:

```bash
cd /opt/fishes
git pull --ff-only origin deploy
docker compose pull
docker compose up -d --no-build
docker compose ps
```

`git pull` нужен, чтобы получить актуальный Compose-файл и эксплуатационные скрипты. `docker compose pull` загружает новые образы. `docker compose up -d --no-build` пересоздаёт только те контейнеры, для которых изменились образы или конфигурация, не пытаясь собирать их из исходников.

**Не выполняйте `docker compose down -v`.** Эта команда удалит именованные тома с PostgreSQL и данными приложения.

Перед релизами, затрагивающими структуру БД, сделайте резервную копию. Пример дампа PostgreSQL:

```bash
docker compose exec -T db pg_dump -U fishes_app -d fishes -Fc > "fishes-backup-$(date +%F-%H%M%S).dump"
```

## 6. Откат на конкретный commit

В workflow каждый образ также публикуется с полным SHA коммита. Чтобы запустить предыдущую версию, замените в `.env` оба тега `:latest` на один и тот же SHA:

```dotenv
FISHES_BACKEND_IMAGE=ghcr.io/OWNER/REPOSITORY/backend:COMMIT_SHA
FISHES_WEB_IMAGE=ghcr.io/OWNER/REPOSITORY/web:COMMIT_SHA
```

Затем выполните:

```bash
docker compose pull
docker compose up -d --no-build
```

Откат образов не откатывает изменения схемы базы данных. Если новая версия уже изменила данные или схему, восстановление БД может потребовать отдельного шага из резервной копии.

## 7. Что проверить, если публикация не прошла

- Убедитесь, что workflow находится в `.github/workflows/` и уже присутствует в ветке `deploy`.
- В настройках репозитория/организации GitHub Actions должны быть разрешены для репозитория.
- В workflow явно заданы `contents: read` и `packages: write`; если политика организации запрещает публикацию пакетов, администратор должен разрешить её.
- Проверьте лог шага `Log in to GitHub Container Registry` и двух шагов `Build and push ...` во вкладке Actions.
- Если на сервере появляется `denied` или `unauthorized`, проверьте видимость пакета и токен с `read:packages`.
