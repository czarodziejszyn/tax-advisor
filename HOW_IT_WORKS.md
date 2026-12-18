# How it works

A step-by-step description of the whole process, from a law PDF to an answer on screen. For setup see
[README.md](README.md), for design decisions and measured results see [ARCHITECTURE.md](ARCHITECTURE.md), and for
known problems see [REVIEW_NOTES.md](REVIEW_NOTES.md) (referred to below as "note N").

## 1. The idea

The app answers Polish tax questions for sole proprietors (JDG), B2B freelancers and people on *umowa zlecenie* or
*umowa o dzieło*. A language model alone tends to invent provisions and miscalculate, so:

- the text of the law is searched first and given to the model (retrieval-augmented generation, RAG);
- amounts are computed by Python calculators that the model calls;
- the finished answer is checked, and unsupported claims get a warning.

There are two processes. **Ingestion** runs ahead of time and builds the knowledge base. **Answering** runs for each
question. No model is trained: all models are used as they are.

```
Ingestion:  Sejm API ─► PDF ─► lines ─► articles ─► chunks ─► embeddings + keywords ─► Postgres

Answering:  browser ─► Next.js ─► FastAPI ─► redact ─► guard ─► retrieve ─► LLM ⇄ calculators ─► checks ─► browser
```

## 2. Terms

| Term | Meaning |
|---|---|
| ustęp (ust.), punkt (pkt), § | subsection, item, paragraph (in the Civil Code) |
| ZUS, składka zdrowotna | social insurance, health contribution |
| skala, liniowy, ryczałt | progressive 12/32% tax, flat 19% tax, lump-sum tax on revenue |
| ISAP | the official online database of Polish law |
| chunk | a small piece of law text that can be searched and cited |
| embedding | a list of numbers representing the meaning of a text |
| reranker (cross-encoder) | a model that reads a question and a chunk together and scores how well they match |

## 3. Ingestion: building the knowledge base

Command: `uv run python -m app.ingestion.run` (code in `backend/app/ingestion/`).

**3.1 Download** (`sources.py`). Seven acts are listed in code: PIT, ryczałt, VAT, social insurance, health
services, Prawo przedsiębiorców and the Civil Code. The consolidated PDF comes from the Sejm API and is cached in
`backend/data/raw/`. `--refresh` downloads it again.

**3.2 Extract lines** (`pdf.py`). Using font size and position, headers, footers, the sidebar and footnotes are
removed. Superscript article numbers (`627¹`) and table rows are kept. The date the text was prepared is read too.

**3.3 Parse structure** (`structure.py`). Regular expressions and indentation rebuild chapter → article → ustęp/§
→ punkt. Where a pending amendment is marked `[current]<future>`, only the current wording is kept.

**3.4 Chunk** (`chunker.py`). One chunk per ustęp. A long one (over about 450 tokens) is split per punkt, each
repeating the introduction. Repealed units are skipped. The result is about 10,900 chunks. Each has a citation label
(`art. 30c ust. 1 ustawy o PIT`), the law text, and a search version with a header naming the act and chapter.

**3.5 Embed and save** (`run.py`). Each chunk gets an embedding and a list of Polish word stems. Embeddings are
cached batch by batch, so a run stopped by an API quota resumes, and unchanged text is not embedded again. A version
with a newer date closes the old one by setting `valid_to`. (Re-saving a changed act with the same date has a
suspected crash, note 1.)

## 4. Answering a question

The example used below is one of the buttons on the chat page:

