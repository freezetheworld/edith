.DEFAULT_GOAL := help
.PHONY: feature notch e2e backup db db-stop help setup dev api web build start test lint typecheck check clean secrets census redteam restore-drill

help: ## List commands
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-10s %s\n", $$1, $$2}'

db: ## Start Postgres (:5433)
	docker compose up -d --wait postgres

db-stop: ## Stop Postgres (data is kept)
	docker compose stop postgres

setup: ## Install dependencies, create env files
	@scripts/setup.sh

dev: ## Run backend (:4000) and frontend (:3100) together
	@scripts/dev.sh

api: ## Run only the backend
	cd backend && uv run uvicorn app.main:app --reload --port 4000 --timeout-graceful-shutdown 2

web: ## Run only the frontend
	cd frontend && npm run dev

build: ## Build the frontend
	cd frontend && npm run build

start: ## Run built frontend + backend without reload
	@scripts/prod.sh

test: ## Backend and frontend unit tests
	cd backend && uv run pytest -q
	cd frontend && npm test --silent

lint: ## Lint both sides
	cd backend && uv run ruff check .
	cd frontend && npm run lint

typecheck: ## Typecheck the frontend
	cd frontend && npm run typecheck

e2e: ## Browser tests against the running app (start `make dev` first)
	cd backend && uv run pytest ../e2e -q -p no:cacheprovider

secrets: ## Refuse provider keys and private keys in tracked files
	@python3 scripts/scan-secrets.py

census: ## Lines, tools and tests per feature (docs/53 Phase 3)
	@cd backend && uv run python ../scripts/census.py

redteam: ## Prompt-injection red-team suite, no model needed (docs/53 Phase 4)
	cd backend && uv run python ../training/evals/redteam/run.py

restore-drill: ## Restore the newest backup into a scratch database and vault, pass or fail
	@scripts/restore-drill.sh

check: secrets lint typecheck test redteam ## Everything CI would run

backup: ## Download a backup (vault, memories, chats) to ./backups
	@token="$${SANCTUARY_API_TOKEN:-$$API_TOKEN}"; [ -n "$$token" ] || token="$$(sed -n 's/^SANCTUARY_API_TOKEN=//p' backend/.env 2>/dev/null)"; \
	mkdir -p backups && curl -sf -OJ --output-dir backups $${token:+-H "Authorization: Bearer $$token"} http://127.0.0.1:4000/api/v1/vault/export && ls -1t backups | head -1

feature: ## Scaffold a feature: make feature name=x [panel=1] [router=1]
	@test -n "$(name)" || (echo "usage: make feature name=x [panel=1] [router=1]" && exit 1)
	@python3 scripts/new-feature.py $(name) $(if $(panel),--panel) $(if $(router),--router)

clean: ## Remove build output and local database
	rm -rf frontend/.next backend/.pytest_cache backend/.ruff_cache

notch: ## Run the top-of-screen Notch widget
	@notch/notch.py
