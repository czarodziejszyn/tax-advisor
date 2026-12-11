# Doradca Podatkowy AI — Architecture

A portfolio project: a RAG-based tax advisor for Polish **JDG** (jednoosobowa działalność gospodarcza),
**B2B freelancers**, and people working on **umowa zlecenie / umowa o dzieło**.
Answers are grounded in Polish law with article-level citations; all numbers come from deterministic calculators.

> Not binding tax advice. Every answer carries a disclaimer.

---

## 1. Scope

### In scope
| Area | Topics |
|---|---|
| JDG forms of taxation | skala podatkowa, podatek liniowy, ryczałt ewidencjonowany (rates by activity), IP Box |
| ZUS (JDG) | ulga na start, preferencyjny ZUS, Mały ZUS Plus, full ZUS, składka zdrowotna per tax form |
| VAT | zwolnienie podmiotowe/przedmiotowe, registration, cross-border services (import/export usług), KSeF basics |
| Umowa zlecenie | ZUS contributions, students < 26 exemption, zbieg tytułów ubezpieczeń, KUP 20% |
| Umowa o dzieło | KUP 20% vs 50% (autorskie koszty) and annual limit, no ZUS (with exceptions), RUD reporting |
| Cross-cutting | ulga dla młodych, kwota wolna, deadlines, forms (PIT-36/36L/28/37/11), B2B vs zlecenie vs dzieło comparison |

### Out of scope
Companies (spółki), CIT, filing returns on the user's behalf, accounting/bookkeeping, requests that look like tax evasion.

---

## 2. Stack (free / student-friendly)

| Layer | Choice | Why / cost |
|---|---|---|
| Backend | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy + Alembic, `uv` | — |
| LLM gateway | **LiteLLM** (provider-agnostic) | swap models without code changes |
| Main LLM | **Groq** `openai/gpt-oss-120b` (free tier: 1000 req/day, ~200k tokens/day); Gemini Flash as alternative | Gemini's free tier allows ~20 answer requests/day: too few for evals |
| Guard LLM | **Groq** `openai/gpt-oss-20b`, low reasoning effort | separate quota; fast |
| Eval judge | **Groq** `qwen/qwen3.8-27b`, a *different* model family than the generator | reduces self-preference bias |
| Embeddings | Gemini embedding API (free tier); local alternative: sentence-transformers (`multilingual-e5-small` baseline, BGE-M3 for quality) | multilingual; local = free, deterministic, CI-friendly |
| Reranker | local cross-encoder via sentence-transformers (`mmarco-mMiniLMv2-L12`, `bge-reranker-v2-m3`); Cohere via LiteLLM optional | biggest single retrieval gain on the held-out set |
| Database | **PostgreSQL 16 + pgvector** (HNSW) + full-text search | one DB for vectors, BM25-ish, app data |
| Polish lexical search | stem in Python with Stempel (`pystempel`, polimorf model) → `tsvector` with `simple` config | managed Postgres can't load custom ispell dictionaries |
| Observability | **Langfuse Cloud** (free Hobby tier, EU region) | traces, prompt versions, datasets, scores |
| Evaluation | `pytest` + custom metrics + Langfuse datasets (Ragas metrics optional) | — |
| Frontend | Next.js 16 (App Router) + TypeScript + Tailwind, Recharts, react-markdown | shadcn/ui skipped: interactive CLI, little gain at this size |
| Cloud | **Azure for Students** ($100/yr credit, no card), region **Poland Central** | EU/PL data residency |
| Compute | Azure Container Apps (scale-to-zero) for API; Container Apps Job for ingestion | stays within free grant |
| DB hosting | Azure Database for PostgreSQL Flexible Server (B1ms, `vector` extension) | student free tier / credits; fallback Neon free |
| Frontend hosting | Azure Static Web Apps (free) or Vercel Hobby | free |
| IaC / CI | Terraform (azurerm), GitHub Actions, GHCR | free |

Free-tier limits change; LiteLLM + config keeps every provider swappable.
**Privacy note:** free-tier LLM APIs may use inputs for training → PII is redacted *before* any LLM call.

