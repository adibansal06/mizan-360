# Architecture Decision Records

Format: **Context · Decision · Alternatives · Consequences.** Full reasoning is in `docs/ARCHITECTURE.md` (Technical Design v0.4.1). Status values: Accepted · Superseded · Proposed.

---

### ADR-001 · Modular monolith: one image, `api` + `worker` processes — Accepted (23 Dec 2026)
- **Context:** one developer, 10 days; long-running document and AI work must not block requests.
- **Decision:** one FastAPI codebase with internal modules; the same Docker image runs an API process and a worker process.
- **Alternatives:** microservices (operational overhead, no benefit at this scale); a single process with background tasks (work lost on restart).
- **Consequences:** simple deployment and debugging; module boundaries enforced by code structure, not the network.

### ADR-002 · Minimal PostgreSQL job queue — Accepted
- **Context:** need retries, idempotency and crash recovery without a broker.
- **Decision:** one `jobs` table; claim with `FOR UPDATE SKIP LOCKED`; a job whose lock has expired is claimable again; exponential backoff; terminal `failed`; unique idempotency key; follow-up jobs enqueued in the same transaction as results.
- **Alternatives:** SQS + outbox, Celery + Redis, Procrastinate, FastAPI BackgroundTasks.
- **Consequences:** about 100 lines, transactional with business data; no priorities or scheduler. At-least-once processing, so handlers must be idempotent.
- **Changes (24 Dec 2026, built):** a job whose worker dies on its final attempt becomes `failed` instead of being claimed again; UUID ids, claimed by `run_after, created_at, id`; a late worker can't change a job it no longer holds; unclassified errors fail immediately; `last_error` never holds an exception's own text. Details in ARCHITECTURE §2.2.

### ADR-003 · PostgreSQL + pgvector hybrid retrieval — Accepted
- **Context:** investigation needs semantic retrieval over policies and documents plus exact identifier lookup.
- **Decision:** structure-aware, page-bounded chunks; embeddings behind an adapter at a fixed 1024 dimensions (768 until 27 Dec 2026, see below); three paths (identifier, `tsvector`, pgvector cosine) fused with RRF; filters in SQL; exact scan before any ANN index.
- **Alternatives:** keyword-only, vector-only, Pinecone/Chroma, LangChain/LlamaIndex.
- **Consequences:** one database; retrieval eval (lexical vs vector vs hybrid) justifies the choice with numbers.
- **Changed, 27 Dec 2026 (owner): 768 → 1024 dimensions.** We want one size that every provider we might use can give. On the providers' pages that day: Google `gemini-embedding-2` takes any size from 128 to 3072 (it recommends 768, 1536 or 3072); Voyage 4 offers 256, 512, 1024 and 2048; Amazon Titan Text Embeddings V2 offers 256, 512 and 1024; Cohere Embed v4 offers 256, 512, 1024 and 1536. So 1024 fits all four, and 768 fits only Google. No table exists yet, so nothing is migrated. The provider is still not chosen (ADR-006).

### ADR-004 · Deterministic reconciliation as a pure function — Accepted
- **Context:** financial outcomes must be correct, explainable and reproducible.
- **Decision:** `reconcile(snapshot, config)` with no DB or clock inside; `Decimal` money; versioned immutable rule configs; mode chosen per PO line (goods → three-way, services → two-way); missing GRN → `INCOMPLETE`; cumulative quantities; per-PO advisory lock; immutable, replayable runs.
- **Alternatives:** LLM-judged matching (rejected); a rules engine library (unnecessary).
- **Consequences:** exhaustive unit and property tests; historical results replayable from stored snapshots.

### ADR-005 · LLM extraction with field-level provenance and Tesseract text layer — Accepted
- **Context:** documents vary in layout; values must be traceable and never invented.
- **Decision:** schema-validated LLM extraction (amounts as strings → `Decimal` in code), each field with page + evidence quote; evidence verified against the PyMuPDF/Tesseract text layer; confidence derived from verification and validators, never self-reported; critical fields must be trusted before reconciliation.
- **Alternatives:** template/regex extraction; Textract/Azure document AI; OCR-only.
- **Consequences:** Tesseract adds ~30 MB and CPU per scanned page; poor scans go to human review.
- **Licence note, 26 Dec 2026 (owner):** PyMuPDF is now part of the running app. It is licensed under the AGPL or commercially. That is accepted while this repository is public. It must be decided again before any closed-source use: buy a licence, or replace the library.
- **Added, 26 Dec 2026:** PyMuPDF always runs in a separate process with a time limit and at most 512 MB of memory (`mizan/pdf.py`), one at a time in the API. It holds up all other Python threads while it works and isn't safe to use from several threads, and a hostile file could crash or hang it.
- **Added, 28 Dec 2026: scans and photos (Day 4).**
  - Tesseract is the one built into PyMuPDF. The only new file is `eng.traineddata` (`tessdata_fast`, Apache 2.0, 4 MB), in `backend/src/mizan/tessdata/`. No new Python package.
  - **Two independent readings.** The AI gets only the picture of a scanned page, never the OCR text. In the owner's trial, OCR read `₹48,150.00` as `748,150.00`. An AI that copied from that text would have made the same mistake, and it would have counted as verified. Now a value is verified only if both read the same digits, under the same rules as for digital pages.
  - **Nothing is repaired:** not a rupee sign read as 7, and not `O` to `0`. Such a value is flagged and a person checks it, so scans need more checking than digital documents. That is intended.
  - **Letters aren't text.** OCR made about 700 characters of a page turned by 90 degrees, 82% of them letters or digits, and our check for digital pages accepted them. So the OCR text must also contain at least 8 different common words of business documents (`reads_like_a_document`). Readable test pages had 10 to 26, turned pages none, and a page of noise 4. A page that fails counts as unreadable and its OCR text isn't kept. Mizan doesn't turn pages itself (changed on 30 Dec, below).
  - The picture of a page without text is saved as a JPEG: with noise, a page has 1.3 MB instead of 4.8 MB.
  - A sentence about the scan goes into the question, not into the prompt's file, so the question about a digital document is unchanged and its stored answers still fit.
  - **Measured on 8 practice scans** (S01–S08, made from D01–D20, `gemini-3.5-flash-lite`, one run; `eval/results/extraction/practice-scans.json`). **Never Mizan's accuracy.** One, turned by 90 degrees, was refused as unreadable. On the other seven, 569 of 570 values were right, none was wrong, and one GSTIN was missed: the AI misread it, and it was flagged as invalid. All 45 rows were found. 50 right values were flagged; six of the seven documents need a person. **No wrong value was marked verified, critical or not.** 10 calls, of which 3 failed with a server error.
