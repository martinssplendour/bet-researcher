"use client";

import {
  ChevronDown,
  Clock3,
  ExternalLink,
  RefreshCw,
  SearchCheck,
  ShieldCheck,
  Trash2,
  TriangleAlert,
} from "lucide-react";

import type { ResearchJob, SelectionForecast } from "@/lib/types";
import { ScorelineChart } from "@/components/scoreline-chart";

function selectionTone(verdict: SelectionForecast["verdict"]): string {
  if (verdict === "strong") return "verdict verdict--strong";
  if (verdict === "likely") return "verdict verdict--likely";
  if (verdict === "risky") return "verdict verdict--risky";
  if (verdict === "unavailable") return "verdict verdict--unavailable";
  return "verdict verdict--unlikely";
}

function verdictLabel(verdict: SelectionForecast["verdict"]): string {
  if (verdict === "unavailable") return "Not calculated";
  return verdict;
}

function percent(value: number): string {
  return `${Math.round(value * 100)}%`;
}

function priceSummary(selection: SelectionForecast): string {
  if (selection.probability === null || selection.fair_odds === null) return "";
  const parts = [`Fair odds ${selection.fair_odds.toFixed(2)}`];
  if (selection.offered_odds !== null) {
    parts.push(`Bookmaker ${selection.offered_odds.toFixed(2)}`);
  }
  if (selection.value_verdict !== null) {
    const value = {
      good: "Bookmaker price is favourable",
      fair: "Bookmaker price is close to fair",
      poor: "Bookmaker price is below fair",
    }[selection.value_verdict];
    parts.push(value);
  }
  return parts.join(" · ");
}

function factorImpact(effect: number): string {
  if (effect < 0.995) return "Lowers the forecast";
  if (effect > 1.005) return "Raises the forecast";
  return "No meaningful change";
}

interface ResearchReportProps {
  job: ResearchJob;
  onRemove: (jobId: string) => void;
  onRefresh: (job: ResearchJob) => void;
}