> Jestem programistą na B2B, 240 tys. zł przychodu i 20 tys. zł kosztów. Liniowy czy ryczałt 12%?
> (I'm a B2B programmer with 240k zł revenue and 20k zł costs. Flat tax or 12% lump sum?)

The retrieval analysis and calculator figures below come from running that code. The model's part is illustrative,
because no LLM was called to write this document.

### 4.1 From browser to backend

The chat page (`frontend/src/components/Chat.tsx`) sends the question and the last 6 messages to `/api/chat` on the
Next.js server, which forwards it to FastAPI (`backend/app/api/routes.py`). The request is validated (question of
3 to 2000 characters). The reply is a stream of Server-Sent Events.

The orchestrator, `backend/app/orchestrator/chat.py`, then runs the steps below in order.

### 4.2 Remove personal data

`guardrails/pii.py` replaces PESEL, NIP, account and ID card numbers, e-mails and phone numbers with tags such as
`[PESEL]`, in the question and the history. Names and addresses are not removed (note 12).

*Example: nothing to remove.*

### 4.3 Decide whether to answer

`guardrails/input_guard.py` first looks for prompt-injection phrases. A small LLM then labels the question
`in_scope`, `out_of_scope`, `evasion`, `injection` or `chit_chat`. Anything but `in_scope` gets a fixed reply and the
process ends. If the classifier fails, the question is let through. It sees only the latest message (note 11).

*Example: no injection phrase; the classifier should label it `in_scope`.*

### 4.4 Analyze the question

`retrieval/query.py`, plain string matching:

| Found in the example | Result |
|---|---|
| the word "ryczałt" | search is limited to the ryczałt act |
| explicit article references | none |
| concept pointers | PIT art. 30c ust. 1, PIT art. 9a ust. 2, ryczałt art. 12 ust. 1 pkt 2b |
| glossary (added to the keyword search) | "podatek liniowy 19 % art. 30c", "pozarolnicza działalność gospodarcza", "usługi związane z oprogramowaniem PKWiU 62.01" |

This example shows note 3: the question compares two taxes, but "ryczałt" removes the PIT act from the two general
searches. PIT provisions about the flat tax can still arrive through the concept pointers, which are not limited.

### 4.5 Search

`retrieval/search.py` runs up to four searches:

1. **vector**: closest embeddings (meaning), 30 results;
2. **lexical**: shared word stems, 30 results;
3. **exact_ref**: articles cited in the question (none here);
4. **concept_ref**: the pointers above.

They are merged by Reciprocal Rank Fusion: each search gives a chunk `weight / (60 + rank)` and the values are
added. Exact references weigh 2, the others 1. The top 30 are re-sorted by the reranker, and **8 chunks** remain.
They are sent to the browser immediately as the `sources` event.

### 4.6 Write the answer

`orchestrator/prompts.py` builds the request: a system prompt (use only the sources and calculators, cite as `[n]`,
never calculate, ask when facts are missing), up to 6 earlier messages, the 8 numbered chunks and the question.
`llm/client.py` sends it through LiteLLM, which supports several providers, and retries temporary errors.

The model sees the calculator descriptions (`tools/registry.py`) and, for this question, should ask for:

```
compare_jdg_tax_forms(revenue=240000, costs=20000, ryczalt_rate=0.12)
```

### 4.7 Calculate

`tools/jdg.py` reads rates from `backend/rules/2026.yaml`, where each value has a legal source. Unstated inputs take
defaults: full ZUS and voluntary sickness insurance. Yearly result, in zł:

| | skala | liniowy | ryczałt 12% |
|---|---|---|---|
| social contributions | 23,121.12 | 23,121.12 | 23,121.12 |
| health contribution | 17,719.10 | 9,647.07 | 9,966.96 |
| income tax | 35,401 | 35,574 | 25,427 |
| **take-home** | 143,758.78 | 151,657.81 | **161,484.92** |
| less than the best | 17,726.14 | 9,827.11 | 0 |

The result also lists the assumptions, the parameters used and their sources. It goes back to the model, which
writes the answer. The model may call tools for up to 3 rounds. Text streams to the browser as `token` events.

Other calculators: ZUS contributions, umowa zlecenie, umowa o dzieło, VAT exemption limit. Their limits are in
notes 7 and 8.

### 4.8 Check the answer

- **Citations**: each `[n]` is matched to the 8 chunks. Numbers that match none are recorded, without a warning.
- **Numbers** (`guardrails/numbers.py`): each zł amount and percentage must appear in the question, a chunk or a
  calculator result. This catches invented numbers, not misused ones (note 9).
- **Articles** (`guardrails/legal_refs.py`): each `art./ust./pkt` must match a chunk, a calculator source or the
  question.

A failed number or article check adds a warning. The text has already been shown, so nothing is blocked or rewritten.

### 4.9 Show the result

The `done` event carries the answer, sources, tool calls, warnings, disclaimer and trace id. The page turns `[n]`
into buttons that open the provision's text with an ISAP link, and `[kalkulator]` into the calculator result
(note 17). 👍/👎 is sent to `/api/feedback`.

## 5. What is stored

Postgres with pgvector holds three tables: `documents` (one version of one act), `chunks` (text, label, embedding,
stems) and `embedding_cache`. Conversations are not stored; they live in the browser until the page is reloaded.
If Langfuse keys are set, each question is recorded there as a trace with its steps, check results and feedback.
Without keys, tracing does nothing and feedback is discarded.

## 6. The calculators page

`/kalkulatory` uses the same calculators without any LLM. The JDG comparison has its own form and chart; the other
forms are generated from the backend's input definitions (`GET /api/calculate`).

## 7. Measuring quality

- **Tests** (`backend/tests/`, `frontend/src/lib/lib.test.ts`): unit tests, parser checks on the real PDFs, database
  tests.
- **Evals** (`backend/evals/`): question sets with expected provisions and key points. `run_evals.py` measures
  retrieval (is the right provision in the top 5?), the input guard and redaction (`--guardrails`), and answers
  scored by a second LLM (`--generate`). Some questions are held out and never used for tuning.
- **Feedback** (`feedback_review.py`): 👎 answers become candidate eval questions.

Limits of the current measurements are in notes 15 and 16.

## 8. Build and deployment

| Workflow | When | Does |
|---|---|---|
| `ci.yml` | pull requests, pushes to `main` | lint, tests, frontend build |
| `eval.yml` | retrieval-related pull requests, weekly, manual | fails if held-out hit@5 is below 0.65 |
| `deploy.yml` | pushes to `main` | builds and publishes the API and web images |
| `deploy.yml` | manual | applies Terraform to Azure and checks the site |

On Azure (`infra/terraform/`), a public web container forwards to a private API container, backed by PostgreSQL. A
weekly job re-downloads the laws and updates the knowledge base. Setup is in [infra/README.md](infra/README.md);
problems are in notes 19 to 22.

Locally, `docker compose up --build` starts the database, API and web app. The database still has to be filled by
running ingestion.
