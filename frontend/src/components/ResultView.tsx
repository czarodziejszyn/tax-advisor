import { FORM_LABELS, formatPercent, formatPLN, humanize } from "@/lib/format";

type Json = string | number | boolean | null | Json[] | { [k: string]: Json };

// Keys whose values are not money amounts.
const NOT_MONEY = new Set(["rok", "etap", "najkorzystniejsza", "zwolnienie_mozliwe"]);
const RATE_KEYS = new Set(["stawka"]);
const META_KEYS = new Set(["zalozenia", "uwagi", "zrodla", "parametry", "powody_utraty"]);

function isNumeric(v: Json): boolean {
  return (typeof v === "number" || (typeof v === "string" && /^-?\d+(\.\d+)?$/.test(v))) && v !== "";
}

function Value({ k, v }: { k: string; v: Json }) {
  if (typeof v === "boolean") return <>{v ? "tak" : "nie"}</>;
  if (RATE_KEYS.has(k) && isNumeric(v)) return <>{formatPercent(v)}</>;
  if (isNumeric(v) && !NOT_MONEY.has(k)) return <>{formatPLN(v)}</>;
  if (k === "najkorzystniejsza" && typeof v === "string") return <>{FORM_LABELS[v] ?? v}</>;
  if (v === null) return <>—</>;
  if (typeof v === "object") return <KeyValues data={v as Record<string, Json>} />;
  return <>{String(v)}</>;
}

function KeyValues({ data }: { data: Record<string, Json> }) {
  const isGroup = (v: Json) => v !== null && typeof v === "object" && !Array.isArray(v);
  const flat = Object.entries(data).filter(([, v]) => !isGroup(v));
  const groups = Object.entries(data).filter(([, v]) => isGroup(v));
  return (
    <div className="space-y-3">
      {flat.length > 0 && (
        <dl className="grid grid-cols-[1fr_auto] gap-x-4 gap-y-1">
          {flat.map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="text-zinc-600 dark:text-zinc-400">{humanize(k)}</dt>
              <dd className="text-right tabular-nums">
                <Value k={k} v={v} />
              </dd>
            </div>
          ))}
        </dl>
      )}
      {/* nested objects (e.g. ZUS breakdown) get their own indented section */}
      {groups.map(([k, v]) => (
        <section key={k} className="border-l-2 border-zinc-200 pl-3 dark:border-zinc-800">
          <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-zinc-500">{humanize(k)}</h4>
          <KeyValues data={v as Record<string, Json>} />
        </section>
      ))}
    </div>
  );
}

const FORM_ROWS = [
  "na_reke_rocznie",
  "na_reke_miesiecznie",
  "podatek",
  "skladka_zdrowotna",
  "skladki_spoleczne",
  "danina_solidarnosciowa",
  "obciazenia_razem",
  "podstawa_opodatkowania",
  "strata_wobec_najkorzystniejszej_rocznie",
];

export function FormsTable({ forms, best }: { forms: Record<string, Record<string, Json>>; best?: string }) {
  const keys = Object.keys(forms);
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-zinc-200 dark:border-zinc-800">
            <th className="py-2 pr-3 text-left font-medium text-zinc-500" />
            {keys.map((f) => (
              <th key={f} className={`py-2 pl-3 text-right font-semibold ${f === best ? "text-emerald-700 dark:text-emerald-400" : ""}`}>
                {FORM_LABELS[f] ?? f}
                {f === "ryczalt" && forms[f].stawka !== undefined && ` ${formatPercent(forms[f].stawka)}`}
                {f === best && " ★"}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {FORM_ROWS.map((row) => (
            <tr key={row} className="border-b border-zinc-100 dark:border-zinc-900">
              <td className="py-1.5 pr-3 text-zinc-600 dark:text-zinc-400">{humanize(row)}</td>
              {keys.map((f) => (
                <td key={f} className={`py-1.5 pl-3 text-right tabular-nums ${row.startsWith("na_reke") ? "font-semibold" : ""}`}>
                  {forms[f][row] !== undefined ? formatPLN(forms[f][row]) : "—"}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Notes({ title, items }: { title: string; items: Json }) {
  if (!Array.isArray(items) || items.length === 0) return null;
  return (
    <div className="mt-4">
      <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-zinc-500">{title}</h3>
      <ul className="list-disc space-y-0.5 pl-5 text-zinc-600 dark:text-zinc-400">
        {items.map((it, i) => (
          <li key={i}>{String(it)}</li>
        ))}
      </ul>
    </div>
  );
}

/** Generic, readable rendering of any calculator result. */
export function ResultView({ result }: { result: Record<string, unknown> }) {
  const r = result as Record<string, Json>;
  if (typeof r.error === "string") return <p className="text-red-600">{r.error}</p>;
  const forms = r.formy as Record<string, Record<string, Json>> | undefined;
  const main = Object.fromEntries(Object.entries(r).filter(([k]) => !META_KEYS.has(k) && k !== "formy"));
  return (
    <div className="text-sm">
      {forms && <FormsTable forms={forms} best={r.najkorzystniejsza as string} />}
      <div className={forms ? "mt-4" : ""}>
        <KeyValues data={main} />
      </div>
      <Notes title="Powody" items={r.powody_utraty} />
      <Notes title="Założenia" items={r.zalozenia} />
      <Notes title="Uwagi" items={r.uwagi} />
      <Notes title="Podstawa prawna" items={r.zrodla} />
      {r.parametry && typeof r.parametry === "object" && (
        <details className="mt-4">
          <summary className="cursor-pointer text-xs text-zinc-500">Użyte parametry</summary>
          <pre className="mt-2 overflow-x-auto rounded bg-zinc-100 p-2 text-xs dark:bg-zinc-900">
            {JSON.stringify(r.parametry, null, 2)}
          </pre>
        </details>
      )}
    </div>
  );
}
