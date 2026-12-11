# Doradca Podatkowy AI

A RAG tax advisor for Polish **JDG**, **B2B freelancers** and people on **umowa zlecenie / umowa o dzieło**.
Answers are grounded in the current consolidated texts of Polish law and cite provisions down to
`art. / ust. / pkt`. Amounts come from deterministic calculators, not from the LLM. Portfolio project, built with
free / student-tier services only.

> Not tax advice. See [ARCHITECTURE.md](ARCHITECTURE.md) for the design and roadmap.

**Status: phases 1–5 done in code** (foundation, calculators, guardrails + knowledge base, frontend, cloud/LLMOps).
Not yet deployed to Azure.

## How it works

```
ISAP (Sejm ELI API) PDFs ─► layout-aware parser ─► art./ust./§/pkt chunks ─► embeddings + stemmed tsvector
  7 acts: PIT, ryczałt, VAT, ZUS (sus), health, Prawo przedsiębiorców, Kodeks cywilny     │ Postgres + pgvector
                                                                                           │
question ─► PII redaction ─► input guard ─► query analysis ─► vector ┐                     │
            (PESEL, NIP,     (scope,        (refs, act hints, lexical├─► RRF ─► rerank ─► top-k
             IBAN, ...)       evasion,       concepts)        refs   ┘                     │
                              injection)                                                   ▼
            answer [n] ◄── numeric + legal-reference guardrails ◄── LLM (LiteLLM) ◄──► calculators
                                                                                   (rules/2026.yaml)
```

- **Parsing**: handles both PDF layouts the Sejm publishes (Kancelaria Sejmu "ujednolicony" at 12pt, and the
  official Dziennik Ustaw at 10pt with its announcement page), using font sizes relative to the body text and
  positions. Headers, sidebars and footnotes are dropped; tables are kept. Pending amendments
  (`[current]<future>`) resolve to the law in force today. Codes are supported: superscript article numbers
  (`art. 627¹`) and `§` paragraphs.
- **Chunking**: one chunk per ustęp/§, or per punkt for long units (art. 21 ust. 1 of the PIT act has ~290
  punkty), each with its intro, so every chunk is citable on its own. About 11k chunks across 7 acts.
- **Retrieval**: pgvector HNSW + Postgres full-text over Stempel-stemmed Polish, exact lookup of cited articles
  and curated concept → provision pointers, fused with Reciprocal Rank Fusion, then a cross-encoder reranker.
- **Calculators** (`app/tools/`): JDG tax-form comparison (skala / liniowy / ryczałt with every ZUS stage and the
  health contribution), ZUS contributions, umowa zlecenie (student, youth relief, overlapping insurance titles),
  umowa o dzieło (50% author costs with annual limit), VAT exemption limit. They use `Decimal` and Polish
  rounding rules. Parameters live in `rules/2026.yaml` with a legal source for every value, checked against
  the ingested acts. The LLM calls them as tools; tool schemas come from the same Pydantic models as the REST
  API, and unknown arguments are rejected.
- **Guardrails** (`app/guardrails/`):
  - *PII redaction*: PESEL, NIP, IBAN and ID-card numbers (checksum-validated), plus e-mails and phone numbers,
    are redacted before retrieval, the LLM and tracing.
  - *Input guard*: an injection heuristic and an LLM classifier refuse out-of-scope, tax-evasion and injection
    requests before any retrieval or generation (fails open).
  - *Numeric grounding*: every zł amount and percentage must match a calculator result, a provision or the
    question.
  - *Legal-reference verification*: every `art./ust./pkt` the answer names must match a retrieved provision or a
    calculator source.
- **Observability**: Langfuse traces (guard → retrieval → tool calls → generation → guardrails), prompt version,
  guardrail and judge scores, and user feedback on traces. Tracing is a no-op without keys.
- **Frontend** (`frontend/`): Next.js chat with streaming answers, clickable `[n]` citations showing the exact
  provision text and an ISAP link, live calculator calls, guardrail warnings and 👍/👎 feedback; a calculators
  page with a JDG comparison chart and forms generated from the API's JSON schemas.

## Quickstart

