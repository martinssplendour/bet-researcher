export type Market =
  | "home_win"
  | "draw"
  | "away_win"
  | "home_or_draw"
  | "away_or_draw"
  | "home_or_away"
  | "total_over"
  | "total_under"
  | "both_score_yes"
  | "both_score_no"
  | "home_over"
  | "home_under"
  | "away_over"
  | "away_under"
  | "home_handicap"
  | "away_handicap"
  | "correct_score";

export type MatchPeriod = "full_time" | "first_half" | "second_half";

export type SelectionEntryMode = "market" | "natural";

export interface SelectionDraft {
  id: string;
  entry_mode: SelectionEntryMode;
  prediction?: string;
  market?: Market;
  period: MatchPeriod;
  line?: number;
  score?: [number, number];
  offered_odds?: number;
}

export interface MatchDraft {
  client_match_id: string;
  fixture_id?: number;
  home_team: string;
  away_team: string;
  kickoff: string;
  selections: SelectionDraft[];
}

export interface TicketReadPick {
  home_team: string;
  away_team: string;
  prediction: string;
  market: Market | null;
  period: MatchPeriod | null;
  line: number | null;
  score: [number, number] | null;
  odds: number | null;
  as_written: string;
  competition: string | null;
  kickoff_date: string | null;
}

export interface UnclearTicketPick {
  as_written: string;
  problem: string;
  home_team: string;
  away_team: string;
}

export interface TicketReading {
  picks: TicketReadPick[];
  unclear: UnclearTicketPick[];
  total_odds: number | null;
  prompt_version: string;
  model_version: string | null;
}

export interface ExpectedGoals {
  home: number;
  away: number;
}

export interface ForecastFactor {
  label: string;
  effect: number;
  reason: string;
  side: "home" | "away" | "match";
  evidence_ids: string[];
}

export interface ResearchSource {
  uri: string;
  title: string;
  domain: string | null;
}

export interface ResearchEvidenceFact {
  fact_id: string;
  text: string;
}

export interface ResearchFinding {
  finding_id: string;
  side: "home" | "away" | "match";
  subject: string;
  status: string;
  claim: string;
  published_on: string;
  confirmed: boolean;
  conflict: string | null;
  sources: ResearchSource[];
}

export interface SelectionForecast {
  prediction: string;
  offered_odds: number | null;
  market: Market | null;
  period: MatchPeriod | null;
  line: number | null;
  score: [number, number] | null;
  probability: number | null;
  fair_odds: number | null;
  value_edge: number | null;
  value_verdict: "good" | "fair" | "poor" | null;
  verdict: "strong" | "likely" | "risky" | "unlikely" | "unavailable";
  confidence: "low" | "medium" | "high";
  explanation: string;
  evidence_ids: string[];
}

export interface ScorelineForecast {
  home_goals: number;
  away_goals: number;
  probability: number;
}

export interface MatchResearchReport {
  client_match_id: string;
  fixture_id: number | null;
  home_team: string;
  away_team: string;
  kickoff: string;
  baseline_expected_goals: ExpectedGoals;
  expected_goals: ExpectedGoals;
  first_half_expected_goals: ExpectedGoals | null;
  second_half_expected_goals: ExpectedGoals | null;
  confidence: "low" | "medium" | "high";
  analysis_summary: string;
  home_summary: string;
  away_summary: string;
  factors: ForecastFactor[];
  evidence_facts: ResearchEvidenceFact[];
  findings: ResearchFinding[];
  search_suggestions_html: string | null;
  selections: SelectionForecast[];
  joint_probability: number | null;
  joint_fair_odds: number | null;
  top_scorelines: ScorelineForecast[];
  model_version: string;
  calculated_at: string;
}

export type JobStatus = "queued" | "running" | "complete" | "failed";

export interface ResearchJob {
  job_id: string;
  client_match_id: string;
  home_team: string;
  away_team: string;
  kickoff: string | null;
  status: JobStatus;
  stage: string;
  progress: number;
  message: string;
  created_at: string;
  updated_at: string;
  expires_at: string;
  report: MatchResearchReport | null;
  error: string | null;
}

export interface OrchestratedSelection {
  prediction: string;
  offered_odds: number | null;
}

export interface OrchestratedMatch {
  client_match_id: string;
  home_team: string;
  away_team: string;
  kickoff: string | null;
  selections: OrchestratedSelection[];
}

export interface ResearchQuestionResult {
  status: "submitted" | "answered" | "needs_clarification";
  interpretation: string;
  clarification_questions: string[];
  matches: OrchestratedMatch[];
  jobs: ResearchJob[];
  answer: OpenResearchAnswer | null;
  prompt_version: string;
  model_version: string | null;
}

export interface OpenResearchAnswer {
  answer: string;
  sources: ResearchSource[];
  search_queries: string[];
  prompt_version: string;
  model_version: string | null;
}

export interface ResearchEvent {
  sequence: number;
  event_type: string;
  stage: string;
  progress: number;
  message: string;
  created_at: string;
}
