.PHONY: sync up down db-check db-shell migrate seed reindex product-pages api lint fmt typecheck test check hooks secrets-scan

PSQL = docker compose exec -T db psql -U sales -d sales -v ON_ERROR_STOP=1

sync:
	uv sync --locked

up:
	docker compose up -d --build --wait

down:
	docker compose down

db-check:
	@test "$$($(PSQL) -Atc "select count(*) from pg_available_extensions where name in ('vector', 'pg_bigm')")" = "2" \
		&& echo "db-check ok: vector and pg_bigm are installable" \
		|| (echo "db-check failed: vector or pg_bigm is missing from the image" && exit 1)

db-shell:
	docker compose exec db psql -U sales -d sales

migrate:
	uv run alembic upgrade head

seed:
	uv run python -m sales_core.seed seeds/products.yaml

reindex:
	APP_VERSION=$$(git rev-parse --short HEAD) uv run python -m sales_core.index.cli $(if $(DOC),--doc $(DOC))

product-pages:
	uv run --env-file .env python scripts/generate_product_pages.py seeds/products.yaml kb/products

api:
	uv run uvicorn sales_api.main:app --reload

lint:
	uv run ruff check .
	uv run ruff format --check .

fmt:
	uv run ruff check --fix .
	uv run ruff format .

typecheck:
	uv run mypy

test:
	uv run pytest

check: lint typecheck test

hooks:
	uv run pre-commit install

secrets-scan:
	uv run pre-commit run gitleaks --all-files