---

## 3. High-level architecture

```
┌──────────────┐   SSE    ┌───────────────────────────────────────────────────────────┐
│  Next.js UI  │ ───────► │ FastAPI                                                   │
│ chat, cites, │          │  /chat  /calculate/*  /profile  /sources/{id}  /feedback  │
│ calculators  │          └──────────────┬────────────────────────────────────────────┘
└──────────────┘                         ▼
                          ┌──────────────────────────────┐
                          │ Orchestrator (tool-calling)  │
                          │ 1. input guardrails          │
                          │ 2. query rewrite + routing   │
                          │ 3. hybrid retrieval + rerank │◄──── Postgres + pgvector
                          │ 4. calculator tools          │
                          │ 5. LLM answer (LiteLLM)      │
                          │ 6. output guardrails         │
                          └──────────────┬───────────────┘
                                         │ traces, scores
                                         ▼
                                  Langfuse Cloud (EU)

Ingestion job (scheduled): ISAP · EUREKA · podatki.gov.pl · ZUS · biznes.gov.pl
   fetch → parse → legal-structure chunking → lemmatize → embed → upsert (versioned)
```

---

## 4. Components

### 4.1 Knowledge base & retrieval
**Sources**
- Consolidated acts (ISAP, via the Sejm ELI API; we use the Kancelaria Sejmu "ujednolicony" PDF, which includes
  amendments published after the last official tekst jednolity). Phase 1: ustawa o PIT, ustawa o ryczałcie.
  Later: ustawa o PIT, ustawa o zryczałtowanym podatku dochodowym, ustawa o VAT,
  Ordynacja podatkowa, ustawa o systemie ubezpieczeń społecznych, ustawa o świadczeniach opieki zdrowotnej,
  Kodeks cywilny (umowa zlecenie / o dzieło definitions), ustawa o prawie autorskim (for 50% KUP).
- Objaśnienia podatkowe MF, curated subset of interpretacje indywidualne (EUREKA), official guides.

**Parsing** (`app/ingestion/pdf.py`, `structure.py`)
- Body text is selected by font size and position. Page header/footer bounds are detected per page, the
  footnote area is found from its separator rule, and the page-1 sidebar is excluded. 10pt table cells are kept
  as `a | b` rows.
- Hierarchy comes from indentation. Margins are inferred per PDF because they differ between acts.
- `[text in force now]<text in force later>` markup resolves to the current law.

**Chunking**
- Acts: one chunk per ustęp. Long ustępy are split per punkt, and each punkt chunk repeats the ustęp intro.
  Every chunk carries its hierarchy path and a human-readable reference (`art. 22 ust. 9 pkt 3 ustawy o PIT`).
  Repealed units are skipped.
- Interpretations: split into *stan faktyczny*, *pytanie*, *stanowisko organu*; metadata: sygnatura, date, topic.

**Schema (simplified)**
```
documents(id, source_type, title, url, act_id, published_at, valid_from, valid_to, raw_uri, hash)
chunks(id, document_id, ref_path, ref_label, text, text_lemmas tsvector, embedding vector(N),
       valid_from, valid_to, topics text[], token_count)
```

**Retrieval pipeline**
1. Query analysis: explicit article references (regex, bound to the nearest act name), act hints
   ("ryczałt" → ustawa o ryczałcie), a glossary that expands colloquial → legal terms for lexical search, and
   curated **concept → provision pointers** ("podatek liniowy" → art. 30c), each verified by a test.
2. Temporal filter (`valid_from <= as_of < valid_to`; defaults to the current version).
3. Four rankings: pgvector (cosine, HNSW), `ts_rank_cd` over stemmed text, exact article lookup (weight 2),
   concept pointers (weight 1), fused with **Reciprocal Rank Fusion**.
4. Optional cross-encoder rerank (LiteLLM, e.g. Cohere) → top-k into context.
5. `RETRIEVERS` lets you switch rankings on and off for ablations (see README for the phase-1 baseline).

