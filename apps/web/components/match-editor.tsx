"use client";

import { CalendarClock, ListPlus, MessageSquareText, Trash2 } from "lucide-react";

import { MARKET_OPTIONS, PERIOD_OPTIONS } from "@/lib/market-labels";
import type { Market, MatchDraft, SelectionDraft } from "@/lib/types";

interface MatchEditorProps {
  match: MatchDraft;
  index: number;
  canRemove: boolean;
  onChange: (match: MatchDraft) => void;
  onRemove: () => void;
}

function newMarketSelection(): SelectionDraft {
  return {
    id: crypto.randomUUID(),
    entry_mode: "market",
    market: "home_win",
    period: "full_time",
  };
}

function newNaturalSelection(): SelectionDraft {
  return {
    id: crypto.randomUUID(),
    entry_mode: "natural",
    prediction: "",
    period: "full_time",
  };
}

function optionFor(market: Market | undefined) {
  return MARKET_OPTIONS.find((option) => option.value === market);
}

export function MatchEditor({ match, index, canRemove, onChange, onRemove }: MatchEditorProps) {
  function updateSelection(id: string, update: Partial<SelectionDraft>) {
    onChange({
      ...match,
      selections: match.selections.map((selection) =>
        selection.id === id ? { ...selection, ...update } : selection,
      ),
    });
  }

  function changeMarket(selection: SelectionDraft, market: Market) {
    const option = optionFor(market);
    updateSelection(selection.id, {
      market,
      line: option?.needsLine ? (selection.line ?? 0.5) : undefined,
      score: option?.needsScore ? (selection.score ?? [1, 0]) : undefined,
    });
  }

  function removeSelection(id: string) {
    onChange({
      ...match,
      selections: match.selections.filter((selection) => selection.id !== id),
    });
  }

  return (
    <fieldset className="match-editor">
      <legend className="sr-only">Match {index + 1}</legend>
      <div className="match-editor__heading">
        <div>
          <span className="eyebrow">Match {String(index + 1).padStart(2, "0")}</span>
          <p>Fixture details</p>
        </div>
        {canRemove ? (
          <button
            type="button"
            className="icon-button icon-button--danger"
            onClick={onRemove}
            aria-label={`Remove match ${index + 1}`}
          >
            <Trash2 aria-hidden="true" size={17} />
          </button>
        ) : null}
      </div>

      <div className="team-grid">
        <label>
          <span>Home team</span>
          <input
            required
            value={match.home_team}
            onChange={(event) => onChange({ ...match, home_team: event.target.value })}
            placeholder="e.g. Arsenal"
            autoComplete="off"
          />
        </label>
        <span className="versus" aria-hidden="true">v</span>
        <label>
          <span>Away team</span>
          <input
            required
            value={match.away_team}
            onChange={(event) => onChange({ ...match, away_team: event.target.value })}
            placeholder="e.g. Chelsea"
            autoComplete="off"
          />
        </label>
      </div>

      <div className="field-grid">
        <label>
          <span>Match date <small>optional</small></span>
          <div className="input-with-icon">
            <CalendarClock aria-hidden="true" size={16} />
            <input
              type="date"
              value={match.kickoff}
              onChange={(event) => onChange({ ...match, kickoff: event.target.value })}
              aria-describedby={`match-date-help-${match.client_match_id}`}
            />
          </div>
          <small className="field-help" id={`match-date-help-${match.client_match_id}`}>
            Leave blank to research the next available fixture.
          </small>
        </label>
        <label>
          <span>Fixture ID <small>optional</small></span>
          <input
            type="number"
            min="1"
            inputMode="numeric"
            value={match.fixture_id ?? ""}
            onChange={(event) =>
              onChange({
                ...match,
                fixture_id: event.target.value ? Number(event.target.value) : undefined,
              })
            }
            placeholder="API-Football ID"
          />
        </label>
      </div>

      <div className="selection-list">
        <div className="selection-list__heading">
          <span>Predictions <small>optional</small></span>
          <span>{match.selections.length}/6</span>
        </div>
        {!match.selections.length ? (
          <p className="selection-list__empty">
            Choose a market, write it naturally, or leave this empty for match facts only.
          </p>
        ) : null}

        {match.selections.map((selection) => {
          const option = optionFor(selection.market);
          return (
            <div className="selection-row" key={selection.id}>
              <span className="selection-row__mode">
                {selection.entry_mode === "market" ? "Market" : "AI reads this"}
              </span>
              {selection.entry_mode === "market" ? (
                <div className="selection-row__fields">
                  <label>
                    <span className="sr-only">Match period</span>
                    <select
                      value={selection.period}
                      onChange={(event) =>
                        updateSelection(selection.id, {
                          period: event.target.value as SelectionDraft["period"],
                        })
                      }
                    >
                      {PERIOD_OPTIONS.map((period) => (
                        <option value={period.value} key={period.value}>{period.label}</option>
                      ))}
                    </select>
                  </label>
                  <label className="market-field">
                    <span className="sr-only">Market</span>
                    <select
                      required
                      value={selection.market}
                      onChange={(event) => changeMarket(selection, event.target.value as Market)}
                    >
                      {MARKET_OPTIONS.map((market) => (
                        <option value={market.value} key={market.value}>{market.label}</option>
                      ))}
                    </select>
                  </label>
                  {option?.needsLine ? (
                    <label>
                      <span className="sr-only">Goal or handicap line</span>
                      <input
                        required
                        type="number"
                        step="0.5"
                        value={selection.line ?? 0.5}
                        onChange={(event) =>
                          updateSelection(selection.id, { line: Number(event.target.value) })
                        }
                        placeholder="Line"
                      />
                    </label>
                  ) : null}
                  {option?.needsScore ? (
                    <div className="score-fields" aria-label="Correct score">
                      <input
                        required
                        type="number"
                        min="0"
                        max="10"
                        value={selection.score?.[0] ?? 1}
                        onChange={(event) =>
                          updateSelection(selection.id, {
                            score: [Number(event.target.value), selection.score?.[1] ?? 0],
                          })
                        }
                        aria-label="Home goals"
                      />
                      <span>–</span>
                      <input
                        required
                        type="number"
                        min="0"
                        max="10"
                        value={selection.score?.[1] ?? 0}
                        onChange={(event) =>
                          updateSelection(selection.id, {
                            score: [selection.score?.[0] ?? 1, Number(event.target.value)],
                          })
                        }
                        aria-label="Away goals"
                      />
                    </div>
                  ) : null}
                </div>
              ) : (
                <label className="prediction-field">
                  <span className="sr-only">Prediction to interpret and calculate</span>
                  <input
                    required
                    maxLength={300}
                    value={selection.prediction ?? ""}
                    onChange={(event) =>
                      updateSelection(selection.id, { prediction: event.target.value })
                    }
                    placeholder="e.g. First half over 0.5 goals"
                  />
                </label>
              )}
              <label className="odds-field">
                <span className="sr-only">Bookmaker decimal odds, optional</span>
                <input
                  type="number"
                  min="1.01"
                  max="1000"
                  step="0.01"
                  value={selection.offered_odds ?? ""}
                  onChange={(event) =>
                    updateSelection(selection.id, {
                      offered_odds: event.target.value ? Number(event.target.value) : undefined,
                    })
                  }
                  placeholder="Bookmaker odds"
                />
              </label>
              <button
                type="button"
                className="icon-button"
                onClick={() => removeSelection(selection.id)}
                aria-label="Remove prediction"
              >
                <Trash2 aria-hidden="true" size={16} />
              </button>
            </div>
          );
        })}

        {match.selections.length < 6 ? (
          <div className="selection-actions">
            <button
              type="button"
              className="text-button"
              onClick={() =>
                onChange({ ...match, selections: [...match.selections, newMarketSelection()] })
              }
            >
              <ListPlus aria-hidden="true" size={16} /> Choose a market
            </button>
            <button
              type="button"
              className="text-button"
              onClick={() =>
                onChange({ ...match, selections: [...match.selections, newNaturalSelection()] })
              }
            >
              <MessageSquareText aria-hidden="true" size={16} /> Write it naturally
            </button>
          </div>
        ) : null}
      </div>
    </fieldset>
  );
}
