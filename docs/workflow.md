# Workflow

Canonical workflow for the LinkedIn Easy Apply helper. The OpenCode skill
`linkedin-easy-apply` drives the LinkedIn MCP tools; this document is the
repo-local reference so the procedure survives outside that skill.

## Setup

1. Copy the answer-bank template and fill in your real answers:
   `cp config/answer_bank.example.json config/answer_bank.json`
   (the real file is gitignored).
2. Register the MCP server in OpenCode (pinned version, no auto-update):
   `uvx mcp-server-linkedin@4.33.0`, session stored under `~/.linkedin-mcp`.
3. Sign in once if needed: `uvx mcp-server-linkedin@4.33.0 --login`
   (or let the server auto-import a live local browser session).

## Preflight (every run)

Before touching jobs, check the saved session with the LinkedIn MCP
`get_session_status` tool and `scripts/batch_guard.py:preflight_ok`:
stored + profile + cookies present, setup `ready`, account not restricted.
If preflight fails, stop and re-login — do not start a batch on a dead session.

## Per-job flow

1. Identify the job (URL/ID or a sparing Easy Apply search). Check the
   company blacklist and title exclusions (`scripts/check_company.py`);
   **Howden is blacklisted**, and Senior/Principal/Staff/Lead **Data
   Scientist / ML** titles are excluded (mid-level DS/ML only).
2. Read details (`get_job_details`), confirm `apply.type == easy_apply`,
   check the tracker for duplicates.
3. Read the form (`get_easy_apply_form`) and build a packet:
   `scripts/apply_packet.py` → `packets/<id>.packet.json` + `.md`.
4. Resolve every `needs_review` item — never guess. Confirm reusable
   answers into `config/answer_bank.json`; use per-job overrides otherwise.
5. Present the packet summary and get explicit approval, then call
   `submit_easy_apply` with `confirm_submit=true`, `follow_company=false`.
6. Record the outcome with `scripts/tracker.py`; export the CSV.

## Batch mode

Preparation is batched; submission is one job at a time.

- `scripts/batch_prepare.py` dedupes, enforces blacklist/title exclusions,
  skips tracked jobs, routes each job to a CV variant, and builds packets.
- Present a shortlist table; the user approves a subset.
- For each approved job: resolve items, rehearse if the form was incomplete,
  get per-job approval, submit, log, pause briefly.

## Unattended mode (user away)

Only when the user explicitly grants blanket approval for a named batch:

- Apply **only** where every required answer is already confirmed in the
  answer bank or was confirmed earlier in the session.
- **Skip when unsure**: unknown/free-text/salary/consent/clearance/location
  answers, mismatched CV variant, stale profile prefill, closed/unknown
  postings. Record each skip with a reason the user can unblock on return.
- **Circuit breaker** (`scripts/batch_guard.py:circuit_open`): after
  `DEFAULT_THRESHOLD` (currently 5) consecutive
  `unknown`/`error`/`browser_stopped` outcomes, stop the batch. The guard
  is also runnable as a CLI: `python3 scripts/batch_guard.py preflight <status.json>`.
  Deliberate skips do not reset the streak; only a confirmed success does.
- Stop immediately on captcha, verification, rate limit, blacklist hit, or
  account restriction.
- On exit: update the tracker for every examined job and refresh
  `data/applications-export.csv`.

## Reconciliation

Manual LinkedIn submissions don’t sync automatically. Periodically compare
`get_saved_jobs(stage="applied")` IDs against the SQLite tracker and patch
statuses (the tracker stores notes explaining each reconciliation).

## External (non-Easy-Apply) postings

LinkedIn links out to the employer’s ATS (e.g. Ashby). The MCP tool cannot
submit those. Prepare the CV/answers, optionally fill the form with an
assisted browser (`scripts/ashby_assist.py` pattern), and leave the final
Submit click to the user; record the outcome in the tracker.
