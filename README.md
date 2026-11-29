# Odds Foresight

Goals-first football research. A user can ask a football question in natural language, paste ticket text, upload a bet-slip screenshot, or enter fixtures manually. The app estimates how many goals each team will score, translates supported market wording into a fixed calculation, and returns the model chance and fair odds with a plain-language evidence summary.

Research, not betting advice.

## How it works

Each match goes through the same steps, every time:

1. Turn a natural-language question into a validated research plan, or ask for a missing opponent or fixture detail instead of guessing.
2. Resolve fixtures and batch official injury lookups through API-Football.
3. Load both teams' current-season histories plus the competition's current and previous seasons.
4. Build a deterministic expected-goals baseline from league averages and weighted team ratings.
5. When a prediction may refer to a half, load cached goal-event timelines for the recent matches and estimate how each team's goals are split between the first and second half.
6. Use Gemini to find grounded recent news and propose evidence-linked, capped adjustments. Invalid output falls back to the baseline.
7. Let the user choose a supported market or write it naturally. Gemini translates natural wording into the same fixed market contract; it never supplies the chance or price.
8. Calculate the probability, fair odds and any comparison with the user's bookmaker odds from the full-time or half-time goal tables. Unsupported markets stay visible but are not given a made-up price.

The full method is in [docs/method.md](docs/method.md).

## Tech Stack

| Part | Stack |
| --- | --- |
| Engine (`apps/engine`) | Python 3.12, FastAPI, Pydantic, SQLAlchemy 2, asyncpg, Alembic, httpx, Google Gen AI SDK, pytest, Ruff, mypy and Bandit |
| Web (`apps/web`) | Next.js 16, React 19, TypeScript, ECharts and Tailwind/PostCSS |
| Database | PostgreSQL locally; Supabase PostgreSQL through its SSL session pooler in production |

Why: [docs/decisions/001-tech-stack.md](docs/decisions/001-tech-stack.md).

## Repository Layout

```text
apps/engine/            Python analysis engine
apps/web/               Next.js research workspace
docs/                   Method, architecture, decisions, development guides
senior-project-pack/    Reference standards this project follows
```

## Local Setup

Prerequisites: Python 3.12+, Node.js 20+, git, Docker, and uv (`python -m pip install --user uv`).

```bash
cp .env.example .env          # then fill in the API keys; never commit .env
docker compose up -d          # local PostgreSQL on localhost:5432
cd apps/engine
python -m uv sync
python -m uv run alembic upgrade head
```

Use the Supabase session-pooler `DATABASE_URL` instead of Docker when working against the shared
production database. Alembic reads `DATABASE_URL` from the repository-root `.env`.

Run the two applications in separate terminals:

```bash
# Terminal 1
cd apps/engine
python -m uv run uvicorn bet_researcher.api.app:app --reload --port 8000

# Terminal 2
cd apps/web
cp .env.example .env.local
npm install
npm run dev
```

## Environment Variables

| Variable | Required | Purpose |
| --- | --- | --- |
| `APP_ENV` | no | `development`, `test` or `production` (default `development`) |
| `LOG_LEVEL` | no | `DEBUG`, `INFO`, `WARNING` or `ERROR` (default `INFO`) |
| `DATABASE_URL` | yes | PostgreSQL connection used by the engine; production uses Supabase's SSL session pooler |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `POSTGRES_PORT` | for local dev | Used by `docker-compose.yml` to create the local database |
| `API_FOOTBALL_KEY` | yes | API-Football key |
| `API_FOOTBALL_BASE_URL` | no | API-Football base URL |
| `GEMINI_API_KEY` | yes | Google Gemini key |
| `GEMINI_MODEL` | yes | Gemini model name |

The engine refuses to start if a required variable is missing or invalid.

API-Football's free plan is useful for development but currently exposes historical seasons only
through 2024. Production forecasts for current matches require a subscription that includes the
current and previous seasons; the statistical model deliberately refuses to substitute stale data.

