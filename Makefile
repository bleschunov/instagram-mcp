# Главная команда: `make check` — то же, что гоняет CI.

RUN := uv run --frozen

.PHONY: help sync check lint format typecheck test hooks

help:
	@echo "make sync      — поставить зависимости (с dev)"
	@echo "make check     — ruff, mypy, тесты с порогом покрытия"
	@echo "make format    — отформатировать и автоисправить"
	@echo "make hooks     — установить pre-commit хуки"

sync:
	uv sync --frozen

check: lint typecheck test

lint: sync
	$(RUN) ruff check .
	$(RUN) ruff format --check .

format: sync
	$(RUN) ruff check --fix .
	$(RUN) ruff format .

typecheck: sync
	$(RUN) mypy

test: sync
	$(RUN) pytest --cov --cov-report=term-missing

hooks: sync
	$(RUN) pre-commit install
