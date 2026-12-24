.PHONY: sync up down db-shell migrate seed reindex langsmith-setup sim sim-plan loop qa-list qa-approve qa-retire eval-retrieval eval-retrieval-baseline eval-retrieval-all eval-agent eval-agent-baseline eval-judges eval-judges-baseline product-pages api worker web web-install web-lint web-typecheck web-test web-build web-check lint fmt typecheck test check sse-fixtures admin-fixtures admin-env hooks secrets-scan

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

BASE_URL ?= http://localhost:8000
TURNS ?= 10
SEED ?= 1
SIM = PYTHONPATH=sim:evals uv run python -m sales_sim --base-url $(BASE_URL) --turns $(TURNS) --seed $(SEED) $(if $(ONLY),--only $(ONLY)) $(if $(VERBATIM),--verbatim) $(if $(NO_TRUTH_CHECK),--no-truth-check) $(if $(SIMULATE_REVIEW),--simulate-review)

sim:
	$(SIM)

sim-plan:
	$(SIM) --dry-run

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
	@apps/web/admin-env.sh $(LOGIN)

hooks:
	uv run pre-commit install

secrets-scan:
	uv run pre-commit run gitleaks --all-files

.PHONY: images images-env-check docker-lint infra-check infra-security infra-scripts-check deploy-tools aws-guard aws-bootstrap-create aws-bootstrap-migrate-state aws-bootstrap-init aws-bootstrap-plan aws-bootstrap-apply aws-secrets-status aws-secret-set aws-push aws-app-init aws-app-test aws-app-plan aws-app-apply aws-app-destroy aws-migrate aws-seed aws-reindex aws-loop aws-langsmith-setup aws-db-dump aws-db-restore aws-db-restore-if-dumped aws-environment aws-redeploy aws-wait aws-live aws-live-is-this-commit aws-smoke aws-logs aws-deploy aws-up aws-down

AWS_REGION ?= us-east-1
IMAGE_TAG ?= live
SERVICES ?= 1
PROCESS ?= api
GIT_SHA = $(shell git rev-parse --short HEAD)
AWS_ACCOUNT_ID ?= $(shell sed -n 's/^aws_account_id *= *"\(.*\)"/\1/p' infra/terraform.tfvars 2>/dev/null)
STATE_BUCKET = sales-agent-tfstate-$(AWS_ACCOUNT_ID)
REGISTRY = $(AWS_ACCOUNT_ID).dkr.ecr.$(AWS_REGION).amazonaws.com
TF_BOOTSTRAP = terraform -chdir=infra/bootstrap
TF_APP = terraform -chdir=infra/app
TF_VARS = -var-file=../terraform.tfvars -var region=$(AWS_REGION)
TF_BACKEND = -backend-config=bucket=$(STATE_BUCKET) -backend-config=region=$(AWS_REGION)
APP_OUTPUT = $(TF_APP) output -raw
DEPLOY_NAMES = infra/deploy-names.json
CLUSTER = $(shell jq -r .cluster $(DEPLOY_NAMES))
SITE_URL = $(shell jq -r .url $(DEPLOY_NAMES))
RUN_TASK = AWS_REGION=$(AWS_REGION) infra/run-task.sh
BUILD_CACHE ?=
comma := ,
LAYER_CACHE = $(if $(filter gha,$(BUILD_CACHE)),--load --cache-from type=gha$(comma)scope=$(1) --cache-to type=gha$(comma)mode=max$(comma)scope=$(1))
DOCKER_BUILD = docker buildx build --platform linux/arm64 --provenance=false --build-arg APP_VERSION=$(GIT_SHA)

images:
	$(DOCKER_BUILD) $(call LAYER_CACHE,api) --target api -t sales-agent/api:$(GIT_SHA) .
	$(DOCKER_BUILD) $(call LAYER_CACHE,worker) --target worker -t sales-agent/worker:$(GIT_SHA) .
	$(DOCKER_BUILD) $(call LAYER_CACHE,web) -f apps/web/Dockerfile -t sales-agent/web:$(GIT_SHA) .

