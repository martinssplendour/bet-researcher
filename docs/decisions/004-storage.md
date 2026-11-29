# ADR 004: Storage (PostgreSQL)

## Status

Accepted (26 Nov 2026), amended 27 Nov 2026. Replaces the earlier choice of SQLite for local
development.

## Context

The engine stores reusable football facts: fixtures and results, team and player statistics,
historical lineups and historical odds. Multiple imports or API requests may write at the same
time.

User research reports, ticket verdicts and individual predictions are short-lived. They remain in
browser/session memory until refreshed and are removed when the match finishes. They must not be
written to PostgreSQL.

## Decision

PostgreSQL everywhere:

- **Local:** Postgres 17 from `docker-compose.yml`, bound to localhost only.
- **Production:** Supabase PostgreSQL through the SSL session pooler.
- **Access:** SQLAlchemy 2 (async, asyncpg) with Alembic migrations. `DATABASE_URL` is required;
  the engine will not start without it.
- **Isolation:** Bet Researcher's reusable facts and Alembic revision use `bet_researcher_`-prefixed
  tables so a shared Supabase project cannot confuse another application's migration history.

## Consequences

- Better: development matches production. Concurrent imports work and completed facts are fetched
  from API-Football only once.
- Worse: Docker is needed for local development.
- Know: all database access goes through `repositories/`. Each concurrent task uses its own session, because async SQLAlchemy sessions must not be shared between tasks. Queries use the ORM or bound parameters, never string building.
- Know: the absence of research and ticket tables is intentional. Accuracy is measured by running
  reproducible backtests, not by retaining users' reports.

## Alternatives Considered

- SQLite for development: no setup, but development drifts from production and concurrent writes fail once workers exist.
- JSON files: no migrations or queries; outgrown quickly.
