import type { ResearchJob, SelectionForecast } from "@/lib/types";

const SESSION_ID_KEY = "goalframe:session-id";
const JOBS_KEY = "goalframe:research-jobs";
type LegacyReport = NonNullable<ResearchJob["report"]> & {
  evidence_facts?: NonNullable<ResearchJob["report"]>["evidence_facts"];
  analysis_summary?: string;
};

function isCurrentSelection(value: unknown): value is SelectionForecast {
  if (!value || typeof value !== "object") return false;
  const selection = value as Partial<SelectionForecast>;
  return (
    typeof selection.prediction === "string" &&
    typeof selection.explanation === "string" &&
    typeof selection.verdict === "string" &&
    "probability" in selection &&
    "fair_odds" in selection
  );
}

export function getResearchSessionId(): string {
  const current = window.sessionStorage.getItem(SESSION_ID_KEY);
  if (current) return current;
  const created = window.crypto.randomUUID();
  window.sessionStorage.setItem(SESSION_ID_KEY, created);
  return created;
}

export function readSessionJobs(): ResearchJob[] {
  try {
    const raw = window.sessionStorage.getItem(JOBS_KEY);
    if (!raw) return [];
    const now = Date.now();
    const jobs = JSON.parse(raw) as ResearchJob[];
    const active = jobs
      .filter((job) => Date.parse(job.expires_at) > now)
      .map((job) => {
        if (!job.report) return job;
        const legacy = job.report as LegacyReport;
        return {
          ...job,
          report: {
            ...job.report,
            analysis_summary:
              legacy.analysis_summary ??
              [job.report.home_summary, job.report.away_summary].filter(Boolean).join(" "),
            evidence_facts: legacy.evidence_facts ?? [],
            // Old fixed-market reports can still exist in sessionStorage after an upgrade. Keep
            // their match research, but do not render obsolete probability-based pick results.
            selections: job.report.selections.filter(isCurrentSelection),
            factors: job.report.factors.map((factor) => ({
              ...factor,
              side: factor.side ?? "match",
              evidence_ids: factor.evidence_ids ?? [],
            })),
            findings: job.report.findings.map((finding, index) => ({
              ...finding,
              finding_id: finding.finding_id ?? `N${index + 1}`,
            })),
          },
        };
      });
    if (active.length !== jobs.length) writeSessionJobs(active);
    return active;
  } catch {
    window.sessionStorage.removeItem(JOBS_KEY);
    return [];
  }
}

export function writeSessionJobs(jobs: ResearchJob[]): void {
  window.sessionStorage.setItem(JOBS_KEY, JSON.stringify(jobs));
}
