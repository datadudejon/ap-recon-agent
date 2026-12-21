# AP Desk — Accounts Payable & Invoice Reconciliation Agent

An AI agent for Accounts Payable teams. It reads a vendor invoice (PDF or photo),
matches it against the Purchase Order and Delivery Receipt already on file (a
three-way match), explains any discrepancy in plain language, and drafts the
approval or exception message.

From there the agent can act: route a message to the right approver, raise an
approval request, stage an approved payment, run the day's inbox end to end, and
remember the corrections people make.

Built for the **Zura Hack** "AI and agents" track: https://zura.com.ng/tracks

---

## What it does

| Area | What the user gets |
|------|--------------------|
| **Read** | Upload an invoice PDF or image. Vision extraction pulls vendor, invoice number, dates, PO number, currency, total and line items. |
| **Match** | Three-way comparison of what was ordered (PO), what arrived (delivery receipt / GRN) and what is billed (invoice). |
| **Decide** | A plain verdict: **PAY**, **REVIEW** or **HOLD**, with the reason and the exact discrepancy. |
| **Verify** | A deterministic verifier recomputes the facts and owns the verdict. The agent's reasoning is checked against it, and disagreements are surfaced. |
| **Draft** | A ready-to-send approval or exception message, editable before sending. |
| **Act** | Stage payment (only for exact matches), send the message, create an approval request. |
| **Route** | Messages and approval requests go to the right person based on amount and department. |
| **Approve** | Approvals page with Approve and Reject. Approving an exact match stages its payment. |
| **Run the inbox** | One click processes the whole sample inbox and returns a triage summary: ready, needs review, on hold, grouped by reason. |
| **Remember** | Vendor name corrections are saved as aliases and applied to future invoices. |
| **Watch it work** | The UI streams each step live: extraction, matching, agent reasoning, verification, second opinion. |

---

## Architecture

```
Upload invoice / pick a sample / Run the inbox
                |
                v
        Extraction (vision model)
        + deterministic validation (arithmetic, dates, required fields)
                |
                v
        Memory: apply learned vendor-name aliases
                |
                v
        Agent loop (ReAct, inline plan, replan when needed)
        tools: lookup_po, compare_amounts, get_delivery_receipts, check_duplicates
                |
                v
        Deterministic verifier  <-- accuracy floor
        Recomputes PO, delivery, duplicate and amount facts. Owns the verdict.
                |
                v
        Optional critic  (second model or a different provider)
        Reviews reasoning and message quality. Advisory only.
                |
                v
        Review workspace
        verdict · invoice fields (editable) · matched PO · delivery notes
        ordered / received / billed · discrepancies · draft message
                |
        +-------+----------------+-------------------+
        |                        |                   |
        v                        v                   v
  Stage payment           Send message          Log review
  guard: Exact Match      resolve approver      reconciliation log
  idempotent              route: senior / dept
                          outbox, SMTP or Slack
                          creates a Pending approval
                                  |
                                  v
                          Approvals page
                          Approve -> exact match stages payment
                          Reject  -> recorded
```

**Design principles**

- **Agency** lives in investigation, strategy and judgment: which tools to call,
  how to resolve a mismatch, what to check next, how to phrase the message.
- **Accuracy** lives in deterministic checks: arithmetic, exact matching,
  duplicate detection and the three-way rules. The verifier is the accuracy floor
  and never delegates facts to a model.
- **Actions are guarded.** Payment staging only works for exact matches and never
  runs twice for the same invoice. Sending the same message twice is a no-op.
  Approvals are per invoice and idempotent.

---

## Tech stack

| Layer | Choice |
|-------|--------|
| Backend | FastAPI |
| Frontend | Static HTML, CSS and vanilla JavaScript served by FastAPI |
| Agent | ReAct loop with JSON actions, inline planning and replan |
| Models | Config-driven: Gemini, DeepSeek, OpenAI or any OpenAI-compatible endpoint |
| Storage | Local CSV and JSON files (POs, delivery receipts, logs, outbox, payments, approvals, memory) |
| PDF handling | PyMuPDF renders pages to images for vision extraction |
| Streaming | Newline-delimited JSON over HTTP streaming responses |

---

## Quickstart

```bash
cd ap-recon-agent
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS / Linux

pip install -r requirements.txt

copy .env.example .env          # then edit .env and add your key(s)
python scripts/generate_samples.py
uvicorn app.main:app --reload --port 8000
```

