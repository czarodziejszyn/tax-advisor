/** API client for the FastAPI backend. Types mirror backend/app/api/schemas.py. */

/**
 * Empty by default: requests go to this app's own /api/* proxy (src/app/api/[...path]/route.ts), which forwards
 * them to the backend. Set NEXT_PUBLIC_API_URL only to call the backend directly from the browser.
 */
export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "";

export type Source = {
  n: number;
  chunk_id: number;
  ref_label: string;
  text: string;
  document_title: string;
  url: string | null;
  cited: boolean;
};

export type ToolCall = { name: string; arguments: Record<string, unknown>; result: Record<string, unknown> };

export type ChatResponse = {
  answer: string;
  sources: Source[];
  cited: number[];
  invalid_citations: number[];
  tool_calls: ToolCall[];
  numeric_check: { passed: boolean; checked: number; ungrounded: string[] } | null;
  legal_ref_check: { passed: boolean; checked: number; unverified: string[] } | null;
  guard: { label: string; reason: string; source: string } | null;
  warnings: string[];
  disclaimer: string;
  trace_id: string | null;
};

export type SourceDetail = {
  chunk_id: number;
  ref_label: string;
  chapter: string | null;
  text: string;
  document_title: string;
  document_short_name: string;
  url: string | null;
  consolidated_as_of: string | null;
};

export type HistoryMessage = { role: "user" | "assistant"; content: string };

export type ChatEvent =
  | { type: "sources"; data: Source[] }
  | { type: "token"; data: string }
  | { type: "tool_call"; data: { name: string; arguments: string } }
  | { type: "tool_result"; data: { name: string; result: Record<string, unknown> } }
  | { type: "done"; data: ChatResponse }
  | { type: "error"; data: { message: string; code?: string } };

/**
 * Incremental Server-Sent Events parser: feed decoded text chunks, get complete events back.
 * Handles events split across network chunks and multi-line `data:` fields.
 */
export class SSEParser {
  private buffer = "";

  push(chunk: string): ChatEvent[] {
    this.buffer += chunk.replace(/\r\n/g, "\n");
    const events: ChatEvent[] = [];
    let sep: number;
    while ((sep = this.buffer.indexOf("\n\n")) !== -1) {
      const block = this.buffer.slice(0, sep);
      this.buffer = this.buffer.slice(sep + 2);
      let type = "message";
      const data: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) type = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
      }
      if (!data.length) continue;
      try {
        events.push({ type, data: JSON.parse(data.join("\n")) } as ChatEvent);
      } catch {
        // ignore malformed events instead of breaking the stream
      }
    }
    return events;
  }
}

/** POST /api/chat with streaming; yields parsed events until the stream ends. */
export async function* streamChat(
  question: string,
  history: HistoryMessage[],
  sessionId: string,
  signal?: AbortSignal,
): AsyncGenerator<ChatEvent> {
  const res = await fetch(`${API_URL}/api/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, history, session_id: sessionId, stream: true }),
    signal,
  });
  if (!res.ok || !res.body) {
    const detail = await res.text().catch(() => "");
    yield { type: "error", data: { message: `Błąd serwera (${res.status}). ${detail.slice(0, 200)}` } };
    return;
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  const parser = new SSEParser();
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    for (const ev of parser.push(decoder.decode(value, { stream: true }))) yield ev;
  }
}

export async function getSource(chunkId: number): Promise<SourceDetail> {
  const res = await fetch(`${API_URL}/api/sources/${chunkId}`);
  if (!res.ok) throw new Error(`Nie udało się pobrać przepisu (${res.status})`);
  return res.json();
}

export async function sendFeedback(traceId: string, value: 1 | -1, comment?: string): Promise<void> {
  await fetch(`${API_URL}/api/feedback`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ trace_id: traceId, value, comment }),
  });
}

export type JsonSchema = {
  type?: string;
  title?: string;
  description?: string;
  properties?: Record<string, JsonSchema>;
  required?: string[];
  enum?: string[];
  default?: unknown;
  anyOf?: JsonSchema[];
  $ref?: string;
  $defs?: Record<string, JsonSchema>;
  format?: string;
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
};

export type Calculator = { slug: string; name: string; description: string; input_schema: JsonSchema };

export async function listCalculators(): Promise<Calculator[]> {
  const res = await fetch(`${API_URL}/api/calculate`);
  if (!res.ok) throw new Error(`Nie udało się pobrać kalkulatorów (${res.status})`);
  return res.json();
}

export async function runCalculator(slug: string, payload: Record<string, unknown>) {
  const res = await fetch(`${API_URL}/api/calculate/${slug}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const body = await res.json();
  if (!res.ok) {
    const detail = body?.detail;
    const msg =
      typeof detail === "string"
        ? detail
        : detail?.details?.map((d: { loc: string[]; msg: string }) => `${d.loc.join(".")}: ${d.msg}`).join("; ") ??
          detail?.error ??
          "Błąd obliczeń";
    throw new Error(msg);
  }
  return body as Record<string, unknown>;
}