- **Added, 30 Dec 2026: turned pages (the owner's feedback, `docs/FEEDBACK.md`).** Only if OCR finds a page unclear, it is tried turned by 90, 180 and 270 degrees, in the same process and within the same 30 s. The try with the most common words counts, and only if it passes the unchanged check for a clear page. A clear page is still put through OCR once.
  - `document_pages.turned` keeps the turn; `image` and `words` are those of the turned page. The uploaded file never changes.
  - If time or memory runs out during the turns, what was seen until then counts. Otherwise a noisy page, refused as unclear before, would fail as "took too long".
  - The turned page is drawn anew before OCR. With only a note to turn it, PyMuPDF mixes up the order of the words, and S06 lying on its other side was refused. Pages that a scanner marked as turned are drawn anew too, so their text is now in the right order.
  - Practice scans with S06: 8 of 8 read, 610 of 611 values right, none wrong, 54 flagged, 53 of them right values (`eval/results/extraction/practice-scans-turned.json`; the seven stored answers of 28 Dec and one new call).

### ADR-006 · One LLM and one embedding provider behind adapters; chosen by spike — Accepted
- **Context:** provider not yet chosen; avoid building three integrations.
- **Decision:** `LLMProvider` and `EmbeddingProvider` protocols; one production implementation each, chosen after a throwaway spike measuring accuracy, cost and latency on dev data; replay/fake doubles for tests.
- **Consequences:** switching later = one class + tests. Spike results recorded as ADR-006a / ADR-006b.

### ADR-006a · Read documents with Google Gemini's free tier for now — Accepted (27 Dec 2026)
- **Context:** the owner can't make the international payment that the Anthropic API needs, so no document had been read by a real AI. Gemini has a free tier that needs no payment.
- **Decision:** `gemini-3.5-flash-lite` with `LLM_PROVIDER=gemini`, through a second adapter (`mizan/gemini.py`). The Anthropic adapter stays as it is. The planned comparison of two Anthropic models didn't happen.
- **Measured** on D01–D20 (56 synthetic documents, prompt v1, effort low, one run; `eval/results/extraction/gemini-flash-lite-d01-d20.json`). These are practice sets, **not Mizan's accuracy**. All are digital PDFs from three invoice layouts, one order layout and one receipt layout:
  - All 56 documents were read; none failed. 51 needed no check, and 5 need a person: 2 rightly (D07's date can be read two ways, D19 has no order number) and 3 without need (D03's invoice, and the orders of D05 and D16).
  - All 2373 printed values were right: none wrong, missed or invented, so none was wrong but marked verified. All 203 table rows were found.
  - Half of the documents took 5.3 s or less; the average was 5.4 s. All 56 calls worked the first time. Paid-tier estimate: $0.26. Actually paid: nothing.
- **First run, D01–D10** (29 documents; `gemini-flash-lite-d01-d10.json`, kept as it was): 27 read, 2 failed. D02's order and invoice (34 rows each) were longer than the room Mizan gave the answer, which was then raised. It also counted 9 right buyer names on orders as invented, because the answer files didn't list them; that is corrected. 7 of 38 calls failed with a server error, and trying again solved all of them.
- **Baseline v1, E01–E50** (27 Dec 2026; 138 documents, same model, prompt v1 (`extraction/v1-2bd693bf`), effort low; `eval/results/extraction/v1.json`). **One run on synthetic digital PDFs with no scans**, so it says nothing about real customers' documents. Only totals are kept, and nothing was changed because of them:
  - All 138 documents were read; none failed. 78 needed no check and **60 (43%) need a person**, against 5 of 56 on D01–D20. The totals don't say how many of the 60 rightly need one.
  - Of 5810 printed values, 5747 were right (98.9%), 37 wrong and 26 missed; none was invented. All 498 table rows were found, none extra.
  - **All 37 wrong values were marked verified.** All 37 are line descriptions, which aren't critical fields and which matching doesn't use. No amount, quantity, price, date or document number was wrong. The 26 missed values are 14 line numbers, 8 item codes and 4 supplier GSTINs.
  - **535 right values were flagged without need**, of 551 flagged. This is the main weakness: a person is asked far too often.
  - The one document uploaded under the wrong type was noticed, and no right type was questioned.
  - Half of the documents took 4.9 s or less; 95% took 9.0 s or less. 139 calls for 138 documents: one had to be asked twice. Paid-tier estimate: $0.63. Actually paid: nothing.
  - Improvements are looked for on D01–D20 only. E01–E50 stay unopened.
- **Answers vary between runs:** D03's invoice needed no check in the first run and was flagged in the second. The values were right both times.
- **Privacy limit:** on the free tier Google may use what is sent to improve its products, and people may read it. **Synthetic documents only.** A real customer's documents need a paid tier or another provider first. The upload page asks for made-up documents only.
- **Other limits:** 15 requests and 250,000 input tokens per minute, 500 requests per day (from the owner's Google page, 27 Dec), for the whole project and not per client. At the daily limit, documents fail with "couldn't read this automatically" until it resets at midnight Pacific time.
- **Switching back:** set `LLM_PROVIDER=anthropic`, `LLM_MODEL` to a Claude model and `ANTHROPIC_API_KEY`, then restart the worker. Run the extraction eval again before trusting the result.
  - **On Sonnet 5.6 the longest documents don't fit the $0.10 budget per document.** The room for an answer was raised on 27 Dec (18 tokens per word instead of 6). At Sonnet's price, one try on D02's order, invoice or receipt could cost $0.13 to $0.17, so they would end as `budget_exceeded` without a call. Look at the budget and the room again before switching to it. Haiku 5.5 fits.
- **Why right values were flagged** (28 Dec 2026, Day 4 part 4; no new prompt). D01–D20 have too few such flags to learn from, so six practice sets were added: H01–H06 (`eval/datasets/practice/`, 18 documents, every printed value typed by hand, 18 calls, tag `practice-h`). E01–E50 weren't opened, and weren't run until the checks were finished.

  | Cause | Needless flags | State |
  |---|---|---|
  | The item code stands under the description, so its place in the quote looked foreign | 12 (H01's order) | fixed |
  | The AI added a batch note to the description, so the row lost its only proof | 12 (H03's invoice) | fixed |
  | `₹` was misread in the quote of a total | 6 (orders of D05 and D16) | fixed |
  | The end of a wrapped description was stuck to the amount | 3 (D03's invoice) | fixed |
  | A PDF that prints the second line of a description after the numbers | none here; shown with a made-up page in a test | fixed |

  They had one thing in common: one difference in the quoted row flagged **every** number in it.
- **What proves a value now:** in a table, the page: the row's line, its item code or its whole printed description beside it, the column, and the column's heading. A misread word or sign in the quote is forgiven. Other digits, a minus, another currency or anything from another row is not. Outside the table only a misread rupee sign or a small difference in a word is forgiven. A description is verified only if it is the whole printed cell, otherwise it says "may be incomplete" or "also contains the item code". That never holds up a document.
- **Before and after**, by replay of the stored answers. H01–H04 were tuned on. H05–H06 were kept as a small exam and measured once, after the change. **All are practice sets, never Mizan's accuracy.**

  | | D01–D20 | H01–H04 | H05–H06 (exam) |
  |---|---|---|---|
  | Documents that need a person | 5 → 2 of 56 | 2 → 0 of 12 | 0 → 0 of 6 |
  | Right values flagged without need | 9 → 0 | 24 → 0 | 0 → 0 |
  | Wrong critical values marked verified | 0 → 0 | 1 → 1 | 1 → 1 |
  | Other wrong values marked verified | 0 → 0 | 8 → 0 | 18 → 4 |
  | Right descriptions that say "may be incomplete" | 0 of 202 | 0 of 27 | 0 of 10 |

  - The exam had no needless flag before either, so **it doesn't prove that people are asked less often**. It shows that the check of descriptions works on layouts it wasn't made for.
  - **Not fixed:** on H04's and H06's invoices only IGST is printed, and the AI also gave it as the total tax. The amount is right, but no such line is printed. The other 4 are two descriptions with a serial number in the same cell (H06), and the CGST and SGST rates, which are printed in the rows but not beside the totals (H05).
- **Safety:** `backend/tests/test_damage.py` damages every row of D01–D20 and H01–H04, written and counted before the change. Digits changed, numbers from another row, numbers that aren't printed, double rows and rows that don't exist: none passes. Known limits, old → new, D01–D20 and H01–H04: a wrong column in **every** row 2646 → 18 and 532 → 24, a wrong column in a one-row table 156 → 0 and 69 → 0, quantity and price swapped in a one-row table 48 → 48 and 12 → 12.
- **One limit grew on the exam:** counted once on H05–H06 after the change, a wrong column in every row fell from 332 to 60 in total, but rose from 15 to 30 on H05's invoice. There the row's "Total" with tax, read as another number in every row, passes. The old check let it pass too, but only when the quote left out the description; with the full quote it flagged every row there, right or wrong. Not changed, because H05–H06 aren't for tuning. **Accepted by the owner until Day 5**, when `LINE_ARITHMETIC` (quantity times price) must catch it.
- **Other known limits:** a subtotal given as the grand total, with the subtotal's own line as its quote, still passes (`TOTALS`, Day 5). 
- **Two more rules after the owner's review (28 Dec 2026).** The review exchanged all numbers of two rows, cut their descriptions to two words and used the other row's quote. The first check let 440 of 7840 such critical cells pass on D01–D20, and the version above 488. Now none passes, there or on H01–H04 (3584), with or without the item code. The needless flags stay at 0.
  - If the row's item code is printed on the page, but not on this line or in its description's cell, the numbers aren't proven.
  - A description that isn't the whole printed cell proves a row only if it fits one printed row.
- **E01–E50 with the new checks** (28 Dec 2026, one replay at `d398533`; `eval/results/extraction/v1-answers-new-checks.json`). **The AI's answers are the stored ones of baseline v1; only our checks changed,** so the values read are the same. Totals only, and nothing was changed because of them. Synthetic digital PDFs, no scans.

  | | Baseline v1 | New checks |
  |---|---|---|
  | Documents that need a person | 60 of 138 (43%) | 11 of 138 (8%) |
  | Right values flagged without need | 535 | 1 |
  | All flags | 551 | 17 |
  | Wrong critical values marked verified | 0 | 0 |
  | Other wrong values marked verified | 37 | 16 |

  - All 37 wrong values are still line descriptions; 16 of them are still marked verified. The totals don't say why. The other 16 flags are on values that weren't read or that can't be decided.
  - E01–E50 has now been used twice. The checks weren't made with it, but it must not be used to choose between versions.
- **Not known yet:** scans, real documents, and how much answers vary over several runs.

### ADR-006b · Embeddings with `gemini-embedding-2`, 1024 numbers — Accepted (owner, 29 Dec 2026)
- **Context:** the policy search needs embeddings, and the owner already has a Gemini key. No models were compared.
- **Decision:** `gemini-embedding-2` with 1024 dimensions and the same key as the reading AI, also when `LLM_PROVIDER=anthropic`. Only the policy documents are indexed. No re-ranker and no upload screen.
- **Checked on Google's page (29 Dec):** several plain texts in one call come back as one single embedding, so each text gets its own `Content`, and any other number of answers is refused. The model ignores `task_type`, so the task stands in the text: `task: search result | query: …` and `title: … | text: …`. Embeddings of another model can't be compared, so model, size and text format are stored with each one.
- **The api calls Google too.** It embeds a user's question while the user waits, so it gets `GEMINI_API_KEY` and the two budgets. It never gets the Anthropic key. Without a key, the search is by words only.
- **Measured:** the table in ARCHITECTURE F7. 27 questions about five synthetic documents: a small set. Meaning alone was as good as both ways together. The limits were chosen on the dev questions, and the 7 eval questions were run once.
- **Privacy limit:** as in ADR-006a, on the free tier Google may use what is sent. That now includes the questions that people type; the page says so.
- **Cost:** $0.20 for a million tokens on the paid tier (checked 29 Dec). All five documents cost less than $0.001. Nothing was paid.
- **Consequences:** another model, size or text format is a new `KIND`. Then load the documents again; until every section has its new embedding, the search is by words only. Run the retrieval eval again before trusting it, because the limits belong to this model.

### ADR-007 · Google OAuth with `drive.file` + `gmail.send`, Testing mode — Accepted (pending Day 0 verification)
- **Context:** need an authenticated integration with systems the customer uses.
- **Decision:** authorization-code flow with PKCE; Mizan creates the AP Register sheet (`drive.file`, non-sensitive); Gmail send-only scope; encrypted refresh token; personal test Gmail account.
- **Alternatives:** service account (no personal Gmail sending, key-file risk); `spreadsheets` scope (broader than needed); Google Picker (stretch).
- **Consequences:** 7-day refresh-token expiry in Testing mode, so a re-connect step goes in the runbook; existing-sheet access needs the Picker.

### ADR-008 · Local session authentication with three roles — Accepted
- **Decision:** argon2id passwords, server-side sessions in httpOnly cookies, CSRF token, login rate limiting; roles clerk / manager / admin; a permission matrix enforced server-side and tested per endpoint.
- **Alternatives:** Cognito/Auth0/OIDC (not required; costs setup time).

### ADR-009 · Adjustments are proposals; humans set approved amounts — Accepted
- **Decision:** the engine shows a labelled proposed adjustment; a manager enters the amount, reason code and basis; validation and audit; the proposal can never be synced as a payable amount.
- **Consequences:** payable policy (short-pay vs credit note) stays a customer decision.

### ADR-010 · Ask Mizan uses a validated, read-only query catalogue — Accepted, updated by ADR-034
- **Decision:** the LLM selects a tool and parameters only; Pydantic validation; hand-written read-only functions over reporting views; read-only DB role, statement timeout, row limit; clarification for ambiguous metrics. No model-generated SQL is ever executed.

### ADR-011 · Synthetic data with explicit provenance tiers — Accepted
- **Decision:** 70 synthetic case sets (20 dev / 50 eval, split by layout family) generated from layouts modelled on real-world formats; tiers `synthetic` / `public-real` / `authorised-anonymised`; results reported per tier; real documents only with permission, in git-ignored `data/private/`.
- **Note, 26 Dec 2026 (owner):** the layouts are our own designs, made from the standard fields of a GST invoice. We don't use FATURA and don't copy real formats, so there are no `public-real` items. The rest of the decision stands.

### ADR-012 · Original files stored in PostgreSQL behind a `BlobStore` interface — Accepted
- **Consequences:** fine for hundreds of documents; moving to S3/R2 is a configuration change.

### ADR-013 · Simulated customer brief authored by the team, mentor-permitted — Accepted
- **Context:** mentor permitted the team to author the brief through discussion.
- **Decision:** brief in `docs/discovery/customer-brief.md`; two documented sessions, labelled "simulated customer engagement" everywhere. Simulated session: the project owner role-plays the AP Executive (using customer-brief.md as the role card); Claude interviews. Answers come only from the owner; nothing is invented. Before/after timing is done by the owner; this is stated as a limitation.

### ADR-014 · Early end-to-end slice on Day 3 — Accepted
- **Decision:** by Day 3, one complete flow on digital PDFs: upload → extraction → three-way matching (first two rules, written in the final module) → exception → human review decision. Later days extend it instead of replacing it.

### ADR-015 · Existing tracker connected via Google Picker with `drive.file` — Accepted (owner decision D1, 23 Dec)
- **Context:** Session 1: pending mismatches live in an existing shared Google Sheet. `drive.file` alone only reaches app-created or user-picked files.
- **Decision:** the user selects the tracker once with Google Picker; Mizan's access is limited to that file (`drive.file`, non-sensitive). Supersedes ADR-007's "app-created sheet" default.
- **Alternatives:** `spreadsheets` scope (reaches all the user's sheets, sensitive); app-created sheet (doesn't match the customer's existing tracker).
- **Consequences:** about half a day of frontend work (Picker JS + API key). Import of tracker rows is P0; write-back of decided-case status pending owner answer (PRD §6 Q2).

### ADR-016 · Exception ownership and follow-up tracking — Accepted (D2)
- **Decision:** each case has an assignee (user or team label: procurement, warehouse, supplier, finance), `waiting_on`, last/next follow-up dates, and an append-only activity history. Active vs waiting time is computed from `waiting_on` periods.
- **Consequences:** small schema addition to `cases` + `case_events`; manual follow-up only (automatic reminders P1).

### ADR-017 · Revised invoices supersede, never overwrite — Accepted (D3)
- **Decision:** `invoices.supersedes_invoice_id` + reason; the original gets status `superseded`; the revision is reconciled from scratch; the hard-duplicate rule ignores a declared supersession pair.
- **See also:** ADR-030: a superseded invoice doesn't count toward cumulative quantity (R1), and the soft-duplicate rule ignores a declared supersession pair too.

### ADR-018 · Configurable policies with protected rules — Accepted (D4)
- **Decision:** focused settings screen for Finance Manager/Admin; each save = new immutable `rule_configs` version with editor, reason and diff; prospective application only; protected rules (GST rate/head, GSTIN, vendor consistency, currency, unit, hard duplicate, trust gate) can't be disabled; quantity relaxation needs reason + second confirmation. Spec: `docs/RECONCILIATION_POLICY.md`.
- **Consequences:** +3–4 h; Ask Mizan moves to P1.

### ADR-019 · Suspected duplicates go to review, cleared only with a reason — Accepted (Session 2A)
- **Decision:** hard duplicates → `HOLD`, blocked if confirmed; soft duplicates (same supplier/PO, similar amount, close dates or near-identical number) → `NEEDS_REVIEW`; an authorised reviewer clears with a recorded reason. Never auto-approved, never deleted.
- **See also:** ADR-030 (R4, assumption): the exact signals that make a soft duplicate.

### ADR-020 · MVP priority order — Accepted (owner, 23 Dec)
- **Decision:** P0 order: ingestion/extraction → PO/GRN matching → configurable rules → exceptions with ownership → revised invoices/duplicates → approval/audit → Sheets tracker → dashboard. Ask Mizan and vendor profile → P1. **Updated (Q1, 23 Dec): AI investigation and vendor email drafting confirmed P0;** final 10-item P0 list in `docs/PRODUCT_REQUIREMENTS.md` §3.

### ADR-021 · Tracker sync: import + controlled write-back by hidden key — Accepted (Q2/Q3, 23 Dec)
- **Context:** the customer's tracker goes stale; Mizan must keep it consistent without unrestricted control.
- **Decision:** hidden `mizan_case_id` column; rows always found by key; write only allow-listed cells (Status, Resolution, Decided by/at, Last follow-up); write only after a recorded decision; absolute-value updates + key-checked appends make retries safe; conflict detection against the last written/imported value; deleted rows not recreated; header fingerprint pauses sync on layout change; per-spreadsheet lock; everything audited; failures leave the decision safe with "Sync pending". Full design: `docs/SHEETS_SYNC.md`.
- **Alternatives:** import only (doesn't fix staleness); overwrite whole rows (destroys user data); row-number addressing (breaks on sort/insert).

### ADR-022 · Vendor email: AI draft, human confirmation, no auto-send — Accepted (Q1)
- **Decision:** drafts are generated only from verified case data; a numeric check compares the body with the case; the AP Executive edits and explicitly confirms (body hash); sent via Gmail `gmail.send`; no automatic sending; no retry after an uncertain send (`unknown`). **Changed (24 Dec, ADR-026):** if the AI is down, a fixed template filled from case data is offered instead, with the same confirmation. **Owner confirmed (23 Dec):** confirmed drafts are sent through Gmail, only after explicit confirmation; not "draft only".
- **As built (30 Dec, owner):** the AI writes only the short text between the greeting and the facts; code writes the rest. The recipient is one of the addresses that a Finance Manager saved, and must be in `EMAIL_ALLOWED_RECIPIENTS`. Even a clear refusal by Google counts as `unknown`: only a connection that never opened proves that nothing was sent.

### ADR-023 · Clients isolated by Postgres row-level security — Accepted (24 Dec 2026)
- **Context:** several clients' data will share one database. One forgotten filter would show one client another's invoices, and the hybrid search uses hand-written SQL that an ORM filter wouldn't cover.
- **Decision:** `org_id` on every client-owned table; RLS policies read the client from a per-transaction setting; links between client-owned tables include `org_id`; a test fails for any table without isolation. Design: ARCHITECTURE v0.6 addendum, section A.
- **Alternatives:** a filter in every query (safe only if nobody ever forgets); one schema or database per client (many migrations, too much to operate here).
- **Consequences:** cheapest now, while no feature tables exist. Every transaction needs the client set, or it sees nothing. The app must never connect as a table owner or superuser.
- **Replaces:** "Single organisation, no RLS" (ARCHITECTURE §2.5 and §7), "multi-tenancy" as out of scope (PRODUCT_REQUIREMENTS §6, CLAUDE.md), `sha256 UNIQUE` (DATA_MODEL).

### ADR-024 · One public API at `/api/v1` for the console and other applications — Accepted (24 Dec 2026)
- **Decision:** no private endpoints; the frontend uses the same documented API as everyone else. Keep the existing `/api/v1` prefix. No CORS. Callers poll the resource they created.
- **Alternatives:** moving to `/v1` (same guarantee, but changes working routes, the dev proxy and the Google redirect address); a separate API for partners (two contracts to keep correct).
- **Consequences:** every endpoint must be good enough for an outsider. Repeated requests are made safe per action, so the planned `Idempotency-Key` table isn't built.

### ADR-025 · One identity check for users and client apps; client apps can't make decisions — Accepted (24 Dec 2026)
- **Context:** API keys arrive on Day 8, but every route written before then would need changing if it assumed a logged-in user.
- **Decision:** a `Principal` that is either a user or a client app; one `require(permission)` for both; an `Authorization` header never falls back to the cookie; keys can hold only upload, read and investigate.
- **Why no decisions by key:** CLAUDE.md rule 7 needs a recorded human decision, and "the corrector can't approve" only works if we know the person.
- **Extends:** ADR-008 (sessions, roles and CSRF for users are unchanged).

### ADR-026 · Failures degrade visibly and never become a pass — Accepted (24 Dec 2026)
- **Decision:** the table in PRODUCT_REQUIREMENTS §3b is part of each feature's acceptance. The job queue is the only place that retries. Outside failures can be simulated with `MIZAN_FAULT`, which is refused when `APP_ENV=demo`.
- **Alternatives:** a second AI provider as backup (another integration, prompt set and evaluation); retries inside each call as well (multiplies calls and cost).
- **Consequences:** if the AI provider is down, new documents wait, but matching, decisions and existing results keep working.
- **Replaces:** the retry counts in ARCHITECTURE §2.6.

### ADR-027 · Client apps, limits and webhooks built on what exists — Accepted (24 Dec 2026)
- **Decision:** one `api_clients` row per app holding its key hash, scopes, limit and webhook; per-minute counters in Postgres; webhooks as a job type on the existing queue, signed with HMAC-SHA256. The sample Apps Script client polls.
- **Alternatives:** Redis for limits, a webhook service, OAuth for client apps (each adds a service or days of work).
- **Consequences:** two new tables, no new service. Changing a key means creating a new client app. Webhook delivery is at-least-once, so receivers must ignore repeats.

### ADR-028 · What is simplified to keep 2 January — Accepted (24 Dec 2026)
- **Context:** the plan had no slack before this direction added work.
- **Not planned before 2 Jan:** Ask Mizan (**changed on 30 Dec: ADR-034**), vendor profile page, policy diff view, automatic reminders (all P1 already), and typing in a whole document by hand.
- **Simplified:** no embedding-model comparison, and at most two LLM candidates in the spike (ADR-006); Ops page becomes a dashboard section; one full-journey test through the API instead of Playwright; the tracker must use the agreed column names, so there is no mapping screen (ADR-021); policy settings are one plain form.
- **Moved:** scan degradation from Day 2 to Day 4, when OCR can read scans; case ownership from Day 6 to Day 5; settings screen from Day 5 to Day 8.
- **If a day still slips:** the cut order in `MILESTONES.md`.

### ADR-029 · Hosting: AWS EC2, Mumbai — Accepted (24 Dec 2026)
- **Context:** the first deployment is due on Day 2 and the host was still open (O1).
- **Decision (owner):** the public app runs on AWS EC2 in Mumbai (`ap-south-1`).
- **Alternatives:** a managed app platform.
- **Consequences:** we run the server ourselves, including TLS, trusted proxy settings and backups. Instance size, hostname and backup location are settled in the deployment plan.

### ADR-030 · Reconciliation rulings R1–R4 and E1–E3 — Accepted (R1–R4: 24 Dec 2026; E1–E3: 25 Dec 2026)
- **Status of R3 and R4:** accepted **assumptions** until a real accounts payable person confirms them, in Discovery Session 2B or later. A role-played session doesn't count.
- **Context:** the policy left these points open. The test dataset needs one correct answer per case, so they had to be settled before it is generated.
- **Decision (owner):**
  - **R1:** a superseded invoice doesn't count toward cumulative invoiced quantity. Only the latest revision counts.
  - **R2:** when several outcomes apply, the invoice takes the worst one and keeps every reason. Worst first: `HOLD`, `MISMATCH`, `INCOMPLETE`, `NEEDS_REVIEW`, `MATCHED_WITHIN_TOLERANCE`, `MATCHED`. The order is our design choice.
  - **R3 (assumption):** an invoice with no valid PO stays on `HOLD (awaiting_classification)` until a logged-in user marks it as goods or service. Mizan never guesses. Goods then stays `HOLD (no_po_goods)`; service becomes `NEEDS_REVIEW (non_po_service)`.
  - **R4 (assumption):** a soft duplicate needs the same supplier, amount within ±1% and invoice dates within 7 days, **and** at least one of: same PO, or similar invoice number.
  - **E1:** the trust gate's critical fields include invoice number and invoice date, as in ARCHITECTURE F3. The same list now also applies to "corrector can't approve" (policy §6).
  - **E2:** an invoice from an unconfirmed vendor is `NEEDS_REVIEW` until a human confirms the vendor.
  - **E3:** the dataset stores two expected outcomes per case: `gold` (perfect inputs) and `e2e` (the real file).
- **Alternatives:**
  - R1: count both versions (a corrected invoice would then look like over-billing).
  - R2: show only the first problem found (hides the others).
  - R3: guess goods or service from the text (a wrong guess could skip the goods-receipt check); send no-PO invoices straight to a manager, as some companies do, instead of holding them.
  - R4: supplier, amount and dates alone (would flag regular repeat bills); require both the same PO and a similar number (would miss more).
  - E1: leave out number and date (the duplicate rules would then rely on unchecked values).
  - E2: let an unconfirmed vendor match (a missing human check would become a pass).
  - E3: store one outcome (couldn't separate a matching error from a reading error).
- **Consequences:**
  - R3 adds a step for a person and a field on `invoices` (`supply_type`, DATA_MODEL). Marking re-runs reconciliation and is not an approval. If the accounts payable person says that no-PO invoices should go straight to a manager, this changes.
  - **Known risk of R4:** a duplicate with a different PO and a very different number isn't flagged.
  - **Known side effect of R4:** "similar" (policy §3, assumption) covers identical numbers, numbers that differ only in leading zeros, one character apart, and two neighbours swapped. Consecutive numbers therefore count as similar, and some genuine invoices go to review.
  - **Normalising** an invoice number ignores case, spaces and punctuation and keeps leading zeros (assumption, added 25 Dec).
  - **Declared supersession pairs** (added 25 Dec): both duplicate rules, hard and soft, ignore the pair. Matches with any other invoice still count.
  - **PO lookup** (added 25 Dec): by number within the same client, not only within the resolved vendor. While the vendor is unconfirmed the link is provisional: one PO counts as having a PO, several are never chosen between by Mizan, and none means the no-valid-PO rules. PO numbers are unique within a client, because the client issues its own POs (**assumption**, to confirm with a real accounts payable person), so "several" is a safety net only. Otherwise every new vendor's invoice would land on `HOLD` for a missing PO.
  - **Duplicates while the vendor is unconfirmed** (**assumption**, added 25 Dec): checked against the suggested vendor if there is one, and always again after confirmation. Until then any match, even an exact one, is `NEEDS_REVIEW (possible_duplicate)`, not `HOLD`.
  - E1 and E2 send more invoices to a person.

### ADR-031 · A wrong upload is withdrawn, never deleted — Accepted (owner, 26 Dec 2026)
- **Assumptions**, to confirm with a real accounts payable person: who may withdraw, the refusal after a decision, and the further cases below.
- **Context:** a document uploaded by mistake would keep counting as a PO, a receipt or an earlier invoice, and nothing in Mizan could undo it.
- **Decision:** an AP Executive or Finance Manager can withdraw an invoice, PO, GRN or credit note with a required reason; a client app can't. The document stays but counts nowhere, and affected invoices are reconciled again. Refused (409) once the invoice, or an invoice that uses the PO or GRN, has a clear, approve or reject decision. Restore, also with a reason, reconciles again. Rules: `docs/RECONCILIATION_POLICY.md` §4a.
- **Further cases:** withdrawing a revised invoice makes the original count again, without its old decision, and the revision can't be restored once the original has been decided again. An undecided invoice can be withdrawn even if another invoice's decision counted it; that decision doesn't change. A credit note can't be withdrawn after its case is decided. A withdrawn invoice's open case closes as `withdrawn`, and Restore opens it again.
- **Alternatives:** delete the document (loses evidence and history); reject the invoice (a decision that would go to the tracker, and it doesn't work for a PO or GRN); withdraw without Restore (a mistaken withdrawal couldn't be undone, because the same file can't be uploaded twice).
- **Consequences:** three columns on `documents`; every query for POs, quantities and duplicates must leave out withdrawn documents; withdrawing and restoring are new re-evaluation triggers. Withdrawing writes nothing to the tracker. Reopening a decided case is P1, so before 2 Jan a wrong upload can't be withdrawn once it has been decided on.

### ADR-032 · A GSTIN links a vendor; a Finance Manager accepts a new one — Accepted (owner, 27 Dec 2026)
- **Assumptions**, to confirm with a real accounts payable person: only a Finance Manager accepts a new vendor or a new GSTIN, and the points marked in `docs/RECONCILIATION_POLICY.md` §3.
- **Context:** a name on a document proves nothing, and a fake vendor is a common fraud. Until now no vendor could be confirmed, so no invoice could get past `vendor_unconfirmed`.
- **Decision:** a usable GSTIN links by itself. The same PAN or a similar name only suggests. A GSTIN with another PAN can never be linked to an existing vendor. The link is stored in columns on `documents`, not in a `document_links` table, and suggestions are never stored. A link made by a person can be changed until an invoice that uses the document is finally decided.
- **Also:** while a check of the policy is missing, no result is better than `NEEDS_REVIEW (checks_not_built)`. Otherwise a duplicate would look ready to clear.
- **Alternatives:** a `document_links` table (a second place for the same fact, while each document has one vendor); storing suggestions (out of date as soon as another vendor is confirmed); one lock per PAN (two documents could wait for each other).
- **Consequences:** a supplier without a GSTIN can't become a vendor yet. One lock for all vendors of a client means that linking runs one document at a time.

### ADR-033 · The day of the check decides which policy version counts — Accepted (owner, 29 Dec 2026)
- **Context:** version 2 of the matching policy says that it applies to every invoice *checked* from 1 April 2026, whatever date is printed on it. The search used the date of the invoice.
- **Decision:** the version that was valid on the day Mizan checked the invoice counts, in Indian time. An explanation uses the day of the result it explains. In the API, `invoice_date` of the policy search is now `checked_on`.
- **Alternatives:** the date printed on the invoice. Then a supplier could write an old date to get older, softer rules.
- **Consequences:** an old invoice that is checked today follows today's policy. A new result after a policy change can quote another version than the last one.

### ADR-034 · Ask Mizan is an agent that reads and prepares; a person presses — Accepted (owner, 30 Dec 2026)
Replaces what ADR-028 says about Ask Mizan, and updates ADR-010.
- **Context:** ADR-028 had moved Ask Mizan out of the plan. The owner decided on 30 December that it is mandatory. A fixed menu with templates (ADR-010) can't answer "which are on hold, and why?", because the second question depends on the first answer.
- **Decision:**
  - **An agent with seven tools.** The AI chooses each next step after it has seen the last result. The tools are written by hand and only read. Limits stand in code: 4 tool runs, 6 calls, 90 seconds and $0.05 for a question, 150 calls a day for a client (assumption).
  - **The agent prepares, a person presses.** `offer_action` adds the card that the invoice page already has, and its buttons call the routes that exist. So permissions, preview, confirmation, "never sent twice" and the audit stay in one place. Decisions never get a card.
  - **The AI writes places, not numbers.** Checking that a number exists isn't enough: "billed 100, accepted 120" passes if the source says 120 and 100. A place brings its number and its label together, so they can't be swapped.
  - **No SQL from the AI.** Read-only is a rule of the database: every tool runs in a read-only transaction with a time limit, under row-level security. This replaces the separate role `mizan_readonly`.
  - **Steps are plain JSON,** not the provider's own tool calling. Gemini then wants its "thought signatures" sent back in every turn, or it refuses the request. JSON works with every provider, and with our replay, budget, call log and `MIZAN_FAULT` as they are. Pydantic checks the parameters in both cases.
- **Alternatives:** text-to-SQL; answers only from templates; an agent framework (a dependency for a loop of about 60 lines); cards for decisions (too easy to press).
- **Consequences:** the check leaves out some good sentences, and the page says how many. In a sentence about Mizan's data, the words between the places come from one fixed list of 68 (added after the review of 31 December), because bad words have no end. They still aren't proven: a sentence of allowed words can be wrong, so every sentence keeps a link to its source. A question takes several calls to the AI, one after another. MCP is the next step: the same tools behind another door.
