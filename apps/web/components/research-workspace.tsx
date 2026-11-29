"use client";

import {
  Activity,
  BarChart3,
  CircleCheck,
  FileImage,
  LoaderCircle,
  MessageSquareText,
  Pencil,
  Plus,
  RefreshCw,
  ScanLine,
  Shield,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { MatchEditor } from "@/components/match-editor";
import { ResearchReport } from "@/components/research-report";
import { marketLabel } from "@/lib/market-labels";
import {
  createResearchJobs,
  createResearchFromQuestion,
  deleteResearchJob,
  getResearchJob,
  readTicket,
  watchResearchJob,
} from "@/lib/api";
import { getResearchSessionId, readSessionJobs, writeSessionJobs } from "@/lib/session-store";
import type {
  MatchDraft,
  OpenResearchAnswer,
  ResearchEvent,
  ResearchJob,
  SelectionDraft,
  TicketReading,
} from "@/lib/types";

const MAX_MATCHES = 12;
const MAX_SELECTIONS_PER_MATCH = 6;
const MAX_SLIP_BYTES = 10 * 1024 * 1024;
type ImportMode = "text" | "image";
type WorkspaceMode = "games" | "question";

function newMatch(): MatchDraft {
  return {
    client_match_id: crypto.randomUUID(),
    home_team: "",
    away_team: "",
    kickoff: "",
    selections: [],
  };
}

function importedKickoff(kickoffDate: string | null): string {
  return kickoffDate ?? "";
}

function cloneMatches(matches: MatchDraft[]): MatchDraft[] {
  return matches.map((match) => ({
    ...match,
    selections: match.selections.map((selection) => ({
      ...selection,
      score: selection.score ? [...selection.score] as [number, number] : undefined,
    })),
  }));
}

function selectionLabel(selection: SelectionDraft): string {
  if (selection.prediction?.trim()) return selection.prediction.trim();
  if (!selection.market) return "Selection";
  return marketLabel(
    selection.market,
    selection.line ?? null,
    selection.score ?? null,
    selection.period,
  );
}
function draftsFromTicket(reading: TicketReading): MatchDraft[] {
  const grouped = new Map<string, MatchDraft>();
  for (const pick of reading.picks) {
    const key = [
      pick.home_team.trim().toLocaleLowerCase(),
      pick.away_team.trim().toLocaleLowerCase(),
      pick.kickoff_date ?? "unknown-date",
    ].join("|");
    const selection: SelectionDraft = {
      id: crypto.randomUUID(),
      entry_mode: pick.market && pick.period ? "market" : "natural",
      prediction: pick.prediction || pick.as_written,
      market: pick.market ?? undefined,
      period: pick.period ?? "full_time",
      line: pick.line ?? undefined,
      score: pick.score ?? undefined,
      offered_odds: pick.odds ?? undefined,
    };
    const existing = grouped.get(key);
    if (existing) {
      if (existing.selections.length >= MAX_SELECTIONS_PER_MATCH) {
        throw new Error(
          `${pick.home_team} v ${pick.away_team} has more than ${MAX_SELECTIONS_PER_MATCH} picks. Remove a few before importing.`,
        );
      }
      existing.selections.push(selection);
      continue;
    }
    grouped.set(key, {
      client_match_id: crypto.randomUUID(),
      home_team: pick.home_team,
      away_team: pick.away_team,
      kickoff: importedKickoff(pick.kickoff_date),
      selections: [selection],
    });
  }
  for (const unresolved of reading.unclear) {
    const homeTeam = unresolved.home_team.trim();
    const awayTeam = unresolved.away_team.trim();
    if (!homeTeam || !awayTeam) continue;
    const alreadyLoaded = [...grouped.values()].some(
      (match) =>
        match.home_team.trim().toLocaleLowerCase() === homeTeam.toLocaleLowerCase() &&
        match.away_team.trim().toLocaleLowerCase() === awayTeam.toLocaleLowerCase(),
    );
    if (alreadyLoaded) continue;
    grouped.set(`${homeTeam.toLocaleLowerCase()}|${awayTeam.toLocaleLowerCase()}|unknown-date`, {
      client_match_id: crypto.randomUUID(),
      home_team: homeTeam,
      away_team: awayTeam,
      kickoff: "",
      selections: [],
    });
  }
  const drafts = [...grouped.values()];
  if (drafts.length > MAX_MATCHES) {
    throw new Error(`A research ticket can contain at most ${MAX_MATCHES} matches.`);
  }
  return drafts;
}

function fileAsBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("The screenshot could not be read."));
    reader.onload = () => {
      const dataUrl = typeof reader.result === "string" ? reader.result : "";
      const encoded = dataUrl.split(",", 2)[1];
      if (!encoded) reject(new Error("The screenshot could not be read."));
      else resolve(encoded);
    };
    reader.readAsDataURL(file);
  });
}