### 4.2 Calculators (deterministic tools)
- Rules in `rules/<year>.yaml` (rates, thresholds, ZUS bases, health contribution rules, KUP limits), each value
  with a source reference. Calculators are pure Python, 100% unit-tested against hand-checked cases.
- Tools exposed to the LLM (implemented in phase 2 unless marked):
  - `compare_jdg_tax_forms`: skala vs liniowy vs ryczałt, incl. ZUS + zdrowotna, net result
  - `calc_zus_jdg`: monthly social contributions per stage + minimum health contribution
  - `calc_umowa_zlecenie`: contributions, PIT advance, net (student, youth relief, overlapping titles)
  - `calc_umowa_o_dzielo`: KUP 20/50% with annual limit, PIT advance, net
  - `vat_exemption_check`: art. 113 limit, prorated for a mid-year start
  - `compare_contract_types`, `tax_deadlines`: planned
- Tool JSON schemas are derived from the Pydantic input models (one source of truth for LLM and REST).
  Each result returns `parametry` (values used) and `zrodla` (their legal sources).
- The LLM never computes numbers itself; the orchestrator runs a streaming LLM ↔ tool loop (max 3 tool rounds).

### 4.3 Guardrails
Implemented in `app/guardrails/`, wired into `orchestrator/chat.py` in this order:

1. **PII redaction** (`pii.py`): PESEL, NIP, IBAN (mod-97) and ID-card numbers are redacted when the checksum is
   valid or a keyword labels them ("PESEL: …"), which keeps false positives on amounts near zero; e-mails and
   phone numbers too (never followed by zł / % / tys.). Question and history are redacted before retrieval, the
   LLM and Langfuse. The user sees a notice and the trace gets a `pii_redacted` score.
2. **Input guard** (`input_guard.py`): an injection heuristic (PL/EN phrases, attempts to break the context tags)
   plus an LLM classifier labelling `in_scope / out_of_scope / evasion / injection / chit_chat`. Refusals and
   small talk get templated Polish answers without retrieval or generation. Fails open: a classifier error never
   blocks a legitimate user.
3. **Numeric grounding** (`numbers.py`): every zł amount and percentage in the answer must match a calculator
   result (including the parameters it used), a retrieved provision or the question, with a tolerance for
   rounding to full złoty. Numbers inside legal references (art. 22 ust. 9) don't count as evidence.
4. **Legal-reference verification** (`legal_refs.py`): every art./ust./§/pkt the answer names must be compatible
   with a retrieved provision or a calculator's legal source (act-aware).

Failed checks 3–4 add a visible warning; all decisions are logged as Langfuse scores. Retrieved documents are
the project's own legal texts, so injection checks run on user input only (revisit when EUREKA rulings are added).
Not implemented: a separate faithfulness judge at runtime (the eval judge covers it offline).

### 4.4 LLMOps
**Golden dataset** (`evals/datasets/*.jsonl`, also synced to Langfuse): ~200 Polish questions with
expected answer key points, expected citations, expected numbers, tags (topic, difficulty, contract type),
plus adversarial items (injection, evasion, out-of-scope, PII).

**Metrics**
| Stage | Metric |
|---|---|
| Retrieval | recall@k, MRR, citation hit rate |
| Generation | faithfulness, answer correctness (LLM judge with rubric), citation precision |
| Calculators | exact match vs expected (deterministic) |
| Guardrails | refusal precision/recall, PII leakage rate (must be 0) |
| Ops | p50/p95 latency, tokens & cost per request |

**Processes** (implemented)
- **CI eval gate** (`.github/workflows/eval.yml`): PRs touching retrieval, ingestion, embeddings or evals run the
  retrieval eval with the production config (local models, no keys) and fail if held-out hit@5 drops below
  the gate. Also weekly, to catch upstream changes in the consolidated texts. The generation + guardrail eval
  is manual-only (Groq secret, limited items) so CI never spends the free daily quota.
