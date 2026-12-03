# Collectoo developer commands. See CLAUDE.md.
SHELL := /bin/bash
export SUPABASE_INTERNAL_IMAGE_REGISTRY ?= docker.io

.PHONY: setup up down reset seed synth worker test-integration bench-boarding bench-engine eval golden types test test-py test-web test-db e2e lint lint-py lint-web typecheck build catalogue rates rule-packs

setup:            ## Install all dependencies
	cd worker && uv sync --frozen
	cd apps/web && npm ci

up:               ## Start the local Supabase stack
	supabase start

down:             ## Stop the local Supabase stack
	supabase stop --no-backup

reset:            ## Re-apply migrations and seed
	supabase db reset

seed:             ## Regenerate supabase/seed.sql (deterministic synthetic data), then reset
	cd worker && uv run synth seed-sql > ../supabase/seed.sql
	supabase db reset

synth:            ## Write sample tapes to tmp/synth (EU template + civil files with defect manifests)
	cd worker && uv run synth eba --rows 1000 --seed 1 --out ../tmp/synth/eba
	cd worker && uv run synth civil-all --rows 200 --seed 1 --out ../tmp/synth/civil

types:            ## Regenerate apps/web/src/lib/database.types.ts (needs make up)
	supabase gen types typescript --local --schema public > apps/web/src/lib/database.types.ts

lint: lint-py lint-web

lint-py:
	cd worker && uv run ruff check . && uv run ruff format --check . && uv run mypy

lint-web:
	cd apps/web && npm run lint && npm run typecheck

test: test-py test-web test-db

test-py:
	cd worker && uv run pytest

test-web:
	cd apps/web && npm test

test-db:          ## pgTAP (needs `make up`)
	supabase test db

bench-boarding:   ## 1M-loan boarding benchmark (time + peak memory); results: docs/benchmarks/boarding.md
	cd worker && uv run python -m collectoo_worker.bench --loans 1000000 --out ../tmp/bench

bench-engine:     ## Replay timings (one 200-invoice file; the 50k nightly estimate); results: docs/benchmarks/engine.md
	cd worker && uv run python -m collectoo_worker.engine_bench

golden:           ## Golden cases to the cent (line diff, count to validate) and the SIGNOFF tie of validation migrations
	cd worker && uv run python -m collectoo_worker.golden run && uv run python -m collectoo_worker.golden check

eval:             ## Eval suites: AI mapping (golden datasets) and reconciliation (synthetic statement, ≥ 95 %, 0 wrong)
	cd worker && uv run python -m collectoo_worker.ai.evals mapping
	cd worker && uv run python -m collectoo_worker.payments.reconciliation_eval

test-integration: ## Worker tests against the local stack (needs `make up`)
	eval "$$(./scripts/local-env.sh)" && cd worker && uv run pytest -m integration

worker:           ## Run the boarding, payments, remittances and engine queue consumers against the local stack
	eval "$$(./scripts/local-env.sh)" && cd worker && uv run collectoo-worker consume boarding payments remittances engine

e2e:              ## Playwright against the local stack (needs make up; builds the web app first)
	./scripts/e2e.sh

build:
	cd apps/web && npm run build

catalogue:        ## Regenerate the EU NPL template catalogue from the committed sources
	uv run --python 3.12 --with beautifulsoup4==4.14.2 --with lxml==6.0.2 --with openpyxl==3.1.5 \
		python -I tools/eba_catalogue/build_catalogue.py .
	python3 -I tools/eba_catalogue/gen_sql.py .
	cp docs/reference/eba_field_catalogue.csv worker/src/collectoo_worker/eba/field_catalogue.csv
	cp docs/reference/eba_template.schema.json worker/src/collectoo_worker/eba/template.schema.json

rates:            ## Render worker/rate_tables/*.yaml into the migrations' generated blocks (new entries: INTO=<migration>)
	cd worker && uv run python -m collectoo_worker.rate_tables write $(if $(INTO),--into ../$(INTO))

rule-packs:       ## One migration per new rule-pack version (worker/rule_packs/<pack>/<date>.r<rev>.yaml); a committed version never changes
	cd worker && uv run python -m collectoo_worker.rule_packs write