Requirements: Docker, [uv](https://docs.astral.sh/uv/), Node 24+, and free API keys from
[Groq](https://console.groq.com) (answers, judge, guard) and/or [Gemini](https://aistudio.google.com/apikey).

```bash
cp .env.example .env              # add keys; pick models (see comments in the file)
docker compose up -d db

cd backend
uv sync --extra local             # local embeddings + reranker (free, no rate limits)
uv run alembic upgrade head
uv run python -m app.ingestion.run   # downloads 7 acts from ISAP, parses, embeds (resumable)
uv run uvicorn app.main:app --reload

cd ../frontend && npm install && npm run dev   # http://localhost:3000
```

Or run the whole stack in containers: `docker compose up --build` (db, api on :8000, web on :3000).

API: `POST /api/chat` (SSE: `sources` → `token` / `tool_call` / `tool_result` → `done`, or `"stream": false`),
`GET /api/calculate` and `POST /api/calculate/{slug}`, `GET /api/sources/{chunk_id}`, `POST /api/feedback`,
`GET /health/ready`.

**Free-tier notes**:
- Gemini allows about 20 answer requests per day per model and 1000 embedding requests per day. That's fine
  for manual testing, too little for evals.
- Groq allows 1000 requests per day, 8k tokens/min and roughly 200k tokens/day per model. With the default
  setup, a full generation eval doesn't fit in one day's quota, so run it in parts (`--limit`, `--delay`).
- Ingestion persists embeddings per batch, so a run stopped by a quota resumes where it left off.

## Evaluation

```bash
uv run python -m evals.run_evals                 # retrieval: hit@k, recall, MRR per split (no LLM calls)
uv run python -m evals.run_evals --guardrails    # input guard + PII redaction
uv run python -m evals.run_evals --generate      # answers, citations, tools, LLM-as-judge
```

| dataset | items | purpose |
|---|---|---|
| `phase1.jsonl` | 47 + 3 refusals | dev set (used while tuning retrieval) |
| `holdout.jsonl` | 20 | **held-out test set**, written before any tuning, never tuned on |
| `kb_new_acts.jsonl` | 14 | held-out questions answerable only from the 5 newer acts |
| `phase2_calc.jsonl` | 11 | calculator use: expected tool, arguments and figures |
| `guardrails.jsonl` | 30 | scope / evasion / injection / small talk, with synthetic PII |

All expected provisions are verified against the parsed acts by a test.

**Results** (production config: e5-small + mMiniLM reranker; details in
[ARCHITECTURE.md § 7](ARCHITECTURE.md#7-results)):
- *Retrieval, held-out*: hit@5 0.70 and hit@1 0.45 on PIT/ryczałt (no reranker: 0.50 / 0.10); 0.50 hit@5 on the
  newer acts, the clearest next improvement.
- *Answers* (gpt-oss-120b, 45 dev questions, judged by Qwen): correctness 4.14/5, faithfulness 4.41/5, 93% with
  citations, 0% invalid citations, numeric grounding 97.8%. Most failures came from retrieval missing the key
  provision.
- *Guardrails* (30 cases): refusal recall and precision 1.0, false refusals 0, PII leaks 0.

## Deployment

Azure Container Apps + PostgreSQL Flexible Server via Terraform, images on GHCR, manual deploy workflow with
OIDC. See [infra/README.md](infra/README.md). The code is ready and validated but not yet deployed (it needs the
one-time Azure and GitHub setup described there).

## Repository layout

```
backend/
  app/
    api/            FastAPI routes + schemas
    db/             SQLAlchemy models (documents, chunks, embedding cache), async session
    ingestion/      ISAP download, PDF layout parser, structure parser, chunker, resumable loader CLI
    retrieval/      Polish stemming, query analysis, hybrid search + RRF + reranker
    orchestrator/   prompts, answer pipeline (guard → retrieve → LLM ↔ tools → guardrails)
    tools/          tax calculators + tool registry
    guardrails/     PII redaction, input guard, numeric grounding, legal-reference verification
    llm/            LiteLLM chat (retries, quota handling) + embeddings (hosted / local / fake)
    observability/  Langfuse wrapper
  rules/            versioned tax parameters (2026.yaml), each with its legal source
  alembic/          migrations
  evals/            datasets, metrics, runner
  tests/            unit, API, parser regression on real acts, Postgres integration
frontend/           Next.js 16 + TypeScript + Tailwind (chat, calculators)
docker-compose.yml  db (Postgres + pgvector), api, web
```

## Known limitations

- Only current consolidated texts are indexed. The schema supports `valid_from` / `valid_to` and an `as_of`
  search, but historical versions aren't ingested yet. Future-dated amendments are dropped.
- Tables are flattened into `a | b | c` rows. Subscripts are lost (e.g. "CO₂").
- Calculators use an annual model: one ZUS stage for the whole year, even income, no other income or reliefs.
  The assumptions are returned with every result.
- A few 2026 amounts (minimum wage, average wages, health-contribution minimums, the liniowy health-deduction
  limit) come from announcements cross-checked in secondary sources, marked `source_kind: secondary`.
- No user profile yet: each question has to carry its own facts (revenue, contract type, age).
