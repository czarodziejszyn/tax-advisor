"use client";

import { useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { type Calculator, type JsonSchema, listCalculators, runCalculator } from "@/lib/api";
import { FORM_LABELS, formatPLN, TOOL_LABELS } from "@/lib/format";

import { ResultView } from "./ResultView";

const input =
  "w-full rounded-md border border-zinc-300 bg-transparent px-2.5 py-1.5 text-sm outline-none focus:border-emerald-500 dark:border-zinc-700";

const ZUS_STAGES: Record<string, string> = {
  ulga_na_start: "Ulga na start (6 mies.)",
  preferencyjny: "Preferencyjny ZUS",
  maly_zus_plus: "Mały ZUS Plus",
  pelny: "Pełny ZUS",
};

/** Resolve "$ref" / "anyOf: [X, null]" into the concrete field schema. */
function resolve(schema: JsonSchema, defs: Record<string, JsonSchema>): JsonSchema {
  if (schema.$ref) return { ...defs[schema.$ref.split("/").pop() as string], ...schema, $ref: undefined };
  if (schema.anyOf) {
    const opt = schema.anyOf.find((o) => o.type !== "null") ?? {};
    return { ...resolve(opt, defs), description: schema.description, default: schema.default };
  }
  return schema;
}

/** Form generated from the calculator's JSON schema (the backend Pydantic model is the source of truth). */
function SchemaForm({ calc }: { calc: Calculator }) {
  const defs = calc.input_schema.$defs ?? {};
  const fields = Object.entries(calc.input_schema.properties ?? {}).map(([name, s]) => [name, resolve(s, defs)] as const);
  const [values, setValues] = useState<Record<string, unknown>>(() =>
    Object.fromEntries(fields.filter(([, s]) => s.default !== undefined && s.default !== null).map(([n, s]) => [n, s.default])),
  );
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      setResult(await runCalculator(calc.slug, values));
    } catch (err) {
      setError((err as Error).message);
      setResult(null);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="grid gap-6 md:grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)]">
      <form onSubmit={submit} className="space-y-3">
        {fields.map(([name, s]) => {
          const label = s.description ?? s.title ?? name;
          const required = calc.input_schema.required?.includes(name);
          if (s.type === "boolean")
            return (
              <label key={name} className="flex items-start gap-2 text-sm">
                <input
                  type="checkbox"
                  className="mt-1"
                  checked={Boolean(values[name])}
                  onChange={(e) => setValues({ ...values, [name]: e.target.checked })}
                />
                <span>{label}</span>
              </label>
            );
          return (
            <label key={name} className="block text-sm">
              <span className="mb-1 block text-zinc-600 dark:text-zinc-400">
                {label}
                {required && " *"}
              </span>
              {s.enum ? (
                <select className={input} value={String(values[name] ?? "")} onChange={(e) => setValues({ ...values, [name]: e.target.value })}>
                  {s.enum.map((opt) => (
                    <option key={opt} value={opt}>
                      {ZUS_STAGES[opt] ?? opt}
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  className={input}
                  type={s.format === "date" ? "date" : "text"}
                  inputMode={s.format === "date" ? undefined : "decimal"}
                  required={required}
                  value={String(values[name] ?? "")}
                  onChange={(e) => {
                    const raw = e.target.value.replace(",", ".").replace(/\s/g, "");
                    setValues({ ...values, [name]: raw === "" ? undefined : s.format === "date" ? e.target.value : raw });
                  }}
                />
              )}
            </label>
          );
        })}
        <button type="submit" disabled={loading} className="rounded-md bg-emerald-600 px-4 py-2 text-sm font-medium text-white disabled:opacity-50">
          {loading ? "Liczę…" : "Oblicz"}
        </button>
        {error && <p className="text-sm text-red-600">{error}</p>}
      </form>
      <div>{result ? <ResultView result={result} /> : <p className="text-sm text-zinc-500">Wynik pojawi się tutaj.</p>}</div>
    </div>
  );
}

/** Dedicated JDG comparison with a chart: the most common question. */
function JdgCalculator() {
  const [form, setForm] = useState({ revenue: "240000", costs: "20000", zus_stage: "pelny", sickness_insurance: true, ryczalt_rate: "0.12" });
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState<string | null>(null);

  const payload = () => ({
    ...form,
    revenue: form.revenue.replace(/\s/g, "").replace(",", "."),
    costs: form.costs.replace(/\s/g, "").replace(",", ".") || "0",
    ryczalt_rate: form.ryczalt_rate || undefined,
  });

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      setResult(await runCalculator("jdg-tax-forms", payload()));
    } catch (err) {
      setError((err as Error).message);
    }
  }

  useEffect(() => {
    // Show the example comparison on first load (state is set in the promise callback, not synchronously).
    runCalculator("jdg-tax-forms", payload())
      .then(setResult)
      .catch((err: Error) => setError(err.message));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- run once with the example values
  }, []);

  const forms = (result?.formy ?? {}) as Record<string, Record<string, string>>;
  const chart = Object.entries(forms).map(([k, f]) => ({
    name: FORM_LABELS[k] ?? k,
    "Na rękę": Number(f.na_reke_rocznie),
    Podatek: Number(f.podatek) + Number(f.danina_solidarnosciowa ?? 0),
    "Składka zdrowotna": Number(f.skladka_zdrowotna),
    "Składki społeczne": Number(f.skladki_spoleczne),
  }));

  return (
    <div className="grid gap-6 md:grid-cols-[minmax(0,1fr)_minmax(0,1.6fr)]">
      <form onSubmit={submit} className="space-y-3 text-sm">
        <label className="block">
          <span className="mb-1 block text-zinc-600 dark:text-zinc-400">Roczny przychód (zł)</span>
          <input className={input} inputMode="decimal" value={form.revenue} onChange={(e) => setForm({ ...form, revenue: e.target.value })} />
        </label>
        <label className="block">
          <span className="mb-1 block text-zinc-600 dark:text-zinc-400">Roczne koszty (zł)</span>
          <input className={input} inputMode="decimal" value={form.costs} onChange={(e) => setForm({ ...form, costs: e.target.value })} />
        </label>
        <label className="block">
          <span className="mb-1 block text-zinc-600 dark:text-zinc-400">Etap ZUS</span>
          <select className={input} value={form.zus_stage} onChange={(e) => setForm({ ...form, zus_stage: e.target.value })}>
            {Object.entries(ZUS_STAGES)
              .filter(([k]) => k !== "maly_zus_plus")
              .map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
          </select>
        </label>
        <label className="block">
          <span className="mb-1 block text-zinc-600 dark:text-zinc-400">Stawka ryczałtu</span>
          <select className={input} value={form.ryczalt_rate} onChange={(e) => setForm({ ...form, ryczalt_rate: e.target.value })}>
            <option value="">— pomiń ryczałt —</option>
            {[["0.03", "3%"], ["0.055", "5,5%"], ["0.085", "8,5%"], ["0.12", "12% (IT)"], ["0.14", "14%"], ["0.15", "15%"], ["0.17", "17%"]].map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={form.sickness_insurance} onChange={(e) => setForm({ ...form, sickness_insurance: e.target.checked })} />
          Dobrowolne ubezpieczenie chorobowe
        </label>
        <button type="submit" className="rounded-md bg-emerald-600 px-4 py-2 font-medium text-white">
          Porównaj
        </button>
        {error && <p className="text-red-600">{error}</p>}
      </form>
      <div className="space-y-4">
        {chart.length > 0 && (
          <div className="h-64 w-full">
            <ResponsiveContainer>
              <BarChart data={chart} margin={{ left: 10, right: 10 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#a1a1aa33" />
                <XAxis dataKey="name" tick={{ fontSize: 12 }} />
                <YAxis tickFormatter={(v) => `${Math.round(v / 1000)}k`} tick={{ fontSize: 12 }} />
                <Tooltip formatter={(v) => formatPLN(v)} />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Bar dataKey="Na rękę" stackId="a" fill="#059669" />
                <Bar dataKey="Podatek" stackId="a" fill="#f59e0b" />
                <Bar dataKey="Składka zdrowotna" stackId="a" fill="#0ea5e9" />
                <Bar dataKey="Składki społeczne" stackId="a" fill="#a1a1aa" />
              </BarChart>
            </ResponsiveContainer>
          </div>
        )}
        {result && <ResultView result={result} />}
      </div>
    </div>
  );
}

export function Calculators() {
  const [calcs, setCalcs] = useState<Calculator[]>([]);
  const [active, setActive] = useState("jdg-tax-forms");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listCalculators()
      .then(setCalcs)
      .catch((e: Error) => setError(e.message));
  }, []);

  const tabs = calcs.length ? calcs : [{ slug: "jdg-tax-forms", name: "compare_jdg_tax_forms", description: "", input_schema: {} }];
  const current = calcs.find((c) => c.slug === active);

  return (
    <div className="mx-auto w-full max-w-5xl px-4 py-6">
      <h1 className="text-2xl font-semibold">Kalkulatory</h1>
      <p className="mt-1 text-sm text-zinc-500">
        Te same kalkulatory, z których korzysta asystent. Parametry na 2026 r. z podstawą prawną.
      </p>
      {error && <p className="mt-4 text-sm text-red-600">Nie udało się połączyć z API: {error}</p>}
      <div className="mt-6 flex flex-wrap gap-2 border-b border-zinc-200 dark:border-zinc-800">
        {tabs.map((c) => (
          <button
            key={c.slug}
            type="button"
            onClick={() => setActive(c.slug)}
            className={`-mb-px border-b-2 px-3 py-2 text-sm ${active === c.slug ? "border-emerald-600 font-medium text-emerald-700 dark:text-emerald-400" : "border-transparent text-zinc-500 hover:text-zinc-800 dark:hover:text-zinc-200"}`}
          >
            {TOOL_LABELS[c.name] ?? c.name}
          </button>
        ))}
      </div>
      <div className="pt-6">{active === "jdg-tax-forms" ? <JdgCalculator /> : current && <SchemaForm key={current.slug} calc={current} />}</div>
    </div>
  );
}
