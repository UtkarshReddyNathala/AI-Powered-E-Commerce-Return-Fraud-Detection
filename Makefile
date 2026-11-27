# One command for every task. Run `make help` to list them all.
# Use `make <target>`, or `make <target> m="..."` to pass a message.

SHELL := bash
COMPOSE := docker compose
.DEFAULT_GOAL := help

help: ## list targets
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  %-14s %s\n",$$1,$$2}'

# ---------------------------------------------------------------- start and stop
preflight: ## check docker daemon / ports / disk
	@bash scripts/preflight.sh

up: preflight ## bring up the full stack (incl. Prometheus + Grafana)
	$(COMPOSE) --profile observability up -d --build
	@bash scripts/wait_healthy.sh

up-lite: preflight ## full stack minus the observability profile
	$(COMPOSE) up -d --build
	@bash scripts/wait_healthy.sh

down: ## stop everything, keep volumes
	$(COMPOSE) --profile observability down

nuke: ## stop everything and delete volumes
	$(COMPOSE) --profile observability down -v

logs: ## tail logs
	$(COMPOSE) logs -f --tail=100

# ---------------------------------------------------------------- database and data
migrate: ## run alembic migrations in the backend container
	$(COMPOSE) run --rm backend alembic upgrade head

makemigration: ## autogenerate a migration: make makemigration m="msg"
	$(COMPOSE) run --rm backend alembic revision --autogenerate -m "$(m)"

seed: ## load real products + policy docs
	$(COMPOSE) run --rm backend python -m seed.seed

vault-init: ## re-run the vault bootstrap
	$(COMPOSE) run --rm vault-init

# ---------------------------------------------------------------- one-time AI setup
dataset: ## generate the synthetic ML dataset
	$(COMPOSE) run --rm worker python -m ml.generate_dataset

train: ## train + register the behavior risk model
	$(COMPOSE) run --rm worker python -m ml.train

reembed-policy: ## embed the active policy docs into Qdrant
	$(COMPOSE) run --rm worker python -m pipeline.policy_index

mcp-setup: ## configure ContextForge: gateway + per-agent virtual servers
	python scripts/mcp_setup.py

sync-prompts: ## push worker/pipeline/prompts/*.md to Langfuse (versioned, UI-editable)
	$(COMPOSE) run --rm worker python -m pipeline.sync_prompts

ai-setup: dataset train reembed-policy mcp-setup sync-prompts ## everything the AI pipeline needs
	$(COMPOSE) restart worker   # pick up the fresh model + Vault-side ContextForge wiring
	@echo "setup complete (dataset + model + policy index + ContextForge + prompts)"

# ---------------------------------------------------------------- checks
opa-test: ## run the OPA policy unit tests (infra/opa/*_test.rego)
	$(COMPOSE) exec -T opa /opa test /policies -v

smoke: ## run every check script against the live system
	python scripts/smoke.py

loadtest: ## send ~20x return volume and report how fast cases finish
	python scripts/loadtest.py

.PHONY: help preflight up up-lite down nuke logs migrate makemigration seed vault-init dataset train reembed-policy mcp-setup sync-prompts ai-setup opa-test smoke loadtest
