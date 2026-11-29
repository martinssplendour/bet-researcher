# ADR 006: Natural-Language Research Orchestrator

## Status

Accepted (28 Nov 2026)

## Context

The manual match editor and ticket reader require users to express a research request in the
product's existing input shapes. The next interface also needs to accept questions such as
"Research Arsenal v Chelsea and check over 2.5 goals at 1.90", determine the intended fixtures,
and start the same evidence-backed workflow.

The language model must not become a second analysis engine. Provider calls, statistical inputs,
probabilities and conclusions must remain controlled by the existing validated pipeline.

## Decision

Add a constrained orchestration step before job creation:

```text
natural-language question
        |
        v
Gemini query planner (schema-constrained, no search)
        |
        +-- ambiguous --> clarification question, no job created
        |
        +-- forecast --> validated MatchResearchInput objects
        |                       |
        |                       v
        |             ResearchJobCoordinator
        |                       |
        |                       v
        |      fixture/data loading and match research
        |
        `-- historical/general --> grounded open-question researcher
                                         |
                                         v
                                  answer plus sources
```

For a forecast, the planner may return team names, a user-supplied kickoff hint, natural prediction
wording and explicit decimal odds. For a historical, post-match or general football question, it
may return only a self-contained research question for a separate grounded-search service. Code
assigns client IDs, enforces batch and field limits, validates dates, and submits only complete
plans. The planner itself cannot return fixture-provider URLs, statistics, probabilities, fair
odds, verdicts, evidence or conclusions.

`POST /v1/research/query` returns `needs_clarification` with up to three short questions,
`submitted` with interpreted matches and newly created forecast jobs, or `answered` with a grounded
open-research answer and sources. Existing jobs are replaced only after a complete forecast plan
has passed validation; open questions do not delete match reports.

## Consequences

- Users can start research from one natural-language question without manually translating it
  into product fields.
- The generated plan remains visible and editable in the web workspace.
- Ambiguity fails closed before data calls or job deletion.
- One additional Gemini call is made per natural-language request.
- The planner is deliberately football-specific; broader research intents require a future typed
  tool registry rather than prompt-only expansion.