images-env-check:
	infra/check-image-env.sh sales-agent/api:$(GIT_SHA) sales-agent/worker:$(GIT_SHA) sales-agent/web:$(GIT_SHA)

infra-check:
	terraform fmt -check -recursive infra
	terraform -chdir=infra/modules/naming init -backend=false -input=false
	terraform -chdir=infra/modules/naming test
	$(TF_BOOTSTRAP) init -backend=false -input=false
	$(TF_BOOTSTRAP) validate
	$(TF_BOOTSTRAP) test
	$(TF_APP) init -backend=false -input=false
	$(TF_APP) validate

infra-security:
	uvx checkov@3.4.15 --directory infra --config-file infra/.checkov.yaml

infra-scripts-check:
	uvx --from shellcheck-py==0.12.0.1 shellcheck infra/*.sh infra/tests/*.sh infra/tests/fake-aws/aws
	uvx --from actionlint-py==1.7.12.24 actionlint
	infra/tests/scripts-test.sh

deploy-tools:
	aws --version
	jq --version
	curl --version | head -1
	docker buildx version

docker-lint:
	docker run --rm -i hadolint/hadolint:v2.14.0 < Dockerfile
	docker run --rm -i hadolint/hadolint:v2.14.0 < apps/web/Dockerfile

aws-guard:
	@test -n "$$AWS_PROFILE$$GITHUB_ACTIONS" || { echo "set AWS_PROFILE to the profile of the personal account"; exit 1; }
	@test -n "$(AWS_ACCOUNT_ID)" || { echo "copy infra/terraform.tfvars.example to infra/terraform.tfvars and set aws_account_id, or set AWS_ACCOUNT_ID"; exit 1; }
	@test "$$(aws sts get-caller-identity --query Account --output text)" = "$(AWS_ACCOUNT_ID)" || { echo "AWS_PROFILE is not the account in infra/terraform.tfvars"; exit 1; }

aws-bootstrap-create: aws-guard
	@if aws s3api head-bucket --bucket $(STATE_BUCKET) 2>/dev/null && ! test -s infra/bootstrap/terraform.tfstate; then echo "the bootstrap stack already exists, use make aws-bootstrap-apply"; exit 1; fi
	printf 'terraform {\n  backend "local" {}\n}\n' > infra/bootstrap/backend_override.tf
	$(TF_BOOTSTRAP) init -input=false -reconfigure
	$(TF_BOOTSTRAP) apply $(TF_VARS)

aws-bootstrap-migrate-state: aws-guard
	rm -f infra/bootstrap/backend_override.tf
	$(TF_BOOTSTRAP) init -input=false -migrate-state -force-copy $(TF_BACKEND)

aws-bootstrap-init: aws-guard
	$(TF_BOOTSTRAP) init -input=false $(TF_BACKEND)

aws-bootstrap-plan: aws-bootstrap-init
	$(TF_BOOTSTRAP) plan $(TF_VARS)

aws-bootstrap-apply: aws-bootstrap-init
	$(TF_BOOTSTRAP) apply $(TF_VARS)

aws-secrets-status: aws-guard
	aws ssm describe-parameters --region $(AWS_REGION) --parameter-filters "Key=Name,Values=$$($(TF_BOOTSTRAP) output -json secret_parameters | jq -r '[.[]] | join(",")')" --query 'Parameters[].{parameter:Name,version:Version,changed:LastModifiedDate}' --output table

aws-secret-set: aws-guard
	@AWS_REGION=$(AWS_REGION) infra/set-secret.sh "$(NAME)"

aws-push: aws-guard images
	aws ecr get-login-password --region $(AWS_REGION) | docker login --username AWS --password-stdin $(REGISTRY)
	for image in api worker web; do for tag in $(GIT_SHA) $(IMAGE_TAG); do docker tag sales-agent/$$image:$(GIT_SHA) $(REGISTRY)/sales-agent/$$image:$$tag && docker push $(REGISTRY)/sales-agent/$$image:$$tag || exit 1; done; done

aws-app-init: aws-guard
	$(TF_APP) init -input=false $(TF_BACKEND)

aws-app-test: aws-guard
	$(TF_APP) init -backend=false -input=false
	$(TF_APP) test $(TF_VARS)

aws-app-plan: aws-app-init
	$(TF_APP) plan $(TF_VARS) -var image_tag=$(IMAGE_TAG) -var service_desired_count=$(SERVICES)

aws-app-apply: aws-app-init
	$(TF_APP) apply $(TF_VARS) -var image_tag=$(IMAGE_TAG) -var service_desired_count=$(SERVICES)

aws-app-destroy: aws-app-init
	$(TF_APP) destroy $(TF_VARS)

aws-migrate: aws-guard
	$(RUN_TASK) ops alembic upgrade head

aws-seed: aws-guard
	$(RUN_TASK) ops python -m sales_core.seed seeds/products.yaml

aws-reindex: aws-guard
	$(RUN_TASK) ops python -m sales_core.index.cli $(if $(DOC),--doc $(DOC))

aws-loop: aws-guard
	$(RUN_TASK) ops python -m sales_core.fixes.cli

aws-langsmith-setup: aws-guard
	$(RUN_TASK) ops python -m sales_core.feedback.review_setup

aws-db-dump: aws-guard
	$(RUN_TASK) db-dump
	aws s3api head-object --region $(AWS_REGION) --bucket $$($(APP_OUTPUT) dump_bucket) --key $$($(APP_OUTPUT) dump_key) --query '{bytes:ContentLength,written:LastModified}' --output table

aws-db-restore: aws-guard
	$(RUN_TASK) db-restore

aws-environment: aws-guard
	@AWS_REGION=$(AWS_REGION) infra/deploy-state.sh $(REQUIRE)

aws-redeploy: aws-guard
	AWS_REGION=$(AWS_REGION) infra/roll-services.sh

aws-wait: aws-guard
	aws ecs wait services-stable --region $(AWS_REGION) --cluster $(CLUSTER) --services web api worker

aws-live: aws-guard
	@AWS_REGION=$(AWS_REGION) infra/live-version.sh

aws-live-is-this-commit: aws-guard
	@AWS_REGION=$(AWS_REGION) infra/live-version.sh $(GIT_SHA)

aws-smoke:
	infra/smoke.sh $(SITE_URL)

aws-logs: aws-guard
	aws logs tail --region $(AWS_REGION) "$$($(TF_BOOTSTRAP) output -json log_groups | jq -r '.["$(PROCESS)"]')" --since 30m --follow

aws-db-restore-if-dumped: aws-guard
	@if [ "$$(aws s3api list-objects-v2 --region $(AWS_REGION) --bucket $$($(APP_OUTPUT) dump_bucket) --prefix $$($(APP_OUTPUT) dump_key) --query 'length(Contents || `[]`)' --output text)" = "0" ]; then echo "no database dump in the bucket, the database starts empty"; else $(RUN_TASK) db-restore; fi

aws-deploy: aws-guard
	$(MAKE) aws-environment REQUIRE=up
	$(MAKE) aws-push
	$(MAKE) aws-environment REQUIRE=up
	$(MAKE) aws-migrate
	$(MAKE) aws-redeploy
	$(MAKE) aws-live-is-this-commit
	$(MAKE) aws-reindex
	$(MAKE) aws-smoke

aws-up: aws-guard
	$(MAKE) aws-app-apply SERVICES=0
	$(MAKE) aws-db-restore-if-dumped aws-migrate aws-seed aws-reindex
	$(MAKE) aws-app-apply SERVICES=1
	$(MAKE) aws-wait aws-smoke aws-live

aws-down: aws-guard
	$(MAKE) aws-db-dump
	$(MAKE) aws-app-destroy
