# ADR 005: Background Jobs

## Status

Accepted (26 Nov 2026). A separate worker is deferred until import volume requires it.

## Context

Two kinds of background work may exist:

- **Ticket analysis:** when a user submits games, they are analysed sequentially while the browser shows progress. This protects the external API budget and makes the active research easier to follow.
- **Scheduled work:** daily imports of newly completed matches, news and injury updates, optional
  pre-match lineup checks, and deletion of expired temporary cache entries. The product does not
  ingest live in-play data.

## Decision

1. **Ticket analysis (v1)** runs inside the API process as asyncio tasks behind one shared research
   lock, so only one match performs external research at a time. Progress and results stay
   in browser/session memory and are removed when the match finishes. No jobs table or queue is
   needed.
2. **Scheduled work** is deferred. Start with a resumable command that imports historical data and
   a daily platform cron job. Add a separate worker backed by Redis only if pre-match monitoring or
   workload volume later requires it. At that point choose between:
   - **Celery + Celery Beat:** mature, with built-in periodic scheduling.
   - **arq:** lighter and asyncio-native, which fits FastAPI.

   Redis is added to `docker-compose.yml` at the same time.

## Consequences

- Better: no unused infrastructure early; fewer moving parts while the analysis workflow is built.
- Worse: one decision stays open until the worker is needed.
- Know: user research never moves into the database. If a worker is later added, it handles shared
  imports and cache cleanup only. Celery does not officially support Windows; on Windows the worker
  runs in Docker or WSL2.

## Alternatives Considered

- Celery + Redis from day one: proven, but adds two services before any scheduled job exists.
- APScheduler inside the API process: simple, but jobs stop when the API restarts and break with more than one API instance.
