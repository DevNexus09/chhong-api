.PHONY: install run test test-prod

PORT ?= 8000
PROD_URL ?= https://chhong-api-production.up.railway.app

install:
	uv sync

run:
	uv run uvicorn main:app --reload --port $(PORT)

# Starts a throwaway server (one worker, fresh rule cache), runs the suite against it, stops it.
# Refuses to run if PORT is taken: pytest would silently test that server instead.
test:
	@! lsof -ti :$(PORT) >/dev/null || { echo "Port $(PORT) in use (make run?). Stop it or use PORT=8001."; exit 1; }
	@rm -rf ./data/test-cache
	@DATA_DIR=./data/test-cache uv run uvicorn main:app --workers 1 --port $(PORT) & PID=$$!; \
	for i in $$(seq 1 50); do curl -sf http://localhost:$(PORT)/health >/dev/null && break; sleep 0.2; done; \
	DATA_DIR=./data/test-cache BASE_URL=http://localhost:$(PORT) uv run pytest -q; RC=$$?; \
	kill $$PID; exit $$RC

test-prod:
	@test -n "$(PROD_URL)" || (echo "Set PROD_URL=https://..." && exit 1)
	BASE_URL=$(PROD_URL) uv run pytest -q
