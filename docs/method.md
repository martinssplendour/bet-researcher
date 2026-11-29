# Odds Foresight: Match Analysis Method

How the app estimates each team's goals in a match, translates an optional structured or natural-language goal market, and calculates its probability and fair odds from the same forecast. Every match goes through the same steps, in the same order.

**Status:** v1.2, 28 Nov 2026. Numbers marked *(tunable)* are starting values, to be adjusted once we have a track record.

**Connected implementation status (28 Nov 2026):** The production path currently implements ticket
text/image reading, editable structured input, fixture resolution, weighted goal-history windows,
league averages, team ratings, standings, team season summaries, official injuries, grounded recent
news, bounded Gemini adjustments, Poisson scorelines, player evidence, batched historical goal-event
timelines, natural-language market resolution, deterministic probabilities and fair odds, and
temporary reports. Confirmed lineups, fatigue, automatic bookmaker-odds ingestion and backtesting
remain method roadmap and are not current forecast inputs.

---

## Who does what

| | Does |
|---|---|
| **Code** | Collects the data, does every probability and odds calculation, builds a one-page fact sheet, and checks Gemini's output |
| **Gemini** | Translates natural market wording, searches for team news, turns news into player statuses, proposes a capped expected-goals adjustment, and writes evidence-bound explanations |

**Principle:** Gemini never sets the probability or fair odds. Natural wording is translated into a fixed market contract, while code calculates from the score tables. For analysis, Gemini receives a one-page fact sheet plus checked news rather than raw provider responses; every adjustment is capped and must cite a reason.

## Overview

```
A. Gather data
B. History window                 last 12 games, current season first
C. Baseline expected goals        team ratings vs. opponent
D. Form and patterns
E. Players and availability
F. Schedule and motivation
G. Team news                      official list + Gemini news scout (web search)
H. Fact sheet and flags
I. Gemini analyst                 → final expected goals for each team
J. Predictions                    wording → fixed market → code-calculated chance
K. Result                         probability, fair odds and plain explanation
L. Updates and track record
```

Sections A–H are deterministic. Gemini appears in G (news scout), I (goals analyst) and J only as a market-language translator. Its outputs are validated before code uses them.

---

## A. Gather data (code)

Source: API-Football.

1. **Match details:** the user supplies home and away teams; the resolver retrieves the next
   scheduled meeting and its canonical competition, season and kickoff. A user-entered date is an
   optional hint, not a requirement. `/teams`, `/fixtures`
2. **Team matches:** each team's matches this season and last season, in all competitions. For each match: goals for and against, home or away, date, opponent and competition. Recent completed fixtures also supply goal events with elapsed and added time; up to 20 fixture IDs share one cached request. `/fixtures` (by team, season or batched IDs)
3. **League matches:** every match in the league this season and last season, used for league averages. `/fixtures` (by league)
4. **League table:** position, points, games left. `/standings`
5. **Player stats:** the connected forecast pulls goals, assists, minutes, appearances and starts
   from each team's main current-season competition. This avoids treating a short cup run as the
   player's whole season. Last-season carry-over, previous-club records, ratings, penalties and
   cards remain planned. `/players`
6. **Recent player match performances:** up to six recent matches per team are checked for who
   played, who started, goals scored and the team's result. The sample is deduplicated when both
   teams share a fixture and completed responses are cached for long-term reuse. Expected and
   confirmed lineup work remains planned. `/fixtures/players`
7. **Injuries and suspensions** for this match. `/injuries`
8. **Head-to-head:** the last 5–10 meetings. `/fixtures/headtohead`
9. **Bookmaker odds:** the connected goals pipeline does not fetch provider odds. Optional decimal
   odds entered by the user never affect the model probability. After code calculates a supported
   market's fair odds, it may compare that fair price with the user's offered price. Unsupported
   markets never receive a manufactured probability or price.

Provider responses use a persistent TTL cache, and completed fixture summaries are upserted for
durable reuse. The current match path still obtains history through the provider-response cache
before upserting those summaries. This avoids duplicate calls during the cache window while keeping
current-season data fresh.

---

## B. History window (code)

