"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { type ChatResponse, type HistoryMessage, sendFeedback, type Source, streamChat, type ToolCall } from "@/lib/api";
import { TOOL_LABELS } from "@/lib/format";

import { AnswerMarkdown } from "./AnswerMarkdown";
import { type PanelContent, SidePanel } from "./SidePanel";

type PendingTool = { name: string; arguments: string; result?: Record<string, unknown> };

type Message =
  | { id: string; role: "user"; content: string }
  | {
      id: string;
      role: "assistant";
      content: string;
      sources: Source[];
      tools: PendingTool[];
      response?: ChatResponse;
      error?: string;
      streaming: boolean;
      feedback?: 1 | -1;
    };

const EXAMPLES = [
  "Jestem programistą na B2B, 240 tys. zł przychodu i 20 tys. zł kosztów. Liniowy czy ryczałt 12%?",
  "Ile dostanę na rękę z umowy zlecenia na 5000 zł brutto?",
  "Mam 24 lata i pracuję na umowie zlecenia. Czy płacę PIT?",
  "Do kiedy mogę złożyć oświadczenie o wyborze ryczałtu?",
];

const newId = () => Math.random().toString(36).slice(2);

function toHistory(messages: Message[]): HistoryMessage[] {
  return messages
    .filter((m) => m.role === "user" || (m.role === "assistant" && !m.error && m.content))
    .slice(-6)
    .map((m) => ({ role: m.role, content: m.content }));
}

