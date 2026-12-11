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
| Main LLM | Google **Gemini Flash** (free tier via AI Studio) | free; good Polish |
| Fast/guardrail LLM | **Groq** free tier (open-weight Llama/Qwen) or GitHub Models | free, low latency |
| Eval judge | a *different* model family than the generator | reduces self-preference bias |
| Embeddings | Gemini embedding API (free tier); local alternative: sentence-transformers (`multilingual-e5-small` baseline, BGE-M3 for quality) | multilingual; local = free, deterministic, CI-friendly |
| Reranker | Cohere multilingual rerank (free trial key) ; fallback: local `bge-reranker-v2-m3` | — |
| Database | **PostgreSQL 16 + pgvector** (HNSW) + full-text search | one DB for vectors, BM25-ish, app data |
| Polish lexical search | stem in Python with Stempel (`pystempel`, polimorf model) → `tsvector` with `simple` config | managed Postgres can't load custom ispell dictionaries |
| Observability | **Langfuse Cloud** (free Hobby tier, EU region) | traces, prompt versions, datasets, scores |
| Evaluation | `pytest` + custom metrics + Langfuse datasets (Ragas metrics optional) | — |
| Frontend | Next.js (App Router) + TypeScript + Tailwind + shadcn/ui, Recharts | — |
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
**Input**
- PII detection & redaction (PESEL with checksum, NIP, IBAN, e-mail, phone) — regex + validators.
- Scope classifier (in-scope tax / out-of-scope / evasion attempt / chit-chat) — fast LLM.
- Prompt-injection detection on user input *and* on retrieved documents.

**Output**
- **Citation verification:** every `art./ust./pkt` cited must match a retrieved chunk.
- **Numeric grounding:** every amount/percentage must appear in a tool result or a retrieved chunk.
- **Faithfulness check** (LLM judge, sampled or on low-confidence answers) → fallback to an
  "uncertain + consult a doradca podatkowy / interpretacja indywidualna" answer.
- Mandatory disclaimer; refusal templates in Polish.

All guardrail decisions are logged as Langfuse scores.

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

**Processes**
- CI gate: PRs touching `prompts/`, `retrieval/`, `rules/` run the eval suite; regression beyond threshold fails the build.
- Prompts versioned in Langfuse; experiment runs compared side by side.
- Production 👎 feedback → trace review → new dataset items.

### 4.5 Frontend
- Polish UI. Chat with streaming, inline citation chips → side panel with the exact legal text + link to ISAP/EUREKA.
- Profile form (contract type, PKD/activity, revenue, costs, VAT status, ZUS stage, age/student, tax year).
- Calculator pages with comparison charts (JDG forms; B2B vs zlecenie vs dzieło).
- Feedback buttons wired to Langfuse trace IDs.

### 4.6 Infra
- `docker-compose` for local dev (Postgres+pgvector, API, web).
- Terraform: resource group, Container Apps env + API app + ingestion job, Postgres Flexible Server,
  Key Vault, Static Web App, Log Analytics.
- GitHub Actions: lint/type-check → unit tests → evals (on relevant PRs) → build & push to GHCR → deploy.

---

## 5. Repository layout
Ingestion and evals live inside the backend package so they share models, stemming and embeddings.
```
tax-advisor/
├── backend/
│   ├── app/            api/, db/, ingestion/, retrieval/, orchestrator/, llm/, observability/
│   │                   (+ guardrails/, tools/ in phases 2–3)
│   ├── alembic/        migrations
│   ├── evals/          datasets/, metrics.py, run_evals.py
│   ├── rules/          2025.yaml, 2026.yaml          (phase 2)
│   └── tests/
├── frontend/           Next.js app                    (phase 4)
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
3. **Guardrails & KB expansion** — PII, scope, injection, citation verification; VAT, ZUS, Kodeks cywilny, EUREKA, objaśnienia.
4. **Frontend** — chat UI, citation panel, profile, calculator pages.
5. **Cloud & LLMOps** — Terraform on Azure, CI eval gate, feedback loop, dashboards, README with eval results.