function draftFromJob(job: ResearchJob): MatchDraft | null {
  if (!job.report) return null;
  return {
    client_match_id: job.client_match_id,
    fixture_id: job.report.fixture_id ?? undefined,
    home_team: job.home_team,
    away_team: job.away_team,
    kickoff: job.report.kickoff.slice(0, 10),
    selections: job.report.selections.map(
      (selection): SelectionDraft => ({
        id: crypto.randomUUID(),
        entry_mode: selection.market && selection.period ? "market" : "natural",
        prediction: selection.prediction,
        market: selection.market ?? undefined,
        period: selection.period ?? "full_time",
        line: selection.line ?? undefined,
        score: selection.score ?? undefined,
        offered_odds: selection.offered_odds ?? undefined,
      }),
    ),
  };
}

export function ResearchWorkspace() {
  const [matches, setMatches] = useState<MatchDraft[]>([]);
  const [jobs, setJobs] = useState<ResearchJob[]>([]);
  const [ready, setReady] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [researchQuestion, setResearchQuestion] = useState("");
  const [orchestrating, setOrchestrating] = useState(false);
  const [orchestratorError, setOrchestratorError] = useState<string | null>(null);
  const [clarificationQuestions, setClarificationQuestions] = useState<string[]>([]);
  const [queryInterpretation, setQueryInterpretation] = useState<string | null>(null);
  const [queryAnswer, setQueryAnswer] = useState<OpenResearchAnswer | null>(null);
  const [workspaceMode, setWorkspaceMode] = useState<WorkspaceMode>("games");
  const [editingGames, setEditingGames] = useState(false);
  const [importMode, setImportMode] = useState<ImportMode>("text");
  const [ticketText, setTicketText] = useState("");
  const [ticketImage, setTicketImage] = useState<File | null>(null);
  const [readingTicket, setReadingTicket] = useState(false);
  const [importNotice, setImportNotice] = useState<string | null>(null);
  const [importWarnings, setImportWarnings] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [revealResultsRequest, setRevealResultsRequest] = useState(0);
  const sessionId = useRef("");
  const watchers = useRef(new Map<string, AbortController>());
  const editSnapshot = useRef<MatchDraft[] | null>(null);
  const resultsPanelRef = useRef<HTMLElement>(null);

  const updateJob = useCallback((jobId: string, update: Partial<ResearchJob>) => {
    setJobs((current) =>
      current.map((job) => (job.job_id === jobId ? { ...job, ...update } : job)),
    );
  }, []);

  const startWatching = useCallback(
    (job: ResearchJob) => {
      if (
        watchers.current.has(job.job_id) ||
        job.status === "complete" ||
        job.status === "failed"
      ) return;
      const controller = new AbortController();
      watchers.current.set(job.job_id, controller);
      const onEvent = (event: ResearchEvent) => {
        updateJob(job.job_id, {
          stage: event.stage,
          progress: event.progress,
          message: event.message,
          status:
            event.event_type === "failed"
              ? "failed"
              : event.event_type === "complete"
                ? "complete"
                : "running",
        });
      };
      void watchResearchJob(
        sessionId.current,
        job.job_id,
        onEvent,
        controller.signal,
      )
        .then(() => getResearchJob(sessionId.current, job.job_id))
        .then((fresh) => updateJob(job.job_id, fresh))
        .catch((reason: unknown) => {
          if (controller.signal.aborted) return;
          setError(reason instanceof Error ? reason.message : "Progress connection was lost.");
        })
        .finally(() => watchers.current.delete(job.job_id));
    },
    [updateJob],
  );

  useEffect(() => {
    sessionId.current = getResearchSessionId();
    const restored = readSessionJobs();
    let cancelled = false;
    window.queueMicrotask(() => {
      if (cancelled) return;
      setJobs(restored);
      setMatches([]);
      setReady(true);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!ready) return;
    writeSessionJobs(jobs);
    jobs.forEach(startWatching);
  }, [jobs, ready, startWatching]);

  useEffect(() => {
    if (!ready) return;
    const interval = window.setInterval(() => {
      const now = Date.now();
      setJobs((current) =>
        current.filter((job) => {
          const active = Date.parse(job.expires_at) > now;
          if (!active) watchers.current.get(job.job_id)?.abort();
          return active;
        }),
      );
    }, 30_000);
    return () => window.clearInterval(interval);
  }, [ready]);

  useEffect(
    () => () => {
      watchers.current.forEach((controller) => controller.abort());
      watchers.current.clear();
    },
    [],
  );

  useEffect(() => {
    if (!revealResultsRequest || (!jobs.length && !queryAnswer)) return;
    const frame = window.requestAnimationFrame(() => {
      const panel = resultsPanelRef.current;
      if (!panel) return;
      const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      panel.scrollIntoView({ behavior: reducedMotion ? "auto" : "smooth", block: "start" });
      panel.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [jobs.length, queryAnswer, revealResultsRequest]);

  const completeReports = useMemo(
    () => jobs.flatMap((job) => (job.report ? [job.report] : [])),
    [jobs],
  );
  const activeJobs = useMemo(
    () => jobs.filter((job) => job.status === "queued" || job.status === "running"),
    [jobs],
  );
  const pricedReports = useMemo(
    () => completeReports.filter((report) => report.joint_probability !== null),
    [completeReports],
  );
  const ticketChance = useMemo(
    () => pricedReports.reduce((chance, report) => chance * (report.joint_probability ?? 1), 1),
    [pricedReports],
  );
  const weakest = useMemo(
    () =>
      pricedReports.length
        ? pricedReports.reduce((current, report) =>
            (report.joint_probability ?? 1) < (current.joint_probability ?? 1) ? report : current,
          )
        : null,
    [pricedReports],
  );

  function validateMatches(): string | null {
    for (const match of matches) {
      if (!match.home_team.trim() || !match.away_team.trim()) return "Add both teams for every match.";
      if (match.home_team.trim().toLowerCase() === match.away_team.trim().toLowerCase()) {
        return "A team cannot play itself.";
      }
      if (match.kickoff && Number.isNaN(new Date(`${match.kickoff}T12:00:00`).getTime())) {
        return "Use a valid optional match date or leave it blank.";
      }
      if (
        match.selections.some(
          (selection) =>
            selection.entry_mode === "natural" && !selection.prediction?.trim(),
        )
      ) {
        return "Write each natural-language prediction or remove the empty one.";
      }
      if (
        match.selections.some(
          (selection) => selection.entry_mode === "market" && !selection.market,
        )
      ) {
        return "Choose a market for every structured prediction.";
      }
    }
    return null;
  }

  async function importTicket() {
    setReadingTicket(true);
    setError(null);
    setImportNotice(null);
    setImportWarnings([]);
    try {
      let reading: TicketReading;
      if (importMode === "text") {
        if (!ticketText.trim()) throw new Error("Paste at least one game or pick first.");
        reading = await readTicket({ text: ticketText.trim() });
      } else {
        if (!ticketImage) throw new Error("Choose a PNG, JPEG or WebP screenshot first.");
        if (ticketImage.size > MAX_SLIP_BYTES) throw new Error("Keep the screenshot under 10 MB.");
        if (!["image/png", "image/jpeg", "image/webp"].includes(ticketImage.type)) {
          throw new Error("Choose a PNG, JPEG or WebP screenshot.");
        }
        reading = await readTicket({
          image_base64: await fileAsBase64(ticketImage),
          mime_type: ticketImage.type as "image/png" | "image/jpeg" | "image/webp",
        });
      }
      const imported = draftsFromTicket(reading);
      if (!imported.length) throw new Error("No researchable games were found on this ticket.");
      setMatches(imported);
      setEditingGames(false);
      editSnapshot.current = null;
      setImportWarnings(
        reading.unclear
          // A plain team pairing is already a complete, researchable request.
          // It does not need a bet selection because match research is facts-first.
          .filter((pick) => !pick.home_team.trim() || !pick.away_team.trim())
          .map((pick) => `${pick.as_written}: ${pick.problem}`),
      );
      setImportNotice(
        `${imported.length} ${imported.length === 1 ? "game" : "games"} loaded. We’ll find each next available fixture automatically.`,
      );
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The ticket could not be read.");
    } finally {
      setReadingTicket(false);
    }
  }

  async function askResearcher() {
    if (!researchQuestion.trim()) {
      setOrchestratorError("Write a question with both teams, or ask for general match research.");
      return;
    }
    setOrchestrating(true);
    setOrchestratorError(null);
    setClarificationQuestions([]);
    setQueryInterpretation(null);
    setQueryAnswer(null);
    try {
      const result = await createResearchFromQuestion(
        sessionId.current,
        researchQuestion,
        jobs.map((job) => job.job_id),
      );
      setQueryInterpretation(result.interpretation);
      if (result.status === "needs_clarification") {
        setClarificationQuestions(result.clarification_questions);
        return;
      }
      if (result.status === "answered" && result.answer) {
        setQueryAnswer(result.answer);
        setRevealResultsRequest((request) => request + 1);
        return;
      }
      const plannedMatches: MatchDraft[] = result.matches.map((match) => ({
        client_match_id: match.client_match_id,
        home_team: match.home_team,
        away_team: match.away_team,
        kickoff: match.kickoff?.slice(0, 10) ?? "",
        selections: match.selections.map((selection) => ({
          id: crypto.randomUUID(),
          entry_mode: "natural",
          prediction: selection.prediction,
          period: "full_time",
          offered_odds: selection.offered_odds ?? undefined,
        })),
      }));
      watchers.current.forEach((controller) => controller.abort());
      watchers.current.clear();
      setMatches(plannedMatches);
      setJobs(result.jobs);
      setRevealResultsRequest((request) => request + 1);
    } catch (reason) {
      setOrchestratorError(
        reason instanceof Error ? reason.message : "The question could not be planned.",
      );
    } finally {
      setOrchestrating(false);
    }
  }

  function startManualEntry() {
    editSnapshot.current = [];
    setMatches([newMatch()]);
    setEditingGames(true);
    setError(null);
    setImportNotice(null);
  }

  function beginEditingGames() {
    editSnapshot.current = cloneMatches(matches);
    setEditingGames(true);
    setError(null);
  }

  function cancelEditingGames() {
    setMatches(editSnapshot.current ?? []);
    editSnapshot.current = null;
    setEditingGames(false);
    setError(null);
  }

  function saveEditedGames() {
    const validation = validateMatches();
    if (validation) {
      setError(validation);
      return;
    }
    editSnapshot.current = null;
    setEditingGames(false);
    setError(null);
    setImportNotice(
      `${matches.length} ${matches.length === 1 ? "game" : "games"} ready for research.`,
    );
  }

  function replaceLoadedGames() {
    setMatches([]);
    setEditingGames(false);
    editSnapshot.current = null;
    setImportNotice(null);
    setImportWarnings([]);
    setError(null);
  }

  async function submitResearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const validation = validateMatches();
    if (validation) {
      setError(validation);
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const created = await createResearchJobs(
        sessionId.current,
        matches,
        jobs.map((job) => job.job_id),
      );
      watchers.current.forEach((controller) => controller.abort());
      watchers.current.clear();
      setJobs(created);
      setRevealResultsRequest((request) => request + 1);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Research could not be started.");
    } finally {
      setSubmitting(false);
    }
  }

  async function removeJob(jobId: string) {
    watchers.current.get(jobId)?.abort();
    watchers.current.delete(jobId);
    setJobs((current) => current.filter((job) => job.job_id !== jobId));
    try {
      await deleteResearchJob(sessionId.current, jobId);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Research could not be removed.");
    }
  }

  async function refreshJob(job: ResearchJob) {
    const draft = matches.find((match) => match.client_match_id === job.client_match_id) ?? draftFromJob(job);
    if (!draft) {
      setError("The original picks are no longer available. Add the match again to refresh it.");
      return;
    }
    setError(null);
    try {
      const [replacement] = await createResearchJobs(sessionId.current, [draft], [job.job_id]);
      watchers.current.get(job.job_id)?.abort();
      watchers.current.delete(job.job_id);
      setJobs((current) => current.map((item) => (item.job_id === job.job_id ? replacement : item)));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Research could not be refreshed.");
    }
  }

  async function clearReports() {
    const existing = [...jobs];
    watchers.current.forEach((controller) => controller.abort());
    watchers.current.clear();
    setJobs([]);
    setQueryAnswer(null);
    setQueryInterpretation(null);
    await Promise.all(existing.map((job) => deleteResearchJob(sessionId.current, job.job_id)));
  }

  if (!ready) return <main className="app-loading" aria-label="Loading workspace" />;

  return (
    <div className="app-shell">
      <header className="app-header">
        <div className="brand">
          <span className="brand__mark"><Activity aria-hidden="true" size={21} /></span>
          <div><strong>Odds Foresight</strong><span>Football Goal Research</span></div>
        </div>
        <nav aria-label="Primary navigation">
          <a className="is-active" href="#workspace">Workspace</a>
          <a href="#method">Method</a>
        </nav>
        <div className="research-badge"><Shield aria-hidden="true" size={15} /> Research only</div>
      </header>

      <main id="workspace" className="workspace">
        <aside className="input-panel">
          <div className="panel-intro">
            <span className="eyebrow">New research</span>
            <h1>What do you want to research?</h1>
            <p>Load matches for a goals forecast, or ask a football question in your own words.</p>
          </div>

          <div className="workspace-mode-switch" role="group" aria-label="Research type">
            <button type="button" aria-pressed={workspaceMode === "games"} aria-controls="games-workflow" className={workspaceMode === "games" ? "is-active" : ""} onClick={() => setWorkspaceMode("games")}>
              <ScanLine aria-hidden="true" size={17} /> Research games
            </button>
            <button type="button" aria-pressed={workspaceMode === "question"} aria-controls="question-workflow" className={workspaceMode === "question" ? "is-active" : ""} onClick={() => setWorkspaceMode("question")}>
              <MessageSquareText aria-hidden="true" size={17} /> Ask a question
            </button>
          </div>

          {workspaceMode === "question" ? (
            <section id="question-workflow" className="question-workflow" aria-labelledby="question-title">
              <div className="workflow-heading">
                <span className="eyebrow">Open football research</span>
                <h2 id="question-title">Ask in your own words</h2>
                <p>Ask about a team, match, result or trend. The grounded answer will appear in the Research Desk.</p>
              </div>
              <label className="question-composer">
                <span className="sr-only">Football research question</span>
                <textarea
                  value={researchQuestion}
                  onChange={(event) => setResearchQuestion(event.target.value)}
                  onKeyDown={(event) => {
                    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") void askResearcher();
                  }}
                  maxLength={2000}
                  rows={6}
                  placeholder="For example: How did Paderborn score eight goals?"
                />
              </label>
              <button type="button" className="workflow-primary-button" disabled={orchestrating || activeJobs.length > 0} onClick={() => void askResearcher()}>
                {orchestrating ? <LoaderCircle className="button-spinner" aria-hidden="true" size={17} /> : <Sparkles aria-hidden="true" size={17} />}
                {orchestrating ? "Researching question…" : activeJobs.length ? "Research in progress" : "Ask researcher"}
              </button>
              <p className="keyboard-hint">Press Ctrl + Enter to submit</p>
              {orchestratorError ? <div className="form-error" role="alert">{orchestratorError}</div> : null}
              {clarificationQuestions.length ? (
                <div className="orchestrator-clarification" role="status">
                  <strong>One detail is needed</strong>
                  {clarificationQuestions.map((question) => <p key={question}>{question}</p>)}
                  <small>Add the answer to your question above, then try again.</small>
                </div>
              ) : null}
              {queryInterpretation && !clarificationQuestions.length ? <p className="orchestrator-interpretation" role="status">{queryInterpretation}</p> : null}
            </section>
          ) : (
            <section id="games-workflow" className="games-workflow" aria-labelledby="games-title">
              {editingGames ? (
                <form className="game-editing-view" onSubmit={(event) => { event.preventDefault(); saveEditedGames(); }} noValidate>
                  <div className="workflow-heading workflow-heading--action">
                    <div><span className="eyebrow">Edit mode</span><h2 id="games-title">Edit loaded games</h2></div>
                    <button type="button" className="quiet-button" onClick={cancelEditingGames}><X aria-hidden="true" size={15} /> Cancel</button>
                  </div>
                  <div className="match-list">
                    {matches.map((match, index) => (
                      <MatchEditor
                        key={match.client_match_id}
                        match={match}
                        index={index}
                        canRemove={matches.length > 1}
                        onChange={(next) => setMatches((current) => current.map((item) => item.client_match_id === match.client_match_id ? next : item))}
                        onRemove={() => setMatches((current) => current.filter((item) => item.client_match_id !== match.client_match_id))}
                      />
                    ))}
                  </div>
                  {matches.length < MAX_MATCHES ? (
                    <button type="button" className="add-match" onClick={() => setMatches((current) => [...current, newMatch()])}><Plus aria-hidden="true" size={17} /> Add another match</button>
                  ) : null}
                  {error ? <div className="form-error" role="alert">{error}</div> : null}
                  <div className="edit-actions">
                    <button type="button" className="secondary-button" onClick={cancelEditingGames}>Cancel</button>
                    <button type="submit" className="workflow-primary-button"><CircleCheck aria-hidden="true" size={17} /> Save games</button>
                  </div>
                </form>
              ) : matches.length ? (
                <form className="loaded-games" onSubmit={submitResearch} noValidate>
                  <div className="loaded-games__heading">
                    <div><span className="eyebrow">Ready to research</span><h2 id="games-title">{matches.length} {matches.length === 1 ? "game" : "games"} loaded</h2></div>
                    <button type="button" className="quiet-button" disabled={activeJobs.length > 0} onClick={replaceLoadedGames}><RefreshCw aria-hidden="true" size={15} /> Replace</button>
                  </div>
                  <div className="loaded-game-list">
                    {matches.map((match) => (
                      <article className="loaded-game" key={match.client_match_id}>
                        <div className="loaded-game__topline">
                          <div className="loaded-game__fixture"><strong>{match.home_team}</strong><span>v</span><strong>{match.away_team}</strong></div>
                          {match.kickoff ? <time dateTime={match.kickoff}>{match.kickoff}</time> : null}
                        </div>
                        <div className="loaded-game__selections">
                          {match.selections.length ? match.selections.map((selection) => (
                            <div className="loaded-selection" key={selection.id}>
                              <span>{selectionLabel(selection)}</span>
                              {selection.offered_odds ? <strong aria-label={`Odds ${selection.offered_odds}`}>{selection.offered_odds.toFixed(2)}</strong> : null}
                            </div>
                          )) : <span className="match-only-label">Match only</span>}
                        </div>
                      </article>
                    ))}
                  </div>
                  {importNotice ? <p className="import-notice" role="status">{importNotice}</p> : null}
                  {importWarnings.length ? <div className="import-warnings" role="status"><strong>Needs your review</strong><ul>{importWarnings.map((warning) => <li key={warning}>{warning}</li>)}</ul></div> : null}
                  {error ? <div className="form-error" role="alert">{error}</div> : null}
                  <div className="loaded-games__actions">
                    <button type="button" className="secondary-button" disabled={activeJobs.length > 0} onClick={beginEditingGames}><Pencil aria-hidden="true" size={16} /> Edit games</button>
                    <button type="submit" className="workflow-primary-button" disabled={submitting || activeJobs.length > 0}>
                      {submitting || activeJobs.length ? <LoaderCircle className="button-spinner" aria-hidden="true" size={18} /> : <Sparkles aria-hidden="true" size={18} />}
                      {submitting ? "Starting research…" : activeJobs.length ? "Research in progress" : `Research ${matches.length} ${matches.length === 1 ? "game" : "games"}`}
                    </button>
                  </div>
                  <p className="retention-note"><CircleCheck aria-hidden="true" size={14} /> Reports stay in this browser session and delete after each match.</p>
                </form>
              ) : (
                <div className="game-loader">
                  <div className="workflow-heading">
                    <span className="eyebrow">Goals model</span>
                    <h2 id="games-title">Add your games</h2>
                    <p>Paste fixtures or upload a screenshot. Selections and odds are optional.</p>
                  </div>
                  <div className="segmented-control" role="group" aria-label="Game input type">
                    <button type="button" className={importMode === "text" ? "is-active" : ""} aria-pressed={importMode === "text"} onClick={() => setImportMode("text")}>Paste text</button>
                    <button type="button" className={importMode === "image" ? "is-active" : ""} aria-pressed={importMode === "image"} onClick={() => setImportMode("image")}>Upload screenshot</button>
                  </div>
                  {importMode === "text" ? (
                    <label className="ticket-text-field">
                      <span className="sr-only">Paste games, selections and odds</span>
                      <textarea value={ticketText} onChange={(event) => setTicketText(event.target.value)} maxLength={5000} rows={6} placeholder={"Arsenal v Chelsea — Over 2.5 @ 1.90\nLiverpool v Everton\nLeeds v Burnley — BTTS"} />
                    </label>
                  ) : (
                    <label className="ticket-file-field">
                      <FileImage aria-hidden="true" size={22} />
                      <span><strong>{ticketImage?.name ?? "Choose a slip screenshot"}</strong><small>PNG, JPEG or WebP · maximum 10 MB</small></span>
                      <input type="file" accept="image/png,image/jpeg,image/webp" onChange={(event) => setTicketImage(event.target.files?.[0] ?? null)} />
                    </label>
                  )}
                  <button type="button" className="workflow-primary-button" disabled={readingTicket} onClick={() => void importTicket()}>
                    {readingTicket ? <LoaderCircle className="button-spinner" aria-hidden="true" size={17} /> : <ScanLine aria-hidden="true" size={17} />}
                    {readingTicket ? "Loading games…" : "Load games"}
                  </button>
                  {error ? <div className="form-error" role="alert">{error}</div> : null}
                  <button type="button" className="manual-entry-button" onClick={startManualEntry}><Plus aria-hidden="true" size={16} /> Add games manually</button>
                </div>
              )}
            </section>
          )}
        </aside>

        <section
          ref={resultsPanelRef}
          className="results-panel"
          aria-label="Research results"
          tabIndex={-1}
        >
          <div className="results-header">
            <div><span className="eyebrow">{queryAnswer ? "Grounded answer" : "Goals model"}</span><h2>Research desk</h2></div>
            {jobs.length || queryAnswer ? <button type="button" className="quiet-button" onClick={() => void clearReports()}><Trash2 aria-hidden="true" size={15} /> Clear research</button> : null}
          </div>

          {pricedReports.length ? (
            <div className="ticket-strip">
              <div><span>Ticket chance</span><strong>{Math.round(ticketChance * 100)}%</strong></div>
              <div><span>Fair odds</span><strong>{(1 / ticketChance).toFixed(2)}</strong></div>
              <div><span>Weakest match</span><strong>{weakest?.home_team} v {weakest?.away_team}</strong></div>
              <div><span>Completed</span><strong>{completeReports.length}/{jobs.length}</strong></div>
            </div>
          ) : null}

          <div className="report-list">
            {queryAnswer ? (
              <article className="open-research-answer" aria-live="polite">
                <header>
                  <span className="eyebrow">Open football research</span>
                  <h3>{queryInterpretation ?? "Research answer"}</h3>
                </header>
                <div className="open-research-answer__body">
                  {queryAnswer.answer
                    .split(/\n+/)
                    .filter(Boolean)
                    .map((paragraph) => <p key={paragraph}>{paragraph}</p>)}
                </div>
                {queryAnswer.sources.length ? (
                  <footer className="open-research-answer__sources">
                    <strong>Grounded sources</strong>
                    <div>
                      {queryAnswer.sources.map((source) => (
                        <a
                          key={source.uri}
                          href={source.uri}
                          target="_blank"
                          rel="noreferrer"
                        >
                          {source.title}
                        </a>
                      ))}
                    </div>
                  </footer>
                ) : null}
              </article>
            ) : null}
            {jobs.length ? jobs.map((job) => <ResearchReport key={job.job_id} job={job} onRemove={(jobId) => void removeJob(jobId)} onRefresh={(item) => void refreshJob(item)} />) : !queryAnswer ? (
              <div className="empty-state">
                <div className="empty-state__visual" aria-hidden="true"><BarChart3 size={42} /><span /><span /><span /></div>
                <h2>Your goal forecasts will appear here</h2>
                <p>Each report leads with expected goals, likely scores and the evidence behind the forecast. Add a prediction only if you want it checked.</p>
                <ol><li><span>1</span>Add a fixture</li><li><span>2</span>Optionally add a prediction</li><li><span>3</span>Run the research</li></ol>
              </div>
            ) : null}
          </div>

          <section id="method" className="method-note">
            <strong>Built for disciplined research</strong>
            <p>Probabilities are estimates, not promises. Odds Foresight does not place bets and does not store your research history.</p>
          </section>
        </section>
      </main>
    </div>
  );
}
