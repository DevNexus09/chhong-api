.PHONY: install run test test-prod

PORT ?= 8000
PROD_URL ?= https://contest-api-production-72602bd7.up.railway.app

install:
	uv sync

run:
	uv run uvicorn main:app --reload --port $(PORT)

# Starts a throwaway server on a test DB, runs the suite against it, stops it.
# Refuses to run if PORT is taken: pytest would silently test that server and its app.db.
test:
	@! lsof -ti :$(PORT) >/dev/null || { echo "Port $(PORT) in use (make run?). Stop it or use PORT=8001."; exit 1; }
	@rm -f ./data/test.db*
	@DB_PATH=./data/test.db uv run uvicorn main:app --port $(PORT) & PID=$$!; \
	for i in $$(seq 1 50); do curl -sf http://localhost:$(PORT)/health >/dev/null && break; sleep 0.2; done; \
	BASE_URL=http://localhost:$(PORT) uv run pytest -q; RC=$$?; \
	kill $$PID; exit $$RC

test-prod:
	@test -n "$(PROD_URL)" || (echo "Set PROD_URL=https://..." && exit 1)
	BASE_URL=$(PROD_URL) uv run pytest -q