export function Chat() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [panel, setPanel] = useState<PanelContent>(null);
  const sessionId = useRef<string>("");
  const abort = useRef<AbortController | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  useEffect(() => {
    sessionId.current = crypto.randomUUID();
  }, []);

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages]);

  const update = useCallback((id: string, fn: (m: Extract<Message, { role: "assistant" }>) => void) => {
    setMessages((prev) =>
      prev.map((m) => {
        if (m.id !== id || m.role !== "assistant") return m;
        const copy = { ...m, tools: [...m.tools] };
        fn(copy);
        return copy;
      }),
    );
  }, []);

  async function ask(question: string) {
    const q = question.trim();
    if (!q || busy) return;
    const history = toHistory(messages);
    const answerId = newId();
    setMessages((prev) => [
      ...prev,
      { id: newId(), role: "user", content: q },
      { id: answerId, role: "assistant", content: "", sources: [], tools: [], streaming: true },
    ]);
    setInput("");
    setBusy(true);
    abort.current = new AbortController();
    try {
      for await (const ev of streamChat(q, history, sessionId.current, abort.current.signal)) {
        update(answerId, (m) => {
          switch (ev.type) {
            case "sources":
              m.sources = ev.data;
              break;
            case "token":
              m.content += ev.data;
              break;
            case "tool_call":
              m.tools.push({ name: ev.data.name, arguments: ev.data.arguments });
              break;
            case "tool_result": {
              // replace (not mutate) the matching pending call: tool objects are shared with previous state
              const idx = m.tools.findLastIndex((x) => x.name === ev.data.name && !x.result);
              if (idx !== -1) m.tools[idx] = { ...m.tools[idx], result: ev.data.result };
              break;
            }
            case "done":
              m.response = ev.data;
              m.content = ev.data.answer;
              m.sources = ev.data.sources;
              break;
            case "error":
              m.error = ev.data.message;
              break;
          }
        });
      }
    } catch (e) {
      if ((e as Error).name !== "AbortError") {
        update(answerId, (m) => {
          m.error = "Nie udało się połączyć z serwerem. Sprawdź, czy API działa.";
        });
      }
    } finally {
      update(answerId, (m) => {
        m.streaming = false;
      });
      setBusy(false);
    }
  }

  async function feedback(m: Extract<Message, { role: "assistant" }>, value: 1 | -1) {
    const traceId = m.response?.trace_id;
    update(m.id, (x) => {
      x.feedback = value;
    });
    if (traceId) await sendFeedback(traceId, value).catch(() => undefined);
  }

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-1 flex-col px-4">
      <div className="flex-1 space-y-6 py-6">
        {messages.length === 0 && (
          <div className="py-10 text-center">
            <h1 className="text-2xl font-semibold">Zapytaj o podatki i składki</h1>
            <p className="mx-auto mt-2 max-w-xl text-sm text-zinc-500">
              JDG, B2B, umowa zlecenia i o dzieło. Odpowiedzi opierają się na aktualnych ustawach, z odnośnikami do
              przepisów, a kwoty liczą kalkulatory.
            </p>
            <div className="mt-6 grid gap-2 sm:grid-cols-2">
              {EXAMPLES.map((ex) => (
                <button
                  key={ex}
                  type="button"
                  onClick={() => ask(ex)}
                  className="rounded-lg border border-zinc-200 p-3 text-left text-sm hover:border-emerald-400 hover:bg-emerald-50 dark:border-zinc-800 dark:hover:bg-emerald-950/40"
                >
                  {ex}
                </button>
              ))}
            </div>
          </div>
        )}

        {messages.map((m) =>
          m.role === "user" ? (
            <div key={m.id} className="flex justify-end">
              <div className="max-w-[85%] rounded-2xl rounded-br-sm bg-emerald-600 px-4 py-2 text-white">{m.content}</div>
            </div>
          ) : (
            <div key={m.id} className="space-y-2">
              {m.tools.map((t, i) => (
                <button
                  key={i}
                  type="button"
                  disabled={!t.result}
                  onClick={() => t.result && setPanel({ kind: "tool", call: { name: t.name, arguments: JSON.parse(t.arguments || "{}"), result: t.result } as ToolCall })}
                  className="flex items-center gap-2 rounded-md border border-sky-200 bg-sky-50 px-3 py-1.5 text-xs text-sky-900 enabled:hover:bg-sky-100 dark:border-sky-900 dark:bg-sky-950/40 dark:text-sky-200"
                >
                  <span>{t.result ? "🧮" : "⏳"}</span>
                  <span>
                    {t.result ? "Kalkulator" : "Liczę"}: {TOOL_LABELS[t.name] ?? t.name}
                  </span>
                  {t.result && <span className="text-sky-600 underline">wynik</span>}
                </button>
              ))}

              {(m.content || m.streaming) && (
                <div className="rounded-2xl rounded-bl-sm border border-zinc-200 bg-white px-4 py-3 dark:border-zinc-800 dark:bg-zinc-900">
                  {m.content ? (
                    <AnswerMarkdown
                      text={m.content}
                      sourceCount={m.sources.length}
                      onCite={(n) => {
                        const s = m.sources.find((x) => x.n === n);
                        if (s) setPanel({ kind: "source", source: s });
                      }}
                      onCalc={() => {
                        const call = m.response?.tool_calls.at(-1);
                        if (call) setPanel({ kind: "tool", call });
                      }}
                    />
                  ) : (
                    <p className="animate-pulse text-sm text-zinc-500">Szukam przepisów…</p>
                  )}
                </div>
              )}

              {m.error && (
                <p className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200">
                  {m.error}
                </p>
              )}

              {m.response?.warnings.map((w) => (
                <p
                  key={w}
                  className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-200"
                >
                  ⚠ {w}
                </p>
              ))}

              {!m.streaming && m.sources.some((s) => s.cited) && (
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {m.sources
                    .filter((s) => s.cited)
                    .map((s) => (
                      <button
                        key={s.chunk_id}
                        type="button"
                        onClick={() => setPanel({ kind: "source", source: s })}
                        className="rounded-full border border-zinc-200 px-2.5 py-0.5 text-xs text-zinc-700 hover:border-emerald-400 dark:border-zinc-700 dark:text-zinc-300"
                      >
                        [{s.n}] {s.ref_label}
                      </button>
                    ))}
                </div>
              )}

              {!m.streaming && m.response && (
                <div className="flex items-center justify-between gap-4 pt-1">
                  <p className="text-[11px] leading-snug text-zinc-400">{m.response.disclaimer}</p>
                  {m.response.trace_id && (
                    <div className="flex shrink-0 gap-1">
                      {([1, -1] as const).map((v) => (
                        <button
                          key={v}
                          type="button"
                          onClick={() => feedback(m, v)}
                          disabled={m.feedback !== undefined}
                          aria-label={v === 1 ? "Dobra odpowiedź" : "Zła odpowiedź"}
                          className={`rounded px-1.5 py-0.5 text-sm ${m.feedback === v ? "bg-zinc-200 dark:bg-zinc-700" : "opacity-60 enabled:hover:opacity-100"}`}
                        >
                          {v === 1 ? "👍" : "👎"}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          ),
        )}
        <div ref={bottom} />
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          ask(input);
        }}
        className="sticky bottom-0 flex gap-2 border-t border-zinc-200 bg-[var(--background)] py-4 dark:border-zinc-800"
      >
        <textarea
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              ask(input);
            }
          }}
          rows={2}
          maxLength={2000}
          placeholder="Np. Czy na ryczałcie mogę odliczyć składki ZUS?"
          className="flex-1 resize-none rounded-lg border border-zinc-300 bg-transparent px-3 py-2 text-sm outline-none focus:border-emerald-500 dark:border-zinc-700"
        />
        {busy ? (
          <button type="button" onClick={() => abort.current?.abort()} className="rounded-lg border border-zinc-300 px-4 text-sm dark:border-zinc-700">
            Stop
          </button>
        ) : (
          <button type="submit" disabled={!input.trim()} className="rounded-lg bg-emerald-600 px-4 text-sm font-medium text-white disabled:opacity-40">
            Wyślij
          </button>
        )}
      </form>

      <SidePanel content={panel} onClose={() => setPanel(null)} />
    </div>
  );
}