Open http://localhost:8000

---

## Model configuration

Each step picks its own provider from `.env`. Supported providers: `gemini`,
`openai`, and any OpenAI-compatible endpoint such as `deepseek`, `openrouter`,
`groq` or `ollama`. Swapping a model is an `.env` change, never a code change.

| Step | Environment variables |
|------|-----------------------|
| Extraction (needs vision) | `EXTRACTION_PROVIDER`, `EXTRACTION_MODEL`, optional `EXTRACTION_BASE_URL`, `EXTRACTION_API_KEY` |
| Reasoning (agent) | `REASONING_PROVIDER`, `REASONING_MODEL`, optional `REASONING_BASE_URL`, `REASONING_API_KEY` |
| Critic (optional) | `CRITIC_ENABLED`, `CRITIC_PROVIDER`, `CRITIC_MODEL`, optional `CRITIC_BASE_URL`, `CRITIC_API_KEY` |

Keys are found automatically: `GEMINI_API_KEY`, `OPENAI_API_KEY`, and
provider-specific names like `DEEPSEEK_API_KEY`, `GROQ_API_KEY`,
`OPENROUTER_API_KEY`.

Example: Gemini for vision extraction, DeepSeek for reasoning, Gemini for the
second opinion.

```env
EXTRACTION_PROVIDER=gemini
EXTRACTION_MODEL=gemini-3.5-flash-lite
GEMINI_API_KEY=...

REASONING_PROVIDER=deepseek
REASONING_MODEL=deepseek-flash
REASONING_BASE_URL=https://api.deepseek.com
DEEPSEEK_API_KEY=...

CRITIC_ENABLED=true
CRITIC_PROVIDER=gemini
CRITIC_MODEL=gemini-3.5-flash-lite
```

Model names change over time. If a provider returns a 404 for a model, switch
that step to a model the provider currently serves.

Other settings:

| Variable | Default | Purpose |
|----------|---------|---------|
| `AMOUNT_TOLERANCE_PCT` | `1.0` | Invoices within this percent of the PO count as a match |
| `PLANNING_ENABLED` | `true` | Agent states its plan in the first reply |
| `MAX_AGENT_STEPS` | `6` | Hard cap on agent turns per invoice |
| `CRITIC_ENABLED` | `false` | Turn on the second-opinion check |
| `CRITIC_ALWAYS` | `false` | Run the critic on every invoice, including clean ones |
| `FASTPATH_WHEN_CLEAN` | `false` | Skip the agent for unambiguous exact matches |
| `CACHE_ENABLED` | `true` | Content-addressed extraction and result cache |
| `PDF_RENDER_DPI` | `200` | Page render DPI for PDF extraction |

---

## Delivery, routing and approvals

**Recipient routing** uses `data/approvers.json`:

1. Amount at or above the senior threshold (default 5,000,000) goes to the
   Finance Director.
2. Otherwise, the matched PO's requestor department selects the approver, for
   example Procurement goes to Ada Okafor.
3. Otherwise the default Finance Manager receives it.

**Delivery channels:**

- By default a message is recorded in the local **Outbox** with its resolved
  recipient.
- If `SLACK_WEBHOOK_URL` is set, the channel switches to Slack and posts there.
- If `SMTP_HOST` is set, the message is emailed to the resolved approver through
  SMTP. Optional: `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`.

Sending an approval or exception message also creates a **Pending approval** on
the Approvals page. Clicking **Approve** on an exact match stages its payment
automatically. Clicking **Reject** records the decision.

---

## Memory from corrections

When a reviewer edits a field before logging the review, the app compares the
edited invoice with the original extraction:

- Each changed field is written to a corrections log.
- A changed **vendor name** becomes a learned alias. On later invoices, the
  extracted vendor name is mapped to the corrected name before PO lookup and
  matching, and the review notes that an earlier correction was used.
- The result cache key includes a memory fingerprint, so new corrections
  invalidate stale cached results.

Open the **Memory** page to see learned aliases and recent corrections.

---

## Autonomous inbox run

The **Run all** button on the Sample invoices card starts a batch run across the
bundled sample invoices.

- Streams a plan, then each invoice with its own live events.
- Adds every result to the Processed queue as it completes.
- Finishes with an **Inbox run complete** summary: Reviewed, Ready to pay, Needs
  review, On hold, and exceptions grouped by status with vendor, invoice number
  and amount.