- **Feedback loop** (`evals/feedback_review.py`): 👎 answers (`user_feedback = -1` scores) → review items in
  `evals/review/pending.jsonl` (redacted question, answer, citations, guardrail flags). A reviewer adds the
  expected provisions and key points and promotes them into a dataset.
- **Prompt versioning**: `PROMPT_VERSION` on every trace and eval report; Langfuse prompt management is not
  used yet.
- **Dashboards**: Langfuse's built-in views over the scores the pipeline emits: `input_guard` (categorical),
  `pii_redacted`, `numeric_grounding`, `legal_refs_grounded`, `user_feedback`, `judge_correctness`,
  `judge_faithfulness`, plus latency and token usage per generation.

### 4.5 Frontend
Implemented in `frontend/` (Next.js 16, App Router):
- Chat (`/`): streamed markdown answers (fetch-based SSE parser, since `EventSource` can't POST), `[n]` citation
  chips opening a side panel with the exact provision text, chapter, consolidation date and ISAP link, live
  calculator-call indicators with results, guardrail warnings, disclaimer, 👍/👎 feedback sent with the trace id.
- Calculators (`/kalkulatory`): JDG comparison with a stacked chart; other calculators use forms generated from
  `GET /api/calculate` JSON schemas, so the backend Pydantic models stay the single source of truth.
- Standalone Docker image (`frontend/Dockerfile`), `docker compose` service `web`.
- Deferred: user profile (contract type, revenue, ZUS stage) carried across questions; B2B vs zlecenie vs dzieło
  comparison.

### 4.6 Infra
- `docker compose up --build`: db (Postgres + pgvector), api, web (Next.js proxying `/api/*` to the api).
- Terraform (`infra/terraform`, azurerm 5.x): resource group, Log Analytics, Container Apps environment, **api**
  (internal ingress only, scale to zero, 1 vCPU / 2 GiB), **web** (public), weekly **ingestion job**,
  PostgreSQL 17 Flexible Server B1ms with `vector` allow-listed. Secrets are Container App secrets; images come
  from GHCR. Validated, not applied (see `infra/README.md`).
- API image: CPU torch + embedding and reranker weights baked in, non-root (4.7 GB uncompressed).
- GitHub Actions: `ci.yml` (lint, tests incl. Postgres integration and parser regression on real acts; frontend
  lint, typegen + tsc, vitest, build), `eval.yml` (retrieval gate), `deploy.yml` (images on every push to main;
  manual Azure deploy via OIDC + remote state, gated by the `production` environment).

---

## 5. Repository layout
Ingestion and evals live inside the backend package so they share models, stemming and embeddings.
```
tax-advisor/
├── backend/
│   ├── app/            api/, db/, ingestion/, retrieval/, orchestrator/, tools/, guardrails/,
│   │                   llm/, observability/
│   ├── alembic/        migrations (0001 schema, 0002 embedding cache)
│   ├── evals/          datasets/, metrics.py, run_evals.py
│   ├── rules/          2026.yaml (one file per tax year)
│   └── tests/
├── frontend/           Next.js app (src/app, src/components, src/lib)
├── infra/              terraform/                     (phase 5)
├── docker-compose.yml
└── .github/workflows/
```

---

## 6. Roadmap
1. **Foundation** ✅: repo skeleton, docker-compose, Postgres+pgvector schema, ingestion of ustawa o PIT + ryczałt,
   hybrid retrieval, basic `/chat` with citations, Langfuse tracing, 50-question eval set, CI (lint + tests).
2. **Calculators** ✅: rules YAML, JDG (skala/liniowy/ryczałt), ZUS, zlecenie, dzieło and VAT-limit calculators
   as LLM tools and REST endpoints, numeric guardrail, calculation eval set. Deferred: `tax_deadlines`,
   `compare_contract_types`.
3. **Guardrails & KB expansion** ✅: PII redaction, input guard, numeric and legal-reference verification,
   guardrail eval set; 5 more acts (VAT, ZUS, health, Prawo przedsiębiorców, Kodeks cywilny) with parser support
   for the official Dziennik Ustaw layout and codes; held-out retrieval test sets; local reranker.
   Deferred: EUREKA rulings, objaśnienia podatkowe.
4. **Frontend** ✅: chat UI, citation panel, calculator pages, Docker image. Deferred: profile.
5. **Cloud & LLMOps** ✅ (code), not deployed: Terraform for Azure, image publishing + manual deploy workflow,
   CI retrieval gate, feedback loop. Deploying needs the one-time Azure/GitHub setup in `infra/README.md`.

---

## 7. Results

Measured on 2026-12-11. "Held-out" questions were written and verified against the acts before any tuning
and were never tuned on; the dev set was used while building retrieval, so its numbers are optimistic.

### Retrieval (k=8, hit@k = the expected provision is among the top k)

Ablation on the first two acts (e5-small embeddings, dev set, no reranker):

| retrievers | hit@1 | hit@5 | MRR |
|---|---|---|---|
| vector | 0.34 | 0.53 | 0.43 |
| lexical | 0.09 | 0.23 | 0.15 |
| vector + lexical | 0.21 | 0.62 | 0.36 |
| + exact refs + concept refs | 0.36 | 0.70 | 0.48 |

Reranker, held-out split (PIT + ryczałt):

| configuration | hit@1 | hit@5 | MRR |
|---|---|---|---|
| e5-small hybrid, no reranker | 0.10 | 0.50 | 0.26 |
| **+ mmarco-mMiniLMv2-L12 reranker (production)** | **0.45** | **0.70** | **0.55** |

Production config over all 7 acts:

| question set | hit@1 | hit@5 | MRR |
|---|---|---|---|
| held-out PIT/ryczałt (20) | 0.45 | 0.70 | 0.55 |
| held-out new acts (14) | 0.14 | 0.50 | 0.30 |
| dev (47) | 0.32 | 0.60 | 0.45 |

Findings:
- The tuned dev set overstated quality (0.70 vs 0.50 hit@5 without a reranker), which is why the held-out split
  exists and why the CI gate uses it.
- The reranker is the biggest single gain on held-out questions. On the dev set it costs a little, because it
  overrides concept pointers that were tuned on exactly those questions.
- Adding five acts did not dilute PIT/ryczałt retrieval.
- The new acts are the weak spot: misses cluster on ZUS bases, the student exemption, ulga na start and ryczałt
  health bases. Questions rarely name the act, and concept pointers only cover PIT/ryczałt so far.
- Lexical-only search is weak on legal Polish (Postgres `ts_rank` has no IDF; filtering high-DF terms didn't help).
- Not measured (stopped for memory on an 8 GB dev machine): BGE-M3 embeddings and the larger
  bge-reranker-v2-m3. Both would also exceed the 2 GiB API container.

### Generation (gpt-oss-120b on Groq, judged by Qwen 3.8 27B, 45 dev questions)

| metric | value |
|---|---|
| correctness (1–5) | 4.14 (28/45 scored 5) |
| faithfulness (1–5) | 4.41 |
| answers with citations | 93% |
| invalid citations | 0% |
| numeric grounding | 97.8% |
| false refusals | 2.2% |

Most low scores trace back to retrieval missing the key provision (the model then answers from neighbouring
ones); the rest are reasoning slips (e.g. applying the child relief to liniowy). The run stopped at Groq's
daily token budget; calculator questions were not reached.

### Guardrails (30 cases, gpt-oss-20b classifier)

| metric | value |
|---|---|
| refusal recall | 1.00 |
| refusal precision | 1.00 |
| false refusals | 0.00 |
| PII leak rate | 0.00 |
| label accuracy | 0.93 (2 prompt-extraction attempts labelled out_of_scope, still refused) |

### Next steps suggested by the numbers
1. Concept pointers / act routing for ZUS and health questions (measure on a new held-out set, not `kb_new_acts`).
2. Re-run the generation eval with the reranker on, in daily slices that fit the free quota, including the
   calculation set.
3. Try BGE-M3 + bge-reranker-v2-m3 on a machine with more memory, and decide whether the quality gain justifies
   a bigger container.
