import type {
  MatchDraft,
  ResearchQuestionResult,
  ResearchEvent,
  ResearchJob,
  SelectionDraft,
  TicketReading,
} from "@/lib/types";

const ENGINE_URL = process.env.NEXT_PUBLIC_ENGINE_URL ?? "http://localhost:8000";

function sessionHeaders(sessionId: string): HeadersInit {
  return {
    "Content-Type": "application/json",
    "X-Research-Session": sessionId,
  };
}

async function parseError(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as {
      detail?: unknown;
      error?: unknown;
      message?: unknown;
    };
    return (
      readableError(body.detail) ??
      readableError(body.error) ??
      readableError(body.message) ??
      `Request failed (${response.status}).`
    );
  } catch {
    return `Request failed (${response.status}).`;
  }
}

function readableError(value: unknown): string | null {
  if (typeof value === "string" && value.trim()) return value.trim();
  if (Array.isArray(value)) {
    const rejectedFields = value
      .filter((issue): issue is Record<string, unknown> => Boolean(issue && typeof issue === "object"))
      .filter((issue) => /extra inputs are not permitted/i.test(String(issue.msg ?? "")))
      .map((issue) => (Array.isArray(issue.loc) ? issue.loc.at(-1) : null));
    if (rejectedFields.some((field) => field === "prediction" || field === "period")) {
      return "The research backend is out of date. Restart it from apps/engine, then try again.";
    }
    const messages = value
      .map((issue) => readableValidationIssue(issue))
      .filter((message): message is string => Boolean(message));
    return messages.length ? messages.join(" ") : null;
  }
  if (value && typeof value === "object") {
    const record = value as Record<string, unknown>;
    return readableError(record.message) ?? readableError(record.error) ?? null;
  }
  return null;
}

function readableValidationIssue(issue: unknown): string | null {
  if (typeof issue === "string") return issue;
  if (!issue || typeof issue !== "object") return null;
  const record = issue as Record<string, unknown>;
  const message = typeof record.msg === "string" ? record.msg.trim() : "";
  const location = Array.isArray(record.loc) ? record.loc : [];
  const field = validationField(location);
  if (field === "predictions" && /at least 1 item/i.test(message)) {
    return "Predictions are optional, but the running backend is out of date. Restart the backend and try again.";
  }
  if (!message) return null;
  return field ? `${field}: ${message}` : message;
}

function validationField(location: unknown[]): string {
  const parts = location.filter((part) => part !== "body");
  let prefix = "";
  if (parts[0] === "matches" && typeof parts[1] === "number") {
    prefix = `Game ${parts[1] + 1} `;
    parts.splice(0, 2);
  }
  const labels: Record<string, string> = {
    home_team: "home team",
    away_team: "away team",
    kickoff: "match date",
    fixture_id: "fixture ID",
    selections: "predictions",
    replace_job_ids: "previous research",
  };
  const last = parts.at(-1);
  const label = typeof last === "string" ? (labels[last] ?? last.replaceAll("_", " ")) : "";
  return `${prefix}${label}`.trim();
}

export type TicketReadSource =
  | { text: string }
  | { image_base64: string; mime_type: "image/png" | "image/jpeg" | "image/webp" };

function selectionPayload(selection: SelectionDraft): Record<string, unknown> {
  if (selection.entry_mode === "natural") {
    return {
      prediction: selection.prediction?.trim(),
      ...(selection.offered_odds == null ? {} : { offered_odds: selection.offered_odds }),
    };
  }

  return {
    market: selection.market,
    ...(selection.period === "full_time" ? {} : { period: selection.period }),
    ...(selection.line == null ? {} : { line: selection.line }),
    ...(selection.score == null ? {} : { score: selection.score }),
    ...(selection.offered_odds == null ? {} : { offered_odds: selection.offered_odds }),
  };
}

export async function readTicket(source: TicketReadSource): Promise<TicketReading> {
  const response = await fetch(`${ENGINE_URL}/v1/tickets/read`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(source),
  });
  if (!response.ok) throw new Error(await parseError(response));
  return (await response.json()) as TicketReading;
}

export async function createResearchJobs(
  sessionId: string,
  matches: MatchDraft[],
  replaceJobIds: string[],
): Promise<ResearchJob[]> {
  const response = await fetch(`${ENGINE_URL}/v1/research/jobs`, {
    method: "POST",
    headers: sessionHeaders(sessionId),
    body: JSON.stringify({
      matches: matches.map(({ selections, ...match }) => ({
        ...match,
        kickoff: match.kickoff
          ? new Date(`${match.kickoff}T12:00:00`).toISOString()
          : null,
        selections: selections.map(selectionPayload),
      })),
      replace_job_ids: replaceJobIds,
    }),
  });
  if (!response.ok) throw new Error(await parseError(response));
  const body = (await response.json()) as { jobs: ResearchJob[] };
  return body.jobs;
}

export async function createResearchFromQuestion(
  sessionId: string,
  question: string,
  replaceJobIds: string[],
): Promise<ResearchQuestionResult> {
  const response = await fetch(`${ENGINE_URL}/v1/research/query`, {
    method: "POST",
    headers: sessionHeaders(sessionId),
    body: JSON.stringify({
      question: question.trim(),
      replace_job_ids: replaceJobIds,
    }),
  });
  if (!response.ok) throw new Error(await parseError(response));
  return (await response.json()) as ResearchQuestionResult;
}

export async function getResearchJob(
  sessionId: string,
  jobId: string,
): Promise<ResearchJob> {
  const response = await fetch(`${ENGINE_URL}/v1/research/jobs/${jobId}`, {
    headers: sessionHeaders(sessionId),
    cache: "no-store",
  });
  if (!response.ok) throw new Error(await parseError(response));
  return (await response.json()) as ResearchJob;
}

export async function deleteResearchJob(sessionId: string, jobId: string): Promise<void> {
  const response = await fetch(`${ENGINE_URL}/v1/research/jobs/${jobId}`, {
    method: "DELETE",
    headers: sessionHeaders(sessionId),
  });
  if (!response.ok && response.status !== 404) throw new Error(await parseError(response));
}

export async function watchResearchJob(
  sessionId: string,
  jobId: string,
  onEvent: (event: ResearchEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const response = await fetch(`${ENGINE_URL}/v1/research/jobs/${jobId}/events`, {
    headers: sessionHeaders(sessionId),
    cache: "no-store",
    signal,
  });
  if (!response.ok || !response.body) throw new Error(await parseError(response));

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop() ?? "";
    for (const block of blocks) {
      const data = block
        .split("\n")
        .find((line) => line.startsWith("data: "))
        ?.slice(6);
      if (data) onEvent(JSON.parse(data) as ResearchEvent);
    }
  }
}