export function ResearchReport({ job, onRemove, onRefresh }: ResearchReportProps) {
  const report = job.report;

  if (!report) {
    return (
      <article className="report report--progress" aria-live="polite">
        <div className="report__topline">
          <div>
            <span className="eyebrow">{job.home_team} vs {job.away_team}</span>
            <h3>{job.status === "failed" ? "Research paused" : job.message}</h3>
          </div>
          <button
            type="button"
            className="icon-button"
            onClick={() => onRemove(job.job_id)}
            aria-label="Remove research"
          >
            <Trash2 aria-hidden="true" size={17} />
          </button>
        </div>
        {job.status === "failed" ? (
          <div className="inline-error">
            <TriangleAlert aria-hidden="true" size={18} />
            <span>{job.error ?? "Research could not be completed."}</span>
            <button type="button" onClick={() => onRefresh(job)}>
              Try again
            </button>
          </div>
        ) : (
          <>
            <div className="progress-track" aria-label={`${job.progress}% complete`}>
              <span style={{ width: `${job.progress}%` }} />
            </div>
            <div className="progress-meta">
              <span>{job.stage.replaceAll("_", " ")}</span>
              <strong>{job.progress}%</strong>
            </div>
          </>
        )}
      </article>
    );
  }

  const analysisSummary =
    report.analysis_summary.trim() ||
    [report.home_summary, report.away_summary].filter(Boolean).join(" ");
  const hasPredictions = report.selections.length > 0;

  return (
    <article className="report">
      <div className="report__topline">
        <div>
          <span className="eyebrow">
            {new Date(report.kickoff).toLocaleString("en-GB", {
              weekday: "short",
              day: "numeric",
              month: "short",
              hour: "2-digit",
              minute: "2-digit",
            })}
          </span>
          <h3>{report.home_team} <span>vs</span> {report.away_team}</h3>
        </div>
        <div className="report-actions">
          <button
            type="button"
            className="icon-button"
            onClick={() => onRefresh(job)}
            aria-label="Refresh this research"
          >
            <RefreshCw aria-hidden="true" size={17} />
          </button>
          <button
            type="button"
            className="icon-button icon-button--danger"
            onClick={() => onRemove(job.job_id)}
            aria-label="Remove this research"
          >
            <Trash2 aria-hidden="true" size={17} />
          </button>
        </div>
      </div>

      <div className="goal-forecast" aria-label="Expected goals forecast">
        <div>
          <span>{report.home_team}</span>
          <strong>{report.expected_goals.home.toFixed(2)}</strong>
          <small>before latest team news {report.baseline_expected_goals.home.toFixed(2)}</small>
        </div>
        <div className="goal-forecast__centre">
          <span>Expected goals</span>
          <i aria-hidden="true" />
        </div>
        <div className="goal-forecast__away">
          <span>{report.away_team}</span>
          <strong>{report.expected_goals.away.toFixed(2)}</strong>
          <small>before latest team news {report.baseline_expected_goals.away.toFixed(2)}</small>
        </div>
      </div>

      <div className={`report-grid${hasPredictions ? "" : " report-grid--scores-only"}`}>
        {hasPredictions ? (
          <section>
            <div className="section-heading">
              <h4>Prediction forecast</h4>
              <span className={`confidence confidence--${report.confidence}`}>
                <ShieldCheck aria-hidden="true" size={14} /> {report.confidence} confidence
              </span>
            </div>
            <div className="selection-results">
              {report.selections.map((selection, index) => (
                <div className="selection-result" key={`${selection.prediction}-${index}`}>
                  <div>
                    <strong>{selection.prediction}</strong>
                    <span>{selection.explanation}</span>
                    {priceSummary(selection) ? (
                      <small className="selection-result__prices">{priceSummary(selection)}</small>
                    ) : null}
                  </div>
                  <div className="selection-result__chance">
                    {selection.probability !== null ? (
                      <strong>{percent(selection.probability)}</strong>
                    ) : null}
                    <span className={selectionTone(selection.verdict)}>
                      {verdictLabel(selection.verdict)}
                    </span>
                    <small>{selection.confidence} confidence</small>
                  </div>
                </div>
              ))}
            </div>
          </section>
        ) : null}
        <section>
          <div className="section-heading">
            <h4>Most likely scores</h4>
            <span>Based on this forecast</span>
          </div>
          <ScorelineChart scorelines={report.top_scorelines} />
        </section>
      </div>

      <section className="analysis-summary" aria-labelledby={`summary-${job.job_id}`}>
        <span className="eyebrow">Analysis summary</span>
        <h4 id={`summary-${job.job_id}`}>Why this is the forecast</h4>
        <p>{analysisSummary}</p>
      </section>

      <details className="forecast-details">
        <summary>
          <span>
            <strong>How we reached this forecast</strong>
            <small>Form, absences, news and supporting numbers</small>
          </span>
          <ChevronDown aria-hidden="true" size={18} />
        </summary>
        <div className="forecast-details__content">
          <section className="forecast-explanation">
            <h4>Team-by-team reasoning</h4>
            <div className="team-explanations">
              <p><strong>{report.home_team}</strong>{" "}{report.home_summary}</p>
              <p><strong>{report.away_team}</strong>{" "}{report.away_summary}</p>
            </div>
            {report.first_half_expected_goals && report.second_half_expected_goals ? (
              <div className="period-forecast">
                <h4>When the goals are expected</h4>
                <p>
                  <strong>First half:</strong>{" "}
                  {report.home_team} {report.first_half_expected_goals.home.toFixed(2)}, {" "}
                  {report.away_team} {report.first_half_expected_goals.away.toFixed(2)} expected goals.
                </p>
                <p>
                  <strong>Second half:</strong>{" "}
                  {report.home_team} {report.second_half_expected_goals.home.toFixed(2)}, {" "}
                  {report.away_team} {report.second_half_expected_goals.away.toFixed(2)} expected goals.
                </p>
              </div>
            ) : null}
            {report.factors.length ? (
              <ul className="factor-list">
                {report.factors.map((factor) => (
                  <li key={`${factor.label}-${factor.reason}`}>
                    <span>{factor.side} · {factor.label}</span>
                    <div>
                      <p>{factor.reason}</p>
                      {factor.evidence_ids.length ? (
                        <div className="evidence-chips" aria-label="Evidence references">
                          {factor.evidence_ids.map((evidenceId) => (
                            <span key={evidenceId}>{evidenceId}</span>
                          ))}
                        </div>
                      ) : null}
                    </div>
                    <strong>{factorImpact(factor.effect)}</strong>
                  </li>
                ))}
              </ul>
            ) : null}
            {report.evidence_facts.length ? (
              <details className="model-facts">
                <summary>View {report.evidence_facts.length} supporting facts</summary>
                <dl>
                  {report.evidence_facts.map((fact) => (
                    <div key={fact.fact_id}>
                      <dt>{fact.fact_id}</dt>
                      <dd>{fact.text}</dd>
                    </div>
                  ))}
                </dl>
              </details>
            ) : null}
          </section>

          {report.findings.length || report.search_suggestions_html ? (
            <section className="research-evidence" aria-labelledby={`evidence-${job.job_id}`}>
              <div className="section-heading">
                <h4 id={`evidence-${job.job_id}`}>
                  <SearchCheck aria-hidden="true" size={15} /> Checked team news
                </h4>
                <span>{report.findings.length} checked {report.findings.length === 1 ? "update" : "updates"}</span>
              </div>
              {report.findings.length ? (
                <ul className="evidence-list">
                  {report.findings.map((finding, index) => (
                    <li id={`finding-${job.job_id}-${finding.finding_id}`} key={`${finding.finding_id}-${index}`}>
                      <div className="evidence-list__meta">
                        <strong><span className="finding-id">{finding.finding_id}</span>{finding.subject}</strong>
                        <span>{finding.side} · {finding.status.replaceAll("_", " ")} · {finding.confirmed ? "confirmed" : "rumour"} · {finding.published_on}</span>
                      </div>
                      <p>{finding.claim}</p>
                      <div className="evidence-links">
                        {finding.sources.map((source) => (
                          <a
                            href={source.uri}
                            key={source.uri}
                            target="_blank"
                            rel="noopener noreferrer"
                          >
                            {source.domain ?? source.title}
                            <ExternalLink aria-hidden="true" size={11} />
                          </a>
                        ))}
                        {finding.conflict ? (
                          <span className="evidence-conflict">Check official list</span>
                        ) : null}
                      </div>
                    </li>
                  ))}
                </ul>
              ) : null}
              {report.search_suggestions_html ? (
                <div className="search-suggestions">
                  <span>Related searches</span>
                  <iframe
                    title="Related Google searches"
                    srcDoc={report.search_suggestions_html}
                    sandbox="allow-popups allow-popups-to-escape-sandbox"
                    referrerPolicy="no-referrer"
                    loading="lazy"
                  />
                </div>
              ) : null}
            </section>
          ) : null}
        </div>
      </details>

      <footer className="report__footer">
        <span><Clock3 aria-hidden="true" size={14} /> Deletes after the match</span>
      </footer>
    </article>
  );
}
