# Review notes

Things that should be changed, collected while walking through the code. No code has been changed.

## Ingestion

### 1. Re-saving an existing document will likely crash (not reproduced)
- Where: `backend/app/ingestion/run.py`, `upsert_document` (`doc.chunks = [...]`).
- Problem: for an existing document, `doc.chunks` is replaced without being loaded first. In async SQLAlchemy
  this usually raises `MissingGreenlet`.
- When: the act's date is unchanged but the chunks or the embedding model differ (e.g. after a chunker change).
- Change: load the chunks together with the document, or delete the old chunks explicitly. First reproduce it
  with an integration test; the current one only covers saving a new document.

### 2. Act names are lowercased in chunk headers (cosmetic, confirmed)
- Where: `backend/app/ingestion/run.py`, `build_chunks` (`short_name.capitalize()`).
- Problem: produces "Ustawa o pit" and "Ustawa o vat", which go into embeddings and keyword search.
- Change: uppercase only the first letter. This changes chunk hashes, so chunks get re-embedded; fix item 1 first.

## Retrieval

### 3. An act hint can exclude the act that holds the answer (confirmed)
- Where: `backend/app/retrieval/query.py`, `_ACT_HINTS`.
- Problem: "ryczał" restricts search to the ryczałt act. "Jak liczona jest składka zdrowotna na ryczałcie?"
  (`k12` in `kb_new_acts.jsonl`) expects the health act, which is therefore not searched.
- Change: do not let a topic word such as "ryczałt" exclude other acts; restrict only on explicit act names.
- Measure on new questions. Tuning against `k12` would spoil it as a held-out question.

### 4. Glossary key "it " matches inside other words (confirmed)
- Where: `backend/app/retrieval/query.py`, `GLOSSARY`.
- Problem: "limit " contains "it ", so VAT limit questions get "usługi związane z oprogramowaniem PKWiU 62.01"
  added to the keyword search.
- Change: match this key as a whole word.

### 5. Comment points to a test file that does not exist (confirmed)
- Where: `backend/app/retrieval/query.py`, comment above `CONCEPT_REFS`.
- Problem: it names `tests/test_concepts.py`. The table is referenced in `tests/test_real_acts.py`.
- Change: correct the file name.

## Orchestrator

### 6. Follow-up questions are searched without their context (confirmed in code, effect not measured)
- Where: `backend/app/orchestrator/chat.py`, `answer_stream` (`retrieve(session, question)`).
- Problem: history reaches the LLM but not retrieval. A follow-up such as "a na liniowym?" is searched on those
  words alone.
- Change: before retrieval, rewrite a follow-up into a standalone question using the history (or include the
  previous question in the search). Add multi-turn cases to the evals to measure it.

## Calculators

### 7. A student under 26 is taxed unless a second flag is also set (confirmed)
- Where: `backend/app/tools/contracts.py`, `ZlecenieInput` / `calc_umowa_zlecenie`.
- Problem: `student_under_26` does not imply `age_under_26`. For 4000 zł with only the student flag, PIT is 384 zł;
  with both flags it is 0 zł.
- Change: treat `student_under_26` as implying `age_under_26`, and add a test.

### 8. Eligibility limits are in the rules file but not checked (confirmed)
- Where: `backend/rules/2026.yaml`; `backend/app/tools/zus.py`, `jdg.py`.
- Problem: `small_zus_plus.max_prior_revenue` and `ryczalt.revenue_limit_eur` are never read, so Mały ZUS Plus and
  ryczałt are calculated for people above the limits.
- Change: check the limits (needs a prior-year revenue input, and an EUR rate for the ryczałt limit), or state in
  the result that eligibility was not checked.

## Guardrails

### 9. The numeric check accepts a number found anywhere, whatever it means (confirmed)
- Where: `backend/app/guardrails/numbers.py`, `allowed_values` / `check_numbers`.
- Problem: "podatek wyniesie 240 000 zł" passes because 240000 was the revenue in the question. "Stawka to 19%"
  passes because a source has item "19)".
- Change: compare amounts and percentages only with numbers of the same kind (and ignore list numbering), or
  describe the check as catching invented numbers only, not misused ones.

### 10. "ryczałt" after an article reference causes a false warning (confirmed)
- Where: `backend/app/retrieval/query.py`, `extract_refs`, used by `guardrails/legal_refs.py`.
- Problem: "art. 81 ust. 2 składka na ryczałcie ..." is bound to the ryczałt act and reported as unverified even
  when the health act's art. 81 ust. 2 was retrieved.
