export type Rating = "happy" | "neutral" | "not_happy";
export type User = { username: string; guest: boolean; admin: boolean };
export type Job = {
  title: string; link: string; company: string; location: string; experience: string;
  score?: number; label?: string; matched?: string[]; missing?: string[]; notes?: string[];
  points?: { skills: number; role: number; experience: number; location?: number };
  taught?: Record<string, number>; // skill to week of the Accelerator
};
export type Message = {
  id: number; role: "user" | "assistant"; content: string; created_at: string; query_id: number | null;
  rating: Rating | null; file?: string; jobs?: Job[]; sections?: { number: string; title: string }[];
  jobs_checked?: number; ask_team?: string;
  ai?: { category: string; sentiment: Rating; reason: string } | null;
};
export type Conversation = { id: string; title: string; updated_at: string; preview: string };
export type Totals = {
  input_tokens: number; cached_tokens: number; output_tokens: number; thinking_tokens: number;
  total_tokens: number; cost_usd: number; calls: number;
};
export type Stage = Totals & { stage: string; model: string };
export type Usage = {
  total: Totals; stages: Stage[]; queries: { query_id: number; question: string; total: Totals; stages: Stage[] }[];
};
export type MyData = {
  memories: { id: number; fact: string }[];
  resume: { headline: string; years_experience: number; skills: string[]; qualifications: string[] } | null;
};
export type Counts = Record<Rating, number>;
export type Satisfaction = { rating: Rating; source: "human" | "ai" };
export type Analytics = {
  admin: boolean; // visitors see no names or contact details, and can't change anything
  totals: Totals & {
    questions: number; deleted_questions: number; conversations: number; cost_per_question: number; tokens_per_question: number;
    median_wait_ms: number; not_answered: number; corrected: number;
  };
  daily: { date: string; questions: number; cost_usd: number; tokens: number }[];
  categories: (Counts & { name: string; count: number })[];
  satisfaction: { human: Counts; ai: Counts; rated_by_both: number; agree: number };
  stages: Stage[];
  missing: { ids: number[]; count: number; question: string; topic: string; resolved: boolean; created_at: string }[];
  skill_gaps: { people: number; skills: { skill: string; people: number; jobs: number; week: number | null }[] };
  conversations: {
    id: string; title: string; user: string; open?: boolean; updated_at: string; messages: number; topic: string | null;
    satisfaction: Satisfaction | null; tokens: number; cost_usd: number;
  }[];
};

export class ApiError extends Error {
  constructor(message: string, public status: number) {
    super(message);
  }
}

async function request(path: string, method: string, body?: unknown): Promise<Response> {
  const form = body instanceof FormData;
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: body && !form ? { "Content-Type": "application/json" } : undefined,
      body: form ? body : body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError("You seem to be offline. Check your connection and try again.", 0);
  }
  if (!response.ok) {
    const detail = (await response.json().catch(() => null))?.detail;
    throw new ApiError(typeof detail === "string" ? detail : detail?.[0]?.msg ?? "Something went wrong. Please try again.", response.status);
  }
  return response;
}

export const api = async <T>(path: string, method = "GET", body?: unknown): Promise<T> => (await request(path, method, body)).json();

/** For replies: the server sends one JSON object per line, first the agent's steps and then the result. */
export async function ask<T>(path: string, body: unknown, onStep: (step: string) => void): Promise<T> {
  const reader = (await request(path, "POST", body)).body!.pipeThrough(new TextDecoderStream()).getReader();
  let text = "";
  for (;;) {
    const { done, value } = await reader.read().catch(() => ({ done: true, value: undefined }));
    text += value ?? "";
    for (let end; (end = text.indexOf("\n")) >= 0; text = text.slice(end + 1)) {
      const line = JSON.parse(text.slice(0, end));
      if (line.result) return line.result as T;
      if (line.error) throw new ApiError(line.error, line.status);
      onStep(line.step);
    }
    if (done) throw new ApiError("The connection dropped. Your reply may still arrive: reload in a moment, or try again.", 0);
  }
}

export const RATINGS: { value: Rating; label: string }[] = [
  { value: "happy", label: "Happy" },
  { value: "neutral", label: "Neutral" },
  { value: "not_happy", label: "Not happy" },
];
export const ratingLabel = (r: Rating) => RATINGS.find((x) => x.value === r)!.label;

export const money = (usd: number) =>
  usd === 0 ? "$0" : usd < 0.0001 ? "<$0.0001" : `$${usd.toFixed(usd < 0.1 ? 4 : 2)}`;
export const count = (n: number) => n.toLocaleString("en-IN");
export const clock = (iso: string) => new Date(iso).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });

export function day(iso: string): string {
  const date = new Date(iso);
  const start = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const ago = Math.round((start(new Date()) - start(date)) / 86_400_000);
  if (ago === 0) return "Today";
  if (ago === 1) return "Yesterday";
  return date.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
}
