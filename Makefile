.PHONY: setup up down logs services test frontend-check smoke backup
setup:           ## create .env with random secrets
	./deploy/setup.sh
up: setup        ## build and start everything on http://localhost
	docker compose up -d --build
down:
	docker compose down
logs:
	docker compose logs -f --tail 100
services:        ## PostgreSQL and Redis for tests and development
	docker run -d --name nexus-dev-pg -p 5432:5432 -e POSTGRES_USER=nexus -e POSTGRES_PASSWORD=nexus -e POSTGRES_DB=nexus pgvector/pgvector:pg16
	docker run -d --name nexus-dev-redis -p 6379:6379 redis:8-alpine
test:            ## lint and the full backend test suite
	./scripts/test.sh
frontend-check:
	cd frontend && npm ci && npm run typecheck && npm run build
smoke:           ## check a running deployment: make smoke URL=https://...
	python3 scripts/smoke.py $(or $(URL),http://localhost)
backup:
	docker compose exec -T backup bash /backup.sh now
