SHELL := /bin/bash
.DEFAULT_GOAL := help

SERVICES   := users catalog orders notifications
COMPOSE    := docker compose
UV         := uv
MYPY       := $(UV) run mypy --config-file $(CURDIR)/pyproject.toml
COV_MIN    ?= 80

.PHONY: help
help: ## Show this help
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

.env:
	cp .env.example .env

# ---------------------------------------------------------------- local stack
.PHONY: up
up: .env ## Build and start the whole system (gateway on :8080, Jaeger on :16686)
	$(COMPOSE) up -d --build --wait
	@echo "Gateway: http://localhost:8080   Jaeger: http://localhost:16686"

.PHONY: down
down: ## Stop the stack and delete its volumes
	$(COMPOSE) down -v --remove-orphans

.PHONY: logs
logs: ## Follow service logs
	$(COMPOSE) logs -f users catalog orders notifications

.PHONY: migrate
migrate: .env ## Run Alembic migrations for every service (against the compose databases)
	$(COMPOSE) up -d --wait users-db catalog-db orders-db notifications-db
	@for s in $(SERVICES); do $(COMPOSE) run --rm --no-deps $$s-migrate || exit 1; done

.PHONY: demo
demo: ## Run the scripted order -> notification demo against the running stack
	./scripts/demo.sh

# ------------------------------------------------------------------ quality
.PHONY: install
install: ## Install all dependencies (uv workspace)
	$(UV) sync --all-packages --frozen

.PHONY: lint
lint: ## ruff (lint + format check) and mypy --strict on every app/
	$(UV) run ruff check .
	$(UV) run ruff format --check .
	cd libs/shop-common/src && $(MYPY) -p shop_common
	@for s in $(SERVICES); do (cd services/$$s && echo "mypy $$s" && $(MYPY) app) || exit 1; done

.PHONY: format
format: ## Auto-fix lint issues and format
	$(UV) run ruff check --fix .
	$(UV) run ruff format .

# ------------------------------------------------------------------ tests
.PHONY: test
test: test-lib test-services ## Unit + integration tests (needs Docker for testcontainers)

.PHONY: test-lib
test-lib: ## Tests for the shared library
	cd libs/shop-common && $(UV) run pytest

.PHONY: test-services
test-services: ## Integration tests per service with coverage gate (>= $(COV_MIN)% of app/)
	@for s in $(SERVICES); do \
	  (cd services/$$s && echo "== $$s" && $(UV) run pytest --cov --cov-report=term --cov-report=xml:coverage.xml --cov-fail-under=$(COV_MIN)) || exit 1; \
	done

.PHONY: test-%
test-%: ## Tests for one service, e.g. make test-orders
	cd services/$* && $(UV) run pytest --cov --cov-report=term --cov-fail-under=$(COV_MIN)

.PHONY: e2e
e2e: ## End-to-end tests against a fresh compose stack
	$(MAKE) down
	$(MAKE) up
	cd tests/e2e && $(UV) run pytest

.PHONY: audit
audit: ## Dependency vulnerability scan (pip-audit)
	$(UV) export --frozen --all-packages --no-dev --no-emit-workspace --no-hashes -o /tmp/requirements-audit.txt
	$(UV) run pip-audit -r /tmp/requirements-audit.txt --strict

# ------------------------------------------------------------------ infra
.PHONY: tf-fmt
tf-fmt: ## terraform fmt
	terraform -chdir=infra/terraform fmt -recursive

.PHONY: tf-validate
tf-validate: ## terraform validate every root module (no backend)
	@for d in bootstrap envs/staging envs/production; do \
	  terraform -chdir=infra/terraform/$$d init -backend=false -input=false >/dev/null && \
	  terraform -chdir=infra/terraform/$$d validate || exit 1; \
	done
