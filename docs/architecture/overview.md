# Architecture Overview

## What the system does

A user asks a natural-language football question, pastes ticket text, uploads a PNG/JPEG/WebP bet-slip screenshot, or enters fixtures manually. The query orchestrator turns a complete question into validated, editable match requests and asks for clarification instead of guessing when a fixture is ambiguous. Gemini converts a slip into editable picks; the engine can resolve the next scheduled fixture from the two team names, so the match date is only an optional disambiguation hint. A prediction can use the restored market controls or natural wording. Natural wording is translated into the same deterministic market contract before code calculates its probability and fair odds. The method is in [../method.md](../method.md).

## System context

```text
                +------------------+
  Browser  ---> |  Web (Next.js)   |   ticket input, progress, results pages
                +--------+---------+
                         | HTTP + Server-Sent Events (progress)
                +--------v---------+
                |  Engine (Python) |   analysis workflow, maths, storage
                +--+------------+--+
                   |            |
      +------------v--+      +--v------------------+
      | API-Football  |      | Google Gemini       |
      | match data    |      | news search, analyst|
      +---------------+      | slip image reading  |
                             +---------------------+
                   Database: PostgreSQL (Docker locally, Supabase in production)
```

## Request lifecycle (one ticket)

1. The browser may send a natural-language question to the orchestrator. Gemini returns a schema-constrained request type. Forecast questions produce only match identities, optional user-supplied date hints, prediction wording and offered odds; historical, post-match and general football questions produce a self-contained question for a separate grounded-search researcher. Code validates the plan and either asks for clarification, returns an answer with sources, or creates forecast jobs. The browser can alternatively send ticket text or a base64 screenshot to the ticket-reader endpoint; Gemini returns validated readable picks plus anything unclear, and the browser turns readable picks into editable match cards.
2. After the user confirms teams and optional predictions, the web submits up to 12 matches with an anonymous browser-session ID. A prediction may already be structured by the market controls or may be natural text. Dates and API-Football fixture IDs are optional hints.
3. FastAPI creates short-lived process-local jobs and batches fixture and injury preparation across the ticket.
4. Matches run one at a time. Each one follows fixture resolution → historical window → on-demand cached goal-event timing → ratings → deterministic baseline → natural-language market resolution when needed → grounded news scout → bounded analyst adjustment → full-time and, when relevant, half-time score tables. With no date, the resolver progressively broadens a fuzzy home-team search and checks that team's next scheduled fixtures for the requested opponent. A supplied date narrows the global daily fixture list. SSE streams workflow progress.
5. Code settles every supported prediction against the appropriate score table and returns its probability and fair odds. Multiple supported selections on the same match are settled together on the same simulated score; selections from different matches are never multiplied into a ticket price. The browser fetches completed reports and refresh explicitly deletes the old job.
6. Server and browser copies expire at kickoff plus three hours; they are never written to PostgreSQL.

## Production runtime wiring

During FastAPI startup, the production lifespan creates the SQLAlchemy engine and session factory,
PostgreSQL-backed API-Football cache, historical fixture store, shared API-Football client, shared
Gemini client, fact-sheet source, integrated goals pipeline and research-job coordinator. The ticket
reader uses that same Gemini client. Shutdown closes both external clients and disposes the database
engine.

## Module boundaries (engine)

| Module | Owns | Must not |
| --- | --- | --- |
| `core/` | settings (fail fast), logging, error types | contain business rules |
| `domain/` | the method's maths and rules: history window, league averages, ratings, expected goals, scorelines, markets, odds, verdicts, tickets | do I/O, call APIs, read settings |
| `integrations/` | API-Football client, Gemini client: HTTP, retries, response validation | contain business rules |
| `repositories/` | storing and loading reusable football facts | call external APIs or store user research |
| `services/` | workflows such as match analysis and ticket analysis | contain HTTP or SQL details |
| `prompts/` | versioned Gemini prompts | contain code |
| `api/` | thin HTTP routes | contain business logic |

`domain/` is pure, which makes it fast to test and safe to change: the same inputs always give the same numbers.

## Where failures happen

| Failure | Handling |
| --- | --- |
| API-Football unavailable | Use a fresh PostgreSQL cache entry if present; otherwise retry and fail only the affected job with a safe message |
| API-Football daily allowance reaches its reserve | Refuse additional provider calls; only fresh cached responses remain usable |
| Gemini news failure | Continue with the official API-Football availability list |
| Gemini analyst error or invalid output | Retain the deterministic baseline with low confidence |
| Gemini market resolver error | Existing structured picks still calculate; affected natural-language picks remain visible and unpriced |
| Prediction cannot be represented by a supported goal market | Explain the unsupported condition and leave its probability and fair odds unavailable |
| Gemini text with invented numbers | Rejected by the fact-sheet number check |
| Bet slip image unreadable | Ask the user to confirm or edit the picks |
| Fixture cannot be resolved unambiguously | Fail the job and ask for corrected team names, an optional date, or an API-Football fixture ID |

## Trade-offs accepted

- **Two languages** (Python engine, TypeScript web): better maths and AI tooling, at the cost of two toolchains.
- **No job queue in v1:** ticket analysis runs as asyncio tasks and process-local progress is mirrored
  into the browser. Add a durable queue only when volume requires it
  ([ADR 005](../decisions/005-background-jobs.md)).
- **Modular monolith:** one Next.js app, one FastAPI process and one PostgreSQL database. A separate worker is deferred until real usage requires it.
- **Poisson independence:** slightly under-predicts low draws; Dixon-Coles correction later.

## Data retention

| Data | Location | Retention |
| --- | --- | --- |
| Raw API-Football responses | PostgreSQL cache | Endpoint TTL: 3 hours–10 years; completed event timelines use the long TTL |
| Completed fixture summaries | PostgreSQL historical table | Durable reusable facts |
| Grounded Gemini news | Embedded in the temporary report | Until report expiry or refresh |
| Research jobs and reports | FastAPI process memory | Until refresh/delete or kickoff + 3 hours; unresolved jobs have a 24-hour provisional limit |
| Browser report copy | `sessionStorage` | Same expiry; cleared when the browser session ends |
| User tickets and predictions | No PostgreSQL table | Never permanently persisted |

Accuracy is evaluated through reproducible offline backtests over historical facts. No personal
research history is required.