- **Stage payments for ready invoices** stages every exact match in that batch
  through the guarded payment endpoint. Already staged invoices are skipped.

Known gap: the batch run currently covers the bundled sample set. Multi-file
upload for batch runs is on the roadmap.

---

## Cost and latency

Per invoice, typical model calls:

| Step | Calls | Notes |
|------|-------|-------|
| Extraction | 1 | Vision call, required |
| Facts prefetch | 0 | PO match, amount, delivery and duplicate checks run locally |
| Agent | 1 typical | Finalises from prefetched facts; drills down only when needed |
| Verify | 0 | Deterministic |
| Critic (optional) | 0 or 1 | Runs only on non-trivial invoices unless `CRITIC_ALWAYS=true` |

A clean exact match uses two model calls: extraction and agent. Cached invoices
use zero calls on repeat uploads. Verification, routing, approvals, memory and
the action guards make no model calls.

**Caching**

- Extraction cache: `sha256(file bytes)` maps to an invoice.
- Result cache: keyed by file hash, store state (POs, delivery receipts,
  reconciliation log), memory state and config fingerprint.
- `POST /api/reload` reloads the CSV files without a restart.
- **Deterministic fast-path** (`FASTPATH_WHEN_CLEAN=true`): clean unambiguous
  exact matches skip the agent and use a verifier-grounded templated message.

---

## Golden test suite

The accuracy floor runs without an API key:

```bash
python scripts/eval.py          # offline: verifier and matching, 9 golden cases
python scripts/eval.py --live   # full pipeline over the sample images (needs a key)
```

---

## Sample invoices

Bundled in `data/sample_invoices/`. Regenerate them anytime with
`python scripts/generate_samples.py`.

| File | Scenario | Expected |
|------|----------|----------|
| `01_exact_match.png` | PO matches, amount matches, delivered in full | Exact Match |
| `02_within_tolerance.png` | Amount within 1% of PO | Exact Match |
| `03_amount_mismatch.png` | PO matches but amount differs | Amount Mismatch |
| `04_vendor_variant.png` | Vendor name spelled differently | Exact Match |
| `05_missing_po_number.png` | No PO number; vendor fuzzy match | Partial Match |
| `06_no_matching_vendor.png` | Vendor not in the store | No Matching PO Found |
| `07_duplicate.png` | Same invoice number as sample 01 | Possible Duplicate |
| `08_partial_delivery.png` | Billed in full, only 313 of 500 bags delivered | Amount Mismatch (3-way) |

---

## Project structure

```
ap-recon-agent/
  app/
    main.py              FastAPI app, streaming and action endpoints
    config.py            Environment-driven settings
    models.py            Pydantic models
    service.py           Extraction, caching, memory, orchestration
    extraction.py        PDF rendering and invoice extraction
    validation.py        Deterministic extraction checks
    actions.py           Outbox, payments, approvals, routing, SMTP/Slack
    memory.py            Learned vendor aliases and corrections
    cache.py             Content-addressed disk cache
    jsonutil.py          JSON response parsing helper
    agent/
      core.py            ReAct loop and reconciliation
      verifier.py        Deterministic accuracy floor
      critic.py          Optional second-opinion check
      planner.py         Default plan fallback
      prompts.py         Agent, planner and critic prompts
      tools.py           Fact prefetch and agent tools
    providers/
      base.py            Provider interface and factory
      gemini_provider.py Gemini adapter
      openai_provider.py OpenAI-compatible adapter (DeepSeek, OpenAI, etc.)
    store/
      po_store.py        CSV store for POs, GRNs and reconciliation log
  data/
    purchase_orders.csv      Ordered goods (seed data)
    delivery_receipts.csv    Goods received (seed data)
    approvers.json           Routing rules and approver contacts
  scripts/
    generate_samples.py  Creates sample invoice images
    eval.py              Golden test suite
  static/
    index.html           App shell
    app.js               UI logic and streaming
    style.css            Styling
  requirements.txt
  .env.example
  README.md
```

Runtime files created under `data/` (gitignored): reconciliation log, outbox,
payments, approvals, memory and cache.

---

## Roadmap

- Multi-file upload for batch runs
- Email ingestion and a folder watcher for automatic pickup
- Anomaly checks across vendors and invoice history
- ERP and accounting connectors
- Embedding-based PO retrieval for large PO sets
- Routing preferences learned from approval history

---

## License

No license has been added yet.
