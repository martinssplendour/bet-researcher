import type { Market, MatchPeriod } from "@/lib/types";

export const PERIOD_OPTIONS: Array<{ value: MatchPeriod; label: string }> = [
  { value: "full_time", label: "Full match" },
  { value: "first_half", label: "First half" },
  { value: "second_half", label: "Second half" },
];

export const MARKET_OPTIONS: Array<{
  value: Market;
  label: string;
  needsLine?: boolean;
  needsScore?: boolean;
}> = [
  { value: "home_win", label: "Home win" },
  { value: "draw", label: "Draw" },
  { value: "away_win", label: "Away win" },
  { value: "home_or_draw", label: "Home or draw" },
  { value: "away_or_draw", label: "Away or draw" },
  { value: "home_or_away", label: "Home or away" },
  { value: "total_over", label: "Total goals over", needsLine: true },
  { value: "total_under", label: "Total goals under", needsLine: true },
  { value: "both_score_yes", label: "Both teams score — yes" },
  { value: "both_score_no", label: "Both teams score — no" },
  { value: "home_over", label: "Home team over", needsLine: true },
  { value: "home_under", label: "Home team under", needsLine: true },
  { value: "away_over", label: "Away team over", needsLine: true },
  { value: "away_under", label: "Away team under", needsLine: true },
  { value: "home_handicap", label: "Home handicap", needsLine: true },
  { value: "away_handicap", label: "Away handicap", needsLine: true },
  { value: "correct_score", label: "Correct score", needsScore: true },
];

export function marketLabel(
  market: Market,
  line: number | null = null,
  score: [number, number] | null = null,
  period: MatchPeriod = "full_time",
): string {
  const label = MARKET_OPTIONS.find((option) => option.value === market)?.label ?? market;
  const periodLabel = PERIOD_OPTIONS.find((option) => option.value === period)?.label;
  const prefix = period === "full_time" ? "" : `${periodLabel} · `;
  if (score !== null) return `${prefix}${label} ${score[0]}–${score[1]}`;
  if (line === null) return `${prefix}${label}`;
  const sign = line > 0 && market.includes("handicap") ? "+" : "";
  return `${prefix}${label} ${sign}${line}`;
}
