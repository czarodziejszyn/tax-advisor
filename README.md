# Doradca Podatkowy AI

A RAG tax advisor for Polish **JDG**, **B2B freelancers** and people on **umowa zlecenie / umowa o dzieło**.
Answers are grounded in the current consolidated texts of Polish tax acts and cite provisions down to
`art. / ust. / pkt`. Portfolio project, built with free / student-tier services only.

> Not tax advice. See [ARCHITECTURE.md](ARCHITECTURE.md) for the full design and roadmap.

**Status: phase 2 (calculators)**
- Phase 1: ingestion of *ustawa o PIT* and *ustawa o ryczałcie*, hybrid retrieval, `/api/chat` with citations
  (SSE streaming), Langfuse tracing, 50-question eval set.
- Phase 2: deterministic tax calculators that the assistant calls as tools, versioned 2026 rules, and a
  numeric grounding guardrail.

## How it works

```
ISAP (Sejm ELI API) PDF ──► layout-aware parser ──► art./ust./pkt chunks ──► embeddings + stemmed tsvector
                                                                                    │ Postgres + pgvector
question ──► query analysis ──► vector ┐                                            │
             (refs, act hints,  lexical├─► RRF fusion ─► (rerank) ─► top-k ─► LLM (LiteLLM) ◄──► calculators
              concepts, glossary) refs ┘                                            │       (rules/2026.yaml)
                                                         numeric guardrail ◄── answer [n] + sources
```

- **Parsing**: Kancelaria Sejmu PDFs are parsed from font sizes and positions. Headers, sidebars and footnotes
  are dropped and tables are kept. Pending amendments (`[current]<future>`) resolve to the law in force today.
  Indentation margins are detected separately for each PDF.
- **Chunking**: one chunk per ustęp, or per punkt for long ustępy (art. 21 ust. 1 has ~290 punkty), each with
  its intro, so every chunk is citable on its own: `art. 21 ust. 1 pkt 148 ustawy o PIT`.