- Change: bind a reference to an act only on an explicit act name (same root cause as item 3).

### 11. The input guard sees no conversation history (confirmed in code, effect not measured)
- Where: `backend/app/orchestrator/chat.py` (`classify(question)`).
- Problem: a short follow-up may be refused as off-topic or small talk. History sent by the client is not checked
  for injection either.
- Change: give the classifier recent turns as context, and run the injection heuristic over the history.

### 12. Names and addresses are not redacted (confirmed)
- Where: `backend/app/guardrails/pii.py`.
- Problem: only identifiers, e-mails and phone numbers are removed; a name and street address reach the LLM.
- Change: tell users not to enter them (UI and docs), or add name and address detection.

## API and database

### 13. No authentication or rate limiting (confirmed in application code)
- Where: `backend/app/api/routes.py`, `frontend/src/app/api/[...path]/route.ts`.
- Problem: once the web app is public, anyone can call `/api/chat` through its proxy and use up the daily LLM
  quota. `/api/feedback` also accepts any trace id.
- Change: add per-client rate limits (at least on chat and feedback) before deploying.

### 14. Readiness check passes on an empty database (confirmed in code)
- Where: `backend/app/api/routes.py`, `ready`.
- Problem: `/health/ready` returns "ok" with 0 chunks, when the app cannot answer anything.
- Change: report not ready when there are no chunks.

## Evals and tests

### 15. The CI retrieval gate skips act-hint routing and the five newer acts (confirmed in code)
- Where: `.github/workflows/eval.yml` (`--acts pit,ryczalt`), `backend/app/retrieval/search.py`, `retrieve`.
- Problem: a given `acts` list replaces the acts detected from the question, so the gate does not test the path
  production uses (see item 3). `kb_new_acts.jsonl` is not gated at all.
- Change: add a gated run over all seven acts without `--acts`, with its own threshold.

### 16. The judge does not see calculator results or full sources (confirmed in code, effect not measured)
- Where: `backend/evals/run_evals.py`, `JUDGE_PROMPT` / `_eval_item`.
- Problem: the judge gets the first 600 characters of each source and no tool results, so correct claims can be
  scored as unfaithful, and calculator figures cannot be checked.
- Change: pass the full source text and the tool results to the judge.

## Frontend

### 17. "[kalkulator]" always opens the last calculator result (confirmed in code)
- Where: `frontend/src/components/Chat.tsx`, `onCalc` (`tool_calls.at(-1)`).
- Problem: with two or more calculator calls, a marker next to the first figure opens the second result.
- Change: number the markers like sources (`[kalkulator 1]`), or show all results from that answer.

### 18. A stopped or cut-off answer has no disclaimer or warnings (confirmed in code)
- Where: `frontend/src/components/Chat.tsx`.
- Problem: both come with the `done` event. After "Stop" or a dropped stream, the partial answer stays on screen
  with neither, and it was never checked.
- Change: always show the disclaimer, and mark answers without `done` as incomplete and unchecked.

## Infrastructure and CI/CD

### 19. A manual deploy of an infra-only commit points to images that do not exist (confirmed from the workflow)
- Where: `.github/workflows/deploy.yml`.
- Problem: images are built only when `backend/**`, `frontend/**` or the workflow changes, but the deploy defaults
  to the current commit SHA. After an infra-only commit (such as `65149a5`) that tag was never built.
- Change: default to the latest built tag, or also build images on `infra/**` changes.

### 20. Images are published without waiting for CI (confirmed from the workflows)
- Where: `.github/workflows/deploy.yml`, `ci.yml`.
- Problem: the two run independently on a push to `main`, so images from a failing commit can be deployed.
- Change: build images only after CI succeeds.

### 21. Wide access by default (confirmed from the code and setup guide)
- Where: `infra/terraform/main.tf` (firewall rule `0.0.0.0`), `infra/README.md` (role assignment).
- Problem: the database accepts connections from any Azure customer's resources, protected by password only. The
  deploy identity is Contributor on the whole subscription.
- Change: use private networking for the database (check the cost), and limit the role to the app's resource group
  (which then has to be created beforehand).

### 22. Docs say Azure was never applied, but the last commits describe applying it (confirmed)
- Where: `README.md`, `ARCHITECTURE.md`, commits `9fc9297` and `65149a5`.
- Change: update the deployment status.
