.PHONY: sync up down db-shell migrate seed reindex langsmith-setup loop qa-list qa-approve qa-retire eval-retrieval eval-retrieval-baseline eval-retrieval-all eval-agent eval-agent-baseline eval-judges eval-judges-baseline product-pages api worker web web-install web-lint web-typecheck web-test web-build web-check lint fmt typecheck test check sse-fixtures admin-fixtures admin-env hooks secrets-scan

sync:
	uv sync --locked

up:
	docker compose up -d --wait

down:
	docker compose down

db-shell:
	docker compose exec db psql -U sales -d sales

migrate:
	uv run alembic upgrade head

seed:
	uv run python -m sales_core.seed seeds/products.yaml

reindex:
	APP_VERSION=$$(git rev-parse --short HEAD) uv run python -m sales_core.index.cli $(if $(DOC),--doc $(DOC))

langsmith-setup:
	uv run python -m sales_core.feedback.review_setup

loop:
	GITHUB_TOKEN=$${GITHUB_TOKEN:-$$(gh auth token 2>/dev/null)} APP_VERSION=$$(git rev-parse --short HEAD) uv run python -m sales_core.fixes.cli

qa-list:
	uv run python -m sales_core.fixes.answers list $(if $(STATUS),--status $(STATUS))

qa-approve:
	APP_VERSION=$$(git rev-parse --short HEAD) uv run python -m sales_core.fixes.answers approve --id $(ID) --by $(BY)

qa-retire:
	APP_VERSION=$$(git rev-parse --short HEAD) uv run python -m sales_core.fixes.answers retire --id $(ID)

eval-retrieval:
	uv run python evals/retrieval_eval.py --check-baseline

eval-retrieval-baseline:
	uv run python evals/retrieval_eval.py --write-baseline

eval-retrieval-all:
	uv run python evals/retrieval_eval.py --all-variants

eval-agent:
	uv run python evals/agent_eval.py --check-baseline

eval-agent-baseline:
	uv run python evals/agent_eval.py --runs 5 --write-baseline

eval-judges:
	uv run python evals/judge_eval.py --check-baseline

eval-judges-baseline:
	uv run python evals/judge_eval.py --runs 3 --write-baseline

product-pages:
	uv run --env-file .env python scripts/generate_product_pages.py seeds/products.yaml kb/products

api:
	APP_VERSION=$$(git rev-parse --short HEAD) uv run uvicorn sales_api.main:app --reload

worker:
	uv run python -m sales_worker.main

web-install:
	cd apps/web && pnpm install --frozen-lockfile

web: web-install
	cd apps/web && pnpm dev

web-lint:
	cd apps/web && pnpm lint

web-typecheck:
	cd apps/web && pnpm typecheck

web-test:
	cd apps/web && pnpm test

web-build:
	cd apps/web && pnpm build

web-check: web-install web-lint web-typecheck web-test web-build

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

sse-fixtures:
	UPDATE_SSE_FIXTURES=1 uv run pytest apps/api/tests/test_chat_api.py -k sse_stream_matches

admin-fixtures:
	UPDATE_ADMIN_FIXTURES=1 uv run pytest apps/api/tests/test_admin_api.py

admin-env:
	@test -n "$(LOGIN)" || { echo "usage: make admin-env LOGIN=<your GitHub login>"; exit 1; }
	@test ! -e apps/web/.env.local || { echo "apps/web/.env.local already exists, edit it by hand"; exit 1; }
	@grep -q '^ADMIN_SERVICE_TOKEN=.' .env 2>/dev/null || printf '\nADMIN_SERVICE_TOKEN=%s\n' "$$(openssl rand -hex 32)" >> .env
	@{ grep '^ADMIN_SERVICE_TOKEN=.' .env | tail -1; \
		echo "AUTH_SECRET=$$(openssl rand -hex 32)"; \
		echo "ADMIN_GITHUB_LOGINS=$(LOGIN)"; \
		echo "ADMIN_DEV_LOGIN=$(LOGIN)"; \
		echo "AUTH_GITHUB_ID="; \
		echo "AUTH_GITHUB_SECRET="; } > apps/web/.env.local
	@echo "wrote apps/web/.env.local and made sure .env has ADMIN_SERVICE_TOKEN"
	@echo "development sign-in is on for $(LOGIN), it only works under make web"
	@echo "restart make api and make web"

hooks:
	uv run pre-commit install

secrets-scan:
	uv run pre-commit run gitleaks --all-files