10. **Each team's window is its last 12 matches,** chosen in this priority order, newest first within each tier:

    | Tier | Matches | Weight *(tunable)* |
    |---|---|---|
    | 1 | This season, this competition | 1.0 |
    | 2 | This season, other competitions | 0.7 |
    | 3 | Last season, this competition | 0.5 |

    Fill from tier 1 first and move to the next tier only if there are fewer than 12. Examples:
    - Mid-season league match: all 12 are this season's league games.
    - Early season (4 league games played): 4 league games, plus this season's cup and European games, then last season's league games until there are 12.
    - Champions League match: this season's Champions League games first, then this season's league games.
11. **Special cases** (each one raises a flag for Gemini):
    - **Promoted team:** last season's games were in a lower league, so they get weight 0.3 *(tunable)*.
    - **New manager:** the fact sheet states how many of the 12 games were under the current coach.
    - **Fewer than 6 games** in the window in total: low confidence.
12. **League averages** (home goals per game, away goals per game) come from every league match this season, not just the window. If fewer than 6 rounds have been played, blend in last season's averages.

---

## C. Baseline expected goals (code)

13. **Attack rating** = the team's weighted goals scored per game in the window ÷ the league average goals per team per game.
14. **Defence rating** = the team's weighted goals conceded per game in the window ÷ the same league average.
    Both ratings use all 12 games, home and away together. Splitting 12 games into 6 home and 6 away is too thin; home advantage comes in through step 16 instead.
15. **Protect against small samples.** Pull each rating toward average (1.0) when there are few games:
    `rating = (weighted games × raw rating + 5 × 1.0) ÷ (weighted games + 5)` *(the 5 is tunable)*.
16. **Baseline expected goals:**
    - Home = league average home goals × home attack × away defence
    - Away = league average away goals × away attack × home defence
17. **Bookmaker check.** Turn the odds into chances with the bookmaker's margin removed:
    `chance = (1 ÷ odds) ÷ the sum of (1 ÷ odds) over all outcomes`.
    Compare with our baseline win chance (section J). If they differ by more than 10 percentage points *(tunable)*, flag it, and Gemini must explain the gap.

How to read the ratings: an attack above 1.0 scores more than the league average. A defence above 1.0 concedes more than average, so it is weaker.

---

## D. Form and patterns (code)

18. **Form:** goals scored and conceded per game over the 5 most recent games, compared with the window average, as a percentage (for example, "attack −21%").
19. **Results:** W/D/L run and points per game over the last 5, compared with the window.
20. **Scoring habits** in the window, home and away separately: clean-sheet rate, failed-to-score rate, over 2.5 goals rate, both-teams-score rate.
21. **Goal spread:** the top scorer's share and the top 3's share of the team's goals. Is it a one-man team, or are there many threats?
22. **Head-to-head:** W/D/L, average goals and over 2.5 rate across the last 5–10 meetings. Light weight, because squads change.

---

## E. Players and availability (code)

The connected forecast implements the evidence layer of steps 23–26: current-season player output,
goal share, starts, official availability, and a bounded recent participation sample. Gemini may
use those checked facts, but code still applies no guessed player multiplier. The remaining lineup,
fatigue, suspension-risk and replacement calculations are planned.

23. **Starter evidence:** current-season appearances, starts, minutes and position identify regular
    starters. A more complete games-available starter rate remains planned.
24. **Player output:** current-season goals, assists and share of team goals are connected. Per-90,
    ratings, last-season blending and previous-club records remain planned.
25. **Recent played/missed pattern:** over up to six checked matches, record appearances, starts,
    player goals, the team's W/D/L record and team goals per game when the player played. A missed
    sample of one match is explicitly too small; fewer than three matches on either side is only a
    weak clue and cannot justify a large change by itself. This is association, not proof of cause.
