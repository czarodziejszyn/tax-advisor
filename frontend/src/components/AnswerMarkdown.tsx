"use client";

import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

import { linkCitations } from "@/lib/format";

type Props = {
  text: string;
  sourceCount: number;
  onCite: (n: number) => void;
  onCalc: () => void;
};

/** Renders an answer; "[n]" become source chips, "[kalkulator]" opens the calculator result. */
export function AnswerMarkdown({ text, sourceCount, onCite, onCalc }: Props) {
  return (
    <div className="prose-answer">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a({ href, children }) {
            if (href?.startsWith("#cite-")) {
              const n = Number(href.slice(6));
              return (
                <button
                  type="button"
                  onClick={() => onCite(n)}
                  className="mx-0.5 inline-flex h-5 min-w-5 items-center justify-center rounded bg-emerald-100 px-1 align-baseline text-xs font-semibold text-emerald-800 hover:bg-emerald-200 dark:bg-emerald-900/60 dark:text-emerald-200"
                  title={`Pokaż źródło ${n}`}
                >
                  {n}
                </button>
              );
            }
            if (href === "#calc") {
              return (
                <button
                  type="button"
                  onClick={onCalc}
                  className="mx-0.5 inline-flex h-5 items-center rounded bg-sky-100 px-1.5 align-baseline text-xs font-semibold text-sky-800 hover:bg-sky-200 dark:bg-sky-900/60 dark:text-sky-200"
                  title="Pokaż wynik kalkulatora"
                >
                  kalkulator
                </button>
              );
            }
            return (
              <a href={href} target="_blank" rel="noreferrer" className="text-emerald-700 underline">
                {children}
              </a>
            );
          },
        }}
      >
        {linkCitations(text, sourceCount)}
      </ReactMarkdown>
    </div>
  );
}