- **Retrieval**: pgvector HNSW + Postgres full-text over Stempel-stemmed Polish (stemmed in Python, because
  managed Postgres can't load Polish dictionaries). On top of that: exact lookup of cited articles and curated
  concept → provision pointers ("podatek liniowy" → art. 30c). Results are fused with Reciprocal Rank Fusion,
  with an optional cross-encoder reranker.
- **Generation**: provider-agnostic via LiteLLM. Answers must cite `[n]`; citations are parsed and invalid ones
  flagged.
- **Calculators** (`app/tools/`): JDG tax-form comparison (skala / liniowy / ryczałt with ZUS stages and the
  health contribution), ZUS contributions, umowa zlecenie (student, youth relief, overlapping insurance titles),
  umowa o dzieło (50% author costs with annual limit), VAT exemption limit. They use `Decimal` and Polish
  rounding rules. Parameters live in `rules/<year>.yaml` with a legal source for every value, and each result
  reports the parameters and sources it used. The LLM calls them as tools: the prompt forbids it from doing
  its own arithmetic, and tool schemas are derived from the Pydantic inputs.
- **Numeric guardrail**: every money amount and percentage in an answer must match a calculator result, a
  retrieved provision or the user's question. Otherwise the answer carries a warning and a Langfuse score.
- **Observability**: Langfuse traces (retrieval → generation), prompt version on every trace, user feedback
  and judge scores attached to traces. Tracing is a no-op when keys aren't set.

## Quickstart

Requirements: Docker, [uv](https://docs.astral.sh/uv/), a free [Gemini API key](https://aistudio.google.com/apikey).

```bash
cp .env.example .env            # add GEMINI_API_KEY (and optionally Langfuse keys)
docker compose up -d db

cd backend
uv sync
uv run alembic upgrade head
uv run python -m app.ingestion.run          # downloads acts from ISAP, parses, embeds (~2.6k chunks)
uv run uvicorn app.main:app --reload
```

```bash
curl -N localhost:8000/api/chat -H 'content-type: application/json' \
  -d '{"question": "Jaka stawka ryczałtu przysługuje programiście?"}'
```

SSE events: `sources` → `token` / `tool_call` / `tool_result`… → `done` (full answer, cited sources, tool calls,
`numeric_check`, `warnings`, `trace_id`). Use `"stream": false` for plain JSON.

Calculators can also be called directly:

```bash
curl localhost:8000/api/calculate        # list + input schemas
curl localhost:8000/api/calculate/jdg-tax-forms -H 'content-type: application/json' \
  -d '{"revenue": 240000, "costs": 20000, "ryczalt_rate": 0.12}'
```

Other endpoints: `GET /api/sources/{chunk_id}`, `POST /api/feedback`, `GET /health/ready`.

Without any API keys you can still run ingestion and retrieval with local embeddings:
`uv sync --extra local` and `EMBEDDING_MODEL=local/intfloat/multilingual-e5-small EMBEDDING_DIM=384`
(the dimension is fixed by the migration, so use a fresh database).

## Evaluation

```bash
uv run python -m evals.run_evals              # retrieval: hit@k, recall, MRR (no LLM calls)
uv run python -m evals.run_evals --generate   # + answers, citation precision, LLM-as-judge
```

Datasets (all files in `backend/evals/datasets/` are evaluated by default):
- [`phase1.jsonl`](backend/evals/datasets/phase1.jsonl): 47 questions with expected provisions and key points,
  plus 3 refusal cases (out of scope, tax evasion, off-topic). Every expected provision is verified against the
  parsed acts by a test.
- [`phase2_calc.jsonl`](backend/evals/datasets/phase2_calc.jsonl): 11 calculation questions with the expected
  tool, arguments and figures, including one that should trigger a clarifying question. Metrics: tool selection
  and argument accuracy, recall of expected numbers in the answer, numeric grounding rate.

Phase-1 retrieval baseline (local `multilingual-e5-small`, no reranker, k=8):

| retrievers | hit@1 | hit@5 | hit@8 | MRR |
|---|---|---|---|---|
| vector | 0.34 | 0.53 | 0.64 | 0.43 |
| lexical | 0.09 | 0.23 | 0.34 | 0.15 |
| vector + lexical | 0.21 | 0.62 | 0.66 | 0.36 |
| + exact refs + concept refs (default) | **0.36** | **0.70** | **0.75** | **0.48** |

Notes on these numbers:
- Lexical search improves recall but costs precision at rank 1. Postgres `ts_rank` has no IDF, and the
  language of legal acts is homogeneous. Filtering high-document-frequency terms didn't help. A cross-encoder
  reranker is the next lever.
- Concept pointers were written with domain knowledge, partly while writing the dataset, so their contribution
  is likely optimistic. Phase 3 adds a held-out split.
- No question names an article explicitly, so `exact_ref` shows no effect here; unit and integration tests
  cover it.

## Repository layout

```
backend/
  app/
    api/            FastAPI routes + schemas
    db/             SQLAlchemy models, async session
    ingestion/      ISAP download, PDF layout parser, structure parser, chunker, loader CLI
    retrieval/      Polish stemming, query analysis, hybrid search + RRF
    orchestrator/   prompts, answer pipeline (LLM ↔ tools loop), citation parsing
    tools/          tax calculators + tool registry
    guardrails/     numeric grounding
    llm/            LiteLLM chat + embeddings (hosted / local / fake)
    observability/  Langfuse wrapper
  rules/            versioned tax parameters (2026.yaml), each with its legal source
  alembic/          migrations (pgvector, HNSW, GIN)
  evals/            dataset, metrics, runner
  tests/            unit, API, parser regression on real acts, Postgres integration
docker-compose.yml  Postgres + pgvector, API
```

## Known limitations (phase 1)

- Only the current consolidated texts are indexed. The schema has `valid_from` / `valid_to` and the search
  supports an `as_of` date, but historical versions aren't ingested yet.
- Future-dated amendments are dropped. Their effective dates live in footnotes, which aren't parsed yet.
- Tables are flattened into `a | b | c` rows. Subscripts are lost (for example "CO₂").
- Calculators use an annual model: one ZUS stage for the whole year, even income, no other income sources or
  reliefs. The assumptions are returned with every result.
- Some 2026 parameters (ZUS bases, health-contribution amounts, VAT limit, liniowy health-deduction limit) were
  cross-checked in secondary sources and are marked `source_kind: secondary` in `rules/2026.yaml`. Verify them
  against Monitor Polski / zus.pl before relying on them.
- Input guardrails (PII redaction, scope classification, prompt injection) come in phase 3.
