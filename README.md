# instagram-mcp

Каркас MCP-сервера для Instagram. При запуске сервис применяет миграции SQLite
и ждёт сигнала остановки. Поддержка протокола MCP и интеграция с Instagram пока не реализованы.

## Локальный запуск

Установите uv и запустите сервис с тестовым значением обязательного параметра шаблона.

```bash
API_TOKEN=local-test uv run instagram-mcp
```

Для остановки нажмите Ctrl+C. Для запуска через Docker скопируйте `.env.example`
в `.env`, укажите `API_TOKEN=local-test` и выполните `docker compose up --build`.
Настоящий токен Instagram для проверки запуска не нужен.

## Разработка

```
make sync     # uv sync: зависимости и dev-инструменты
make hooks    # pre-commit
make check    # ruff, mypy, pytest + покрытие — то же, что в CI
make format
```

## База и миграции

SQLite через SQLAlchemy (async, aiosqlite). В контейнере база — `/data/app.db` в томе `app-data`,
при `uv run` — `data/app.db`.

Схема меняется только миграциями Alembic (`src/instagram_mcp/migrations/`):

1. Поменять модели (`Base` в `src/instagram_mcp/db.py`; модели из других модулей
   импортировать в `migrations/env.py`).
2. `make migration name=add_users` — Alembic сравнит модели со схемой и запишет миграцию
   в `migrations/versions/`. Её нужно прочитать и поправить: autogenerate не видит
   переименований и не переносит данные.
3. `make check` — тест `test_migrations_match_models` падает, если миграцию забыли.

Процесс применяет миграции сам при старте. Вручную: `make migrate` (база из `DATABASE_URL`),
откат — `uv run alembic downgrade -1`.

## CI

GitHub Actions запускает проверки и собирает Docker-образ. При push в `main`
образ публикуется в `ghcr.io/bleschunov/instagram-mcp`.

Проект создан через Copier из `bleschunov/python-template` версии `v0.3.0`.
Для обновления через `copier update --trust` нужен доступ к шаблону.
