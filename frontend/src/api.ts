export type Rating = "happy" | "neutral" | "not_happy";
export type User = { username: string; guest: boolean; admin: boolean };
export type Job = {
  title: string; link: string; company: string; location: string; experience: string;
  score?: number; label?: string; matched?: string[]; missing?: string[]; notes?: string[];
};
export type Message = {
  id: number; role: "user" | "assistant"; content: string; created_at: string; query_id: number | null;
  rating: Rating | null; file?: string; jobs?: Job[]; sections?: { number: string; title: string }[];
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
  totals: Totals & {
    questions: number; conversations: number; cost_per_question: number; median_wait_ms: number; not_answered: number;
  };
  daily: { date: string; questions: number; cost_usd: number; tokens: number }[];
  categories: (Counts & { name: string; count: number })[];
  satisfaction: { human: Counts; ai: Counts; rated_by_both: number; agree: number };
  stages: Stage[];
  missing: { ids: number[]; count: number; question: string; topic: string; resolved: boolean; created_at: string }[];
  conversations: {
    id: string; title: string; user: string; updated_at: string; messages: number; topic: string | null;
    satisfaction: Satisfaction | null; tokens: number; cost_usd: number;
  }[];
};

export class ApiError extends Error {
  constructor(message: string, public status: number) {
    super(message);
  }
}

export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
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
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    throw new ApiError(typeof detail === "string" ? detail : detail?.[0]?.msg ?? "Something went wrong. Please try again.", response.status);
  }
  return data as T;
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
