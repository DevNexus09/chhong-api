# Contest API

## Setup

Requires [uv](https://docs.astral.sh/uv/). uv installs Python 3.12 for you.

```bash
make install                         # create .venv with pinned deps (uv.lock)
make run                             # http://localhost:8000, data in ./data/app.db
make test                            # starts a throwaway server, runs pytest against it
make test-prod PROD_URL=https://...  # same suite against production
```

Environment variables:

| Name      | Default         | Notes                                    |
|-----------|-----------------|------------------------------------------|
| `DB_PATH` | `./data/app.db` | On Railway: `/data/app.db` (the volume)  |
| `PORT`    | `8000`          | Railway sets this itself                 |

All spec-dependent switches live in `app/config.py`: strict types, extra fields, validation status and the error body shape.

### Deploying on Railway

1. `railway login`, `railway init`, then `railway up` (builds the `Dockerfile`; `railway.json` sets the `/health` healthcheck).
2. Attach a volume at `/data` (`railway volume add --mount-path /data`) and set `DB_PATH=/data/app.db`. Without a volume, the SQLite file is wiped on every deploy.
3. Pick a region near the organisers (Service → Settings → Region).
4. Generate a public domain (`railway domain`) and run `make test-prod PROD_URL=https://<domain>`.
5. **After submission, DISABLE auto-deploy on push** (Service → Settings → Source: disconnect the repo, or turn off auto-deploys). Any redeploy after the deadline means a score of zero.

Keep a single replica: SQLite on a volume cannot be shared between instances.

## Tech Stack

- Python 3.12, FastAPI, Pydantic v2, Uvicorn
- SQLite through stdlib `sqlite3` (WAL mode, foreign keys on, no ORM)
- pytest + httpx; uv for dependencies
- Docker on Railway

## API Overview

| Method | Path      | Success                  |
|--------|-----------|--------------------------|
| GET    | `/health` | 200 `{"status": "ok"}`   |

_TODO: fill from SPEC.md._

Every error is JSON in the shape set in `app/config.py` (default `{"error": {"code": "...", "message": "..."}}`):
validation errors → 400, unknown route → 404, wrong method → 405, unexpected → 500.

## AI Tools Used

- **Claude Code** (Anthropic) wrote the scaffold: error handling, the strict/lax model base, the SQLite helpers, tests and deploy config. All code was reviewed and is understood by the author.