## Historical Football Data

`ApiFootballClient` is the validated API-Football integration. It exposes:

- completed fixtures by team or league and season
- fuzzy team lookup plus each team's next scheduled fixtures when no date is supplied; dated hints
  still use one fixture call per distinct date, and optional fixture IDs are authoritative
- head-to-head results, with PostgreSQL history checked before the provider
- league standings and team season statistics
- paginated pre-match bookmaker odds
- recorded starting lineups and substitutes
- match-level player performances
- completed-fixture goal events and their recorded minute, batched for up to 20 fixture IDs
- paginated season player statistics
- fixture injuries and suspensions through free-plan-compatible per-fixture queries

For each uncached match, the connected analysis path makes four historical fixture queries: each
team's current season across competitions, plus the competition's current and previous seasons. It
does not poll live matches. Successful provider responses pass through the PostgreSQL TTL cache,
and `HistoricalFixtureRepository` upserts completed fixture summaries for durable reuse. The
connected forecast now uses current-season player scoring totals and a bounded sample of recent
match performances to identify leading scorers, regular starters and win/draw/loss participation
patterns. When period pricing is needed, recent goal-event timelines are loaded in batches and cached for long-term reuse;
they provide the first-half/second-half split used to price period markets. Completed fixture-player
responses are cached for long-term reuse. Recorded lineup and
bookmaker-odds endpoints remain available but are not production forecast inputs. In the shared
Supabase database, Bet Researcher uses the
`bet_researcher_historical_fixtures` table and its own `bet_researcher_alembic_version` migration
record, leaving other applications' tables and migration history untouched.

Every non-cached provider request first checks the configured account's quota using API-Football's
uncharged status endpoint. The client spaces calls by 6.1 seconds, protects the final 15 daily
requests, reads the provider's daily and per-minute limit headers, and stores successful raw
responses in `bet_researcher_api_cache`. Endpoint-specific expiry ranges from three hours for
changeable data to ten years for completed goal-event timelines; expired entries are purged
opportunistically. The production forecast deliberately skips the bookmaker-odds endpoint.
Optional user-entered odds do not affect the model probability; code compares them with the model's
fair odds only after the probability has been calculated.

`build_statistical_fact_sheet` turns these validated inputs into the deterministic Phase 1 handoff:
league averages, weighted histories, team ratings, official availability, contextual evidence and
the baseline expected goals for both teams. The Phase 2 analyst consumes this object and may only
apply the bounded adjustment defined by the domain model. See
[docs/phase-1-handoff.md](docs/phase-1-handoff.md).

Generated user research is intentionally different. Jobs and reports live only in FastAPI process
memory and are mirrored to browser `sessionStorage`. Refreshing deletes and replaces the old job;
both copies expire at kickoff plus three hours. An undated job gets a 24-hour provisional lifetime
only while its canonical fixture is being resolved, then adopts the resolved match expiry.
PostgreSQL has no user-ticket, prediction, report or verdict table.

## Running Tests

```bash
cd apps/engine
python -m uv run pytest
```

Tests run with coverage and fail below 80%.

The web checks run from `apps/web`:

```bash
npm run typecheck
npm run lint
npm run build
npm audit --omit=dev
```

## Common Commands

Run from `apps/engine`:

| Task | Command |
| --- | --- |
| Tests + coverage | `python -m uv run pytest` |
| Lint | `python -m uv run ruff check .` |
| Format | `python -m uv run ruff format .` |
| Type check | `python -m uv run mypy` |
| Security scan | `python -m uv run bandit -r src` |

## Architecture

- [Architecture overview and module boundaries](docs/architecture/overview.md)
- [Decision records](docs/decisions/)
- [Testing strategy](docs/development/testing.md)
- [Project brief](docs/project-brief.md)

## Deployment

The production database is Supabase PostgreSQL. Web and engine hosting will get a separate decision
record before the first deployment.
