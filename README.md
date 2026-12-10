# Night Watch: a real-time fraud rule engine

Night Watch is Byte City Bank's rule engine for the RUET CSE Fest 2K27 AI Hackathon, Mission 01. A grader
streams simulated banking "nights" (sessions) to it. Each event gets exactly one decision back, synchronously:

- `GET /health` returns `{"status":"ok"}`.
- `POST /decide` takes one event and returns `APPROVE`, `HOLD` or `DECLINE` (money events) or `ACK`
  (everything else). Money events also get their reason codes, matched rules, actions, the balance after
  the event, the facts the rules read, and an explanation. Invalid events get `400`/`409` with
  `{"error": "<CODE>"}`.

The fraud rules arrive as **spoken English** and can be replaced in the middle of a night. Events arrive
late, twice, out of order, or never, and many nights run at once.

## Architecture

```
POST /decide
  └─ validate.py      arrival checks → 400 MALFORMED_JSON / MISSING_FIELD / INVALID_FIELD /
  │                   UNKNOWN_TYPE / UNKNOWN_SESSION / UNKNOWN_ACCOUNT (never waits, never stored)
  └─ night.py         one in-memory Night per session_id: balances, holds, freezes, history,
  │                   live ruleset, HOLDs per Dhaka hour, confirmed-fraud payees
  └─ sequencer.py     per night: strict seq order, duplicates → the stored answer,
  │                   changed payload → 409 PAYLOAD_MISMATCH, missing seq given up after
  │                   gap_timeout_ms (later copy → 409 STALE_SEQ), nobody waits past 7.5 s
  └─ pipeline.py      Problem Statement §10.2 steps 1–7 for money events, analyst verdicts,
                      RULES_UPDATE; a crash is logged and the seq still gets an answer
       ├─ features.py   every built-in fact + all 49 f.* features as a declared registry
       ├─ engine.py     rule evaluation: strict JSON types, priority/id order, stop, default
       └─ compiler/     English rule text → compiled rule (cache → parser → LLM)
          rule_parser/  deterministic English parser used by the compiler
```

- **One process, one worker, all state in memory.** Each night has its own `asyncio.Lock`, so one night
  never blocks another. Processing runs in its own task, so a dropped client can't interrupt a night.
- **Sequencer.** A later seq waits for the missing one. The gap timer gives that seq up after
  `config.gap_timeout_ms` (1500 ms). Duplicates are matched on the event without `received_at`.
- **Pipeline.** In order: money in is credited; a frozen account gets `ACCOUNT_FROZEN`; a balance below
  the amount gets `INSUFFICIENT_FUNDS`; the rule engine runs; hold capacity is checked per Dhaka-clock
  hour; FREEZE is applied only from a matched DECLINE rule; then the money moves and the response is
  stored. INTERNAL transfers credit the payee on APPROVE, or on a later LEGIT verdict.
- **Features registry** (`app/features.py`). Every row of the keyword table is one declaration, for
  example `"f.out_count_10m": Count(types=OUT, key="account_id", window=10)`. A single function applies the
  shared rules: same key value, window `[t−W, t]` with both ends included, the current event counted only
  where the table says so, and a missing key giving `null`.
- **Rule compiler** (`app/compiler/`). Each rule text goes through these steps in order:
  1. **Cache** by exact text: in memory, plus `$DATA_DIR/rule_cache.json`, seeded with Night 0's texts.
  2. **Deterministic parser** (`app/rule_parser/`), which follows the desk's wording conventions
     (Rule Language §1.7) and the keyword table. It returns a rule only when exactly one reading and
     exactly one keyword fit. Otherwise it says nothing, and no API call is wasted on rules it can read.
  3. **LLM**, batched, through free-tier OpenAI-compatible endpoints: **Groq first, Gemini as backup**
     (`PRIMARY=groq`). Models rotate and cool down on 429/413/5xx.

  Every LLM answer goes through a **deterministic outcome check**. The decision, reason, freeze and stop
  words are read from the text and override the model. A validator then checks the operators, value
  types and keywords. A rule not compiled in time "never matches" for that event only. The service never
  answers 422.

## Run and test locally

Requires [uv](https://docs.astral.sh/uv/).

```bash
make install     # .venv from uv.lock
make run         # http://localhost:8000
make test        # starts a throwaway server (fresh rule cache), runs every test against it
BASE_URL=https://<your-domain> uv run pytest -q tests/test_nights.py   # replay the nights on a deployment
```

The tests:

- `tests/test_nights.py` replays every file in `tests/nights/` in the Night 0 format and compares every
  graded field. This covers Night 0, six scenario nights (hold capacity, freeze, verdicts, out-of-order
  with lost events, a 30-request rush, rules updates reading earlier history) and eight blind
  spec-derived nights.
- Unit and HTTP tests cover validation, the sequencer, the engine's type traps, all 49 features,
  hardening/load (5 nights in parallel, deterministic across runs), the parser and the compiler wiring.

The LLM test is skipped when no API key is set.

## Deploy notes (Railway)

- Build: the `Dockerfile`. Health check: `/health` (`railway.json`).
- **Exactly 1 replica.** Night state is in memory.
- **Volume at `/data`** and `DATA_DIR=/data`, so the rule cache survives restarts.
- Variables: `GROQ_API_KEY`, `GEMINI_API_KEY`, `PRIMARY`, `GROQ_MODELS`, `GEMINI_MODELS`. They can also go
  in a local `.env`, which is never committed. Never put key values in the repository.
- Deploy only committed code: the deployed hash must equal `git rev-parse HEAD`.

## AI tools used

- **Claude Code** (Anthropic) wrote this code from the problem statement and rule language, with the
  team directing each step, reviewing it and testing it.
- **At runtime**, rule texts the deterministic parser can't read are compiled by free-tier LLM APIs:
  **Groq** (primary) and **Google Gemini** (backup). Results are cached by exact text, so a repeated
  rule costs no API call.
