AGENT_MODULE = docker compose exec -T agent python -m

.PHONY: env up health ps logs down validate check cli
.PHONY: download-models check-model check-reranker check-retrieval seed search eval-search rebuild-memory
.PHONY: test dev eval load rule lab-down release-check

env:
	python3 tools/init_env.py

check: env validate
	docker compose config --quiet

up: check
	docker compose up --build -d --wait --wait-timeout 180
	@test -f uv.lock || docker compose cp agent:/app/uv.lock ./uv.lock
	$(MAKE) health
	$(MAKE) seed

health: ps
	$(AGENT_MODULE) tools.check_stack
	docker compose exec -T postgres sh -ec 'PGPASSWORD="$$AGENT_DB_PASSWORD" psql -h 127.0.0.1 -U nimbus_agent -d nimbusdesk -v ON_ERROR_STOP=1' < infra/postgres/check.sql
	docker compose exec -T postgres sh -ec 'PGPASSWORD="$$DOMAIN_DB_PASSWORD" psql -h 127.0.0.1 -U nimbus_domain -d nimbusdesk -v ON_ERROR_STOP=1' < infra/postgres/check.sql

ps:
	docker compose ps

logs:
	docker compose logs --tail 60

down:
	docker compose down

validate:
	python3 tools/validate_data.py

download-models: env
	docker compose build agent

check-model:
	$(AGENT_MODULE) nimbus.embeddings

check-reranker:
	$(AGENT_MODULE) nimbus.reranker

check-retrieval:
	$(AGENT_MODULE) tools.check_retrieval

seed: validate
	docker compose exec -T domain python -m nimbus.domain
	$(AGENT_MODULE) nimbus.retrieval --index

export QUERY
search:
	$(AGENT_MODULE) nimbus.retrieval --query "$$QUERY"

eval-search:
	@$(AGENT_MODULE) tools.eval_search

rebuild-memory:
	$(AGENT_MODULE) tools.rebuild_memory

cli:
	./desk $(ARGS)

test dev eval load rule: check
	python3 tools/lab.py $@

lab-down:
	python3 tools/lab.py down

release-check: test
