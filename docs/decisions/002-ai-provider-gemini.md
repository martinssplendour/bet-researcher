# ADR 002: AI Provider (Google Gemini)

## Status

Accepted (26 Nov 2026)

## Context

The method needs an AI to search for team news, read bet slip screenshots, and reason over a fact sheet while the product shows clear workflow progress to the user.

## Decision

Use Google Gemini through the official `google-genai` Python SDK. A match can use three narrowly scoped calls:

1. **Market resolver, only when needed:** converts a natural-language prediction into a supported market, period, line or score. Structured UI and ticket-reader picks bypass this call. It never returns a probability, price or verdict.
2. **News scout:** Gemini with Google Search; returns findings with source links and dates.
3. **Analyst:** no search; reads the fact sheet and returns capped multipliers, a per-factor breakdown, evidence summaries and confidence in a fixed JSON format. The UI receives workflow-stage progress, not model thought summaries.

Ticket text and screenshots use a separate vision/text call before match research.

The model name is configuration (`GEMINI_MODEL`), not code.

## Consequences

- Better: one provider for search, vision and reasoning. Separate calls keep each output checkable.
- Worse: Google's search-grounding terms require showing "Google Search suggestions" in the UI.
- Know: Gemini never prices a market. Code caps every multiplier, rejects text with numbers missing from the fact sheet, and calculates probabilities and fair odds from score tables.

## Alternatives Considered

- Claude or OpenAI models: comparable reasoning. The project owner chose Gemini.
- One combined call: simpler, but search and fixed-format output don't combine reliably on every model version.
