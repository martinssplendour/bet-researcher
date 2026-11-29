# Phase 1 Handoff: Deterministic Football Evidence

Phase 1 owns provider access, caching, reusable facts and the code-only goals baseline. Phase 2
must not call API-Football directly or recalculate the baseline.

## Phase 2 input

`services/statistical_fact_sheet.py` exposes `StatisticalFactSheet`, containing:

- fixture, competition and season identifiers
- blended home/away league goal averages
- each team's weighted 12-match history and shrunk attack/defence rating
- validated season statistics and current standing
- official injuries grouped by team
- locally sourced head-to-head history
- current pre-match odds snapshots
- `baseline_expected_goals` for the home and away teams

Phase 2 may enrich this with recent news and apply bounded multipliers through
`domain.expected_goals.apply_adjustment`. It must not replace the baseline or persist the user
report.

## Provider budget contract

- With no date, `FixtureResolver` calls `/teams?search=` using progressively broader normalized
  fragments, then checks up to 50 `/fixtures?team=&next=` results for the requested opponent.
  Team-search responses and fixture responses use the shared PostgreSQL cache.
- When a date is supplied, ticket fixtures remain grouped by date: one `/fixtures?date=` call per
  distinct date. An exact fixture ID is fetched directly and remains authoritative.
- All candidate fixtures are ranked using normalized team-name similarity. Low-confidence and
  ambiguous matches are never guessed.
- Fixture and injury endpoints use batches of up to 20 IDs when IDs are already known.
- Head-to-head reads completed fixtures from PostgreSQL first; the provider is a cache-miss
  fallback.
- Successful responses use the Supabase `bet_researcher_api_cache` table.
- The client checks `/status` before its first non-cached request, spaces network calls by 6.1
  seconds, reads the official limit headers and protects the final 15 requests each UTC day.
- Cached requests do not initialize quota state and do not open a provider connection.

## Ownership boundary

Phase 1 files are under `integrations/api_football_*`, `repositories/api_football_*`,
`services/fixture_resolver.py`, `services/head_to_head_loader.py`, and
`services/statistical_fact_sheet.py`. Phase 2 should add separate Gemini integration, prompt and
analyst files and consume the fact-sheet service as its input boundary.
