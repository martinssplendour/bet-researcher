# ADR 003: Football Data Source (API-Football)

## Status

Accepted (26 Nov 2026), amended 27 Nov 2026 with the free-plan quota policy.

## Context

The method needs fixtures, results, standings, lineups, player stats, injuries, head-to-head records and odds, for many leagues, from one affordable source.

## Decision

Use API-Football (api-sports.io) for historical and pre-match data. The free plan is suitable for
development and contract testing, but production analysis of current matches requires a plan that
can query the current and previous seasons. The product does not poll matches in
progress: it imports completed fixtures, goal-event timelines, lineups and player performances, then reads them from our
database when analysing a future match.

## Consequences

- Better: one paid key covers every data need in the method.
- Worse: the free plan has a 100-request daily limit and currently restricts historical access to
  seasons 2022–2024, so it cannot power current-season production forecasts.
- Know: finished matches never change, so they are fetched once and stored. All calls go through
  `ApiFootballClient` in `integrations/`, which handles pagination, rate-limit responses, retries
  and response validation.
- Know: goal events for the selected history windows are requested in batches of up to 20 fixture
  IDs and cached with a long TTL. Their recorded minutes provide the evidence for first-half and
  second-half goal splits; incomplete event timelines are excluded rather than guessed.
- Know: users do not need to supply a date. The resolver uses a cached fuzzy team search followed
  by that team's next scheduled fixtures. If a date is supplied, tickets are grouped by date so
  the day is fetched once rather than once per game. Injury lookups use the free-plan-compatible
  `fixture` parameter. Head-to-head reads PostgreSQL first and calls the provider only when local
  history is empty.
- Know: successful responses are cached in Supabase with endpoint-specific freshness. The client
  checks account status before the first non-cached call, spaces calls by 6.1 seconds, and refuses
  to spend the final 15 daily requests. API-Football's response headers remain authoritative.

## Alternatives Considered

- Sportmonks: richer (xG add-on) but more expensive.
- football-data.org: free, but lacks injuries and lineups.
- Scraping (SofaScore, FotMob, Transfermarkt): breaks their terms; not acceptable for a public product.