26. **Out or doubtful:** from the official injury list.
27. **Suspension risk:** red cards, and yellow cards against the league's ban threshold. Thresholds differ by league, so they're stored per league.
28. **Returning player:** missed the last 3+ games and is no longer on the injury list, so probably short of match fitness.
29. **Fatigue:** minutes played in the last 7 days, days since the last match, and the rest-day difference between the two teams.
30. **Expected XI:** the usual starters minus unavailable players. Each gap is filled by whoever most often starts in that position. The confirmed lineup replaces it about an hour before kickoff.
31. **Missing share:** the total goal share of players who are out, and separately of players who are out or doubtful.
32. **Lineup strength:** the expected XI's average rating ÷ the usual XI's average rating × 100.
33. **Replacement gap:** the replacement's goals + assists per 90 compared with the missing player's.
34. **Suggested adjustment** (code's starting point for Gemini):
    - **Attack factor:** take the most important missing attacker (highest goal share). `ratio = team goals per game without them ÷ with them`, then `factor = (games without × ratio + 5 × 1.0) ÷ (games without + 5)`.
    - **Defence factor:** the same calculation using goals conceded, for the most important missing defender or keeper.
    - **Team A's suggested multiplier** = A's attack factor × B's defence factor. A missing B centre-back makes A's number go up.

---

## F. Schedule and motivation (code)

Steps 35–36 are roadmap inputs and are not yet calculated by the connected forecast.

35. **Rotation risk:** whether the next match is within 4 days, and how important it is. Importance ranking *(tunable)*: European knockout or final > title or relegation decider > European group or league phase > league > early domestic cup rounds. Also record how many lineup changes this coach usually makes before such games, from this season's and last season's lineups.
36. **Motivation:** the points gap to the title, European places and relegation, compared with the points still available. Code sets flags such as "title race", "relegation fight", "already safe" and "nothing to play for".

---

## G. Team news

37. **Official injury list** (step 26) is the starting point.
38. **Gemini news scout (Gemini with Google Search).**
    - **Code sends:** both teams, the competition, the match date, and the official injury list.
    - **Gemini searches** for news from the last 7 days about the match and both teams. It looks for injuries, doubts, press-conference quotes, predicted lineups, rotation hints, suspensions, illness, the manager's situation and off-field problems. It includes local-language press, which often has team news first.
    - **It returns a list of findings.** Each finding has: the player or topic; a status (out / doubtful / fit / returning / likely rested / other); the claim; the source link; the date; and whether it's confirmed or a rumour.
39. **Code checks the findings:**
    - every source link must appear in the search results Google returned, so no made-up links get through
    - findings older than 7 days are dropped
    - news that contradicts the official list is flagged as "things people might miss", never applied silently
    - all findings are kept inside the temporary report only; they are never written to PostgreSQL
40. **Display requirement:** Google's terms for search grounding require the app to show "Google Search suggestions" next to results that used search. Check the current terms before launch.

---

## H. Fact sheet and flags (code)

41. **Flags.** Rules point Gemini at what matters *(thresholds tunable)*:
    - missing share above 30%
    - fewer than 4 games of with/without history
    - bookmaker gap above 10 points
    - under 3 days' rest
    - high rotation risk
    - form swing above 30%
    - news contradicts the official list
    - new manager (fewer than 5 games)
    - promoted team
    - fewer than 6 games in the window
42. **Fact sheet.** Code bundles everything into one page per match. Example (made-up numbers):

```
MATCH      Bayern (H) vs Opponent · Bundesliga · Sat 15:30
WINDOW     Bayern: 12 league games this season · Opponent: 12 league games this season
BASELINE   Bayern 2.6 · Opponent 0.9 expected goals
BOOKMAKER  Bayern win 74% · our baseline 77% · gap 3 pts

BAYERN
  Form, last 5     2.2 scored / 0.8 conceded per game (window 2.8 / 0.9) → attack −21%
  Lineup strength  78 (usual XI = 100)
  Missing          Kane OUT 41% of goals · Olise DOUBT 19% · Díaz OUT 15% → total 74%
  Without Kane     1.6 goals/game in 3 games (2.9 with him)
  Goal spread      top 3 = 74% of goals (concentrated)
  Suggested adj.   ×0.83
  Schedule         4 days' rest · next: Champions League in 3 days · coach makes 3.1 changes before such games
  Motivation       1st, +4 pts, 22 games left
OPPONENT
  ... same format ...
FLAGS      ⚠ high missing share  ⚠ small sample (3 games)  ⚠ rotation risk
NEWS       [club site, Thu] "Kane will miss the next two weeks with a hamstring problem"
           [local paper, Fri] coach on Olise: "we'll see tomorrow"
```

---

## I. Gemini analyst → final expected goals

43. **A second Gemini call, without search.** Input: the fact sheet plus the checked news findings.
    The analyst uses low thinking and returns fixed-schema output. The connected UI streams workflow
    progress, not model thought summaries. Output, in a fixed format, for each team:
    - a multiplier for that team's expected goals, starting from the suggested adjustment (step 34)
    - a breakdown of that multiplier by factor: players, lineup, news, schedule and motivation, form. The parts must add up to the multiplier, and each becomes one row of "How we reached this forecast"
    - its reasons, each linked to a fact or news finding and written in plain language (see "How results are explained to users")
    - a confidence level: low / medium / high
44. **Code applies the multipliers,** capped between 0.7 and 1.3 (±30%) *(tunable)*. The result is the **final expected goals** for each team.

The scout and the analyst are separate calls so that each output can be checked on its own. It also avoids depending on search and fixed-format output working together in one call, which differs between Gemini versions.

---

## J. Predictions (language by Gemini, pricing by code)

45. **Use the restored market controls or write naturally.** Predictions are optional. The fixed
    goal-market contract covers home/draw/away, double chance, either team to win, match and team
    goal over/under, both teams to score, half-goal handicaps and correct score. Each can apply to
    the full match, first half or second half.
46. **Translate only when needed.** A structured UI or ticket-reader pick goes straight to the
    calculation. For natural text, a small Gemini call returns the market, period, line or score.
    It is explicitly forbidden from returning a probability, fair odds or verdict. If the entire
    wording cannot be represented exactly, no part is silently dropped and the pick stays unpriced.
47. **Split the goal forecast by period.** Code derives first-half scoring and conceding shares from
    complete goal-event timelines in the selected history windows. The shares are pulled toward a
    45% first-half prior when the sample is small. Incomplete timelines are excluded; if no reliable
    timeline is available, the 45% fallback is used. First- and second-half expected goals always
    add back to the full-match forecast.
48. **Calculate the chance and fair odds.** Code builds separate Poisson score tables for the full
    match and both halves, settles the structured condition on the relevant table, and reports
    `fair odds = 1 / probability`. A plain strong/likely/risky/unlikely label is derived from that
    probability. The AI explanation may cite checked form, players, injuries and news but cannot
    change the calculated result.
49. **Keep related conditions coherent.** Several supported selections on one match are settled
    together on the same simulated first and second halves, so linked chances are not multiplied as
    if they were independent. Optional bookmaker odds are compared only after calculation. The app
    does not recommend a stake and does not multiply separate matches into a ticket price.

---

## K. The result

50. **Show each match independently:** expected goals, the combined match explanation, likely
    scores, and each supported prediction's model chance and fair odds. Deeper evidence remains in
    “How we reached this forecast.”
51. **Do not calculate a cross-match ticket chance.** Matches can be related in ways this model does
    not represent reliably, so Odds Foresight prices supported conditions within one match only.

---

## L. Updates and track record

52. **Keep the report temporarily.** The server holds jobs in process memory and the browser mirrors
    them in `sessionStorage`. Refresh deletes and replaces the previous job. An undated job has a
    24-hour provisional expiry only until API-Football resolves its canonical kickoff.
53. **Remove the report and ticket after the match.** Reports expire at kickoff plus a nominal
    three-hour match duration and are then purged. User research, individual predictions and ticket
    verdicts are not stored in PostgreSQL.
54. **Keep only reusable football facts:** completed fixtures, goal-event timelines, historical
    lineups, player statistics and other evidence needed to analyse future matches.
55. **Check accuracy through reproducible offline backtests.** Do our "60%" predictions win about
    60% of the time? Are we closer to the results than the bookmaker? Store aggregate evaluation
    metrics if needed, never users' individual research.

---

## How results are explained to users

Lead with what has happened before, in plain words. Expected goals come after, in brackets.

> "Bayern usually score about 3 at home (2.8 a game in their last 12). Without Kane and Díaz, expect about 2 today (2.10 expected goals)."

- **Team patterns (code):** goals scored and conceded per game over the last 5, 10, 12 and 15 games, at home and away. For example: "Bayern score about 3 a game at home (2.8 in their last 12 · 3.0 in their last 10)." The model itself still uses the 12-game window (step 10); the other windows are shown for context.
- **Streaks (code):** for example, "scored in 12 of their last 12 home games" or "conceded in 10 of their last 12 away games".
- **Player patterns (code):** goals and assists per game turned into simple rates, always with the count behind them. For example: "scores almost every game (11 in 12)", "sets up a goal every 2 games (6 assists in 12)", "scores every 3 games (4 in 12)".
- **With and without (code):** for example, "In the 3 games Kane missed, Bayern scored 1.6 a game."
- **Forecasts:** round expected goals to the nearest whole goal in the sentence ("about 2") and put the exact figure in brackets ("2.10 expected goals").
- **Forecast steps:** each row of "How we reached this forecast" is one plain sentence about the past, followed by its effect in brackets. The effects come from Gemini's per-factor breakdown (step 43).
- **Averages are not promises:** a player who scores about 1 a game still fails to score in roughly 4 games out of 10. Where it helps, show the chance as well, for example "scores in about 6 of 10 games like this".

**Who writes the sentences:** code builds every pattern sentence from templates, so the numbers are always correct. Gemini may join and reword them but must not add any number that isn't in the fact sheet. Code checks that every number in Gemini's text appears in the fact sheet, and rejects the text if one doesn't.

---

## Worked example (made-up numbers)

Bayern at home, with Kane, Olise and Díaz unavailable.

```
C. Baseline
   Bayern:    1.6 league avg home goals × 1.88 attack × 0.88 opponent defence = 2.6
   Opponent:  1.2 league avg away goals × 0.92 attack × 0.83 Bayern defence   = 0.9

E. Suggested adjustment
   Bayern ×0.83 (without Kane: 1.6 vs 2.9 goals/game, 3 games, pulled toward 1.0)

I. Gemini analyst
   "Kane, Olise and Díaz are out: 74% of Bayern's goals. Only 3 games without
    Kane, but the other two absences make it worse, not better."
   Bayern × 0.8 = 2.1      Opponent × 1.0 = 0.9
   Confidence: medium

J. Predictions
   Bayern win
   Model chance 67% · fair odds 1.49 · likely
   Bayern's recent home scoring and the opponent's defensive record support the pick,
   although the missing attackers make a comfortable win less certain.

   First half over 0.5 goals
   Model chance 74% · fair odds 1.35 · strong
   Recent goal times place roughly 45% of the expected scoring in the first half. The displayed
   reason still explains the teams' scoring form and important absences; it does not choose 74%.
```

---

## Known limits (for later)

- **Strength of opponents isn't adjusted for.** A team whose last 12 games were mostly against weak sides will look stronger than it is. Planned fix (ratings v2): fit every team's attack, defence and home advantage together across the league by maximum likelihood, with the Dixon-Coles correction for low scores. That accounts for opponent strength automatically. It replaces the v1 ratings only if back-testing shows it predicts better.
- **Cup games against lower-league teams** can inflate goal numbers. Their lower weight (0.7) softens this but doesn't remove it.
- **Champions League and other cross-league games:** the teams' ratings come from different leagues, so they need a league-strength adjustment (for example using ClubElo). Not in v1.
- **xG instead of goals** in steps 13–14 would give steadier ratings. Later.
- **Posts on X (Twitter)** are often where team news breaks first, and they're poorly covered by web search. Later.
- **Corners, cards, shots and player-event picks** are not goal-score conditions and therefore stay
  unpriced. They need dedicated historical feeds and probability models before they can be added.
- **Goal timing samples can be thin.** First- and second-half prices fall back toward the 45% prior
  when complete event timelines are sparse; the report exposes the evidence limits.
- **Draws:** the Poisson method slightly under-predicts low-scoring draws (0-0, 1-1). A standard correction (Dixon-Coles) can be added later.
- **Model chances are estimates, not certainties.** Fair odds are the model's break-even price before
  bookmaker margin; they are not a reason to stake money.
