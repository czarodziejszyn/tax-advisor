"use client";

import { useEffect, useState } from "react";

import { getSource, type Source, type SourceDetail, type ToolCall } from "@/lib/api";
import { TOOL_LABELS } from "@/lib/format";

import { ResultView } from "./ResultView";

export type PanelContent = { kind: "source"; source: Source } | { kind: "tool"; call: ToolCall } | null;

/** Right-hand panel: the exact legal text of a cited provision, or a calculator result. */
export function SidePanel({ content, onClose }: { content: PanelContent; onClose: () => void }) {
  const [detail, setDetail] = useState<SourceDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  const chunkId = content?.kind === "source" ? content.source.chunk_id : null;
  useEffect(() => {
    if (chunkId === null) return;
    let active = true;
    getSource(chunkId)
      .then((d) => active && setDetail(d))
      .catch((e: Error) => active && setError(e.message));
    return () => {
      active = false;
      setDetail(null);
      setError(null);
    };
  }, [chunkId]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  if (!content) return null;

  return (
    <aside
      className="fixed inset-y-0 right-0 z-30 flex w-full max-w-lg flex-col border-l border-zinc-200 bg-white shadow-xl dark:border-zinc-800 dark:bg-zinc-950"
      aria-label="Szczegóły źródła"
    >
      <header className="flex items-start justify-between gap-4 border-b border-zinc-200 p-4 dark:border-zinc-800">
        <div>
          <p className="text-xs uppercase tracking-wide text-zinc-500">
            {content.kind === "source" ? `Źródło [${content.source.n}]` : "Wynik kalkulatora"}
          </p>
          <h2 className="mt-1 font-semibold">
            {content.kind === "source" ? content.source.ref_label : TOOL_LABELS[content.call.name] ?? content.call.name}
          </h2>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded p-1 text-zinc-500 hover:bg-zinc-100 dark:hover:bg-zinc-800"
          aria-label="Zamknij"
        >
          ✕
        </button>
      </header>
      <div className="flex-1 overflow-y-auto p-4 text-sm leading-relaxed">
        {content.kind === "source" ? (
          <>
            <p className="mb-3 text-xs text-zinc-500">
              {(detail?.document_title ?? content.source.document_title) + (detail?.chapter ? ` · ${detail.chapter}` : "")}
              {detail?.consolidated_as_of && ` · stan prawny: ${detail.consolidated_as_of}`}
            </p>
            {error && <p className="mb-3 text-red-600">{error}</p>}
            <pre className="whitespace-pre-wrap font-sans">{detail?.text ?? content.source.text}</pre>
            {(detail?.url ?? content.source.url) && (
              <a
                href={(detail?.url ?? content.source.url) as string}
                target="_blank"
                rel="noreferrer"
                className="mt-4 inline-block text-emerald-700 underline dark:text-emerald-400"
              >
                Pełny tekst ustawy w ISAP ↗
              </a>
            )}
          </>
        ) : (
          <>
            <details className="mb-4">
              <summary className="cursor-pointer text-xs text-zinc-500">Parametry wywołania</summary>
              <pre className="mt-2 overflow-x-auto rounded bg-zinc-100 p-2 text-xs dark:bg-zinc-900">
                {JSON.stringify(content.call.arguments, null, 2)}
              </pre>
            </details>
            <ResultView result={content.call.result} />
          </>
        )}
      </div>
    </aside>
  );
}
