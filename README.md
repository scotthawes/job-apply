# LinkedIn Easy Apply helper

Approval-gated workflow around the open-source [`stickerdaniel/linkedin-mcp-server`](https://github.com/stickerdaniel/linkedin-mcp-server) MCP server and the five CV variants in `/Users/Scott/cv/`.

**This is not a bulk auto-applier.** It selects the right CV, maps Easy Apply form fields to a confirmed answer bank, prints an approval packet, and only submits after explicit user approval. LinkedIn's User Agreement prohibits automated access; use this sparingly and at your own risk.

## What is configured

- OpenCode MCP server (global `~/.config/opencode/opencode.json`):
  - name: `linkedin`
  - command: `uvx mcp-server-linkedin@4.33.0` (pinned version, no automatic update)
  - `cwd: "~"`, `pool: true`, startup timeout 120s
- OpenCode permissions:
  - `linkedin_submit_easy_apply` → `ask`
  - `linkedin_dismiss_job` → `ask`
- Skill: `~/.config/opencode/skills/linkedin-easy-apply/SKILL.md`
- Command: `/easy-apply <job-id-or-url>`

## Local files

- `config/cv_variants.json` — five CV variants (PDF/TXT paths) and keyword weights for routing.
- `config/preferences.json` — company blacklist (**Howden**, current employer; matching is case-insensitive and covers Howden Group/Broking/Insurance/Re aliases) plus `target_markets`. Two markets are in scope: **United Kingdom** (home) and **Switzerland** (added 2026-12-28 — English-language roles only; UK national with no Swiss/EU right to work, so only apply where the employer sponsors a permit).
- `config/answer_bank.json` — your real known answers (gitignored; not in this public repo). Copy the template first: `cp config/answer_bank.example.json config/answer_bank.json`, then fill in and confirm each value. `null`/unconfirmed items must be reviewed before submission. Location-dependent entries (right to work, visa sponsorship) carry a `by_country` block: for a Swiss job they answer **No** / **Yes** instead of the UK base values. `scripts/apply_packet.py` reads the job's `country`/`location` to pick; if neither is readable the field is held for review rather than answered with the UK value. Job records should therefore include `location` and `country`.
- `scripts/check_company.py` — returns exit 2 / `BLOCKED` for a blacklisted company; the skill and `apply_packet.py` both enforce it.
- `scripts/pick_cv.py` — recommends a CV variant from job description/title.
- `scripts/apply_packet.py` — maps `get_easy_apply_form` output to answer-bank values, produces JSON/Markdown approval packet; flags unknowns and option mismatches.
- `scripts/tracker.py` — SQLite tracker in `data/applications.sqlite` (ignored by git).
- `packets/` — generated approval packets (ignored by git).

## First-time LinkedIn login

The MCP server will auto-import a live LinkedIn session from a local Chromium-family browser on first use if available. Otherwise run the interactive login in a terminal:

```sh
uvx mcp-server-linkedin@4.33.0 --login
```

Do not put LinkedIn credentials in this repo or in OpenCode config.

## Manual CLI examples

```sh
# After saving a job description and the get_easy_apply_form output:
python3 scripts/pick_cv.py --title "Data Scientist" --text-file /tmp/job.txt
python3 scripts/apply_packet.py \
  --job-id 1234567890 --title "Data Scientist" --company "Acme" \
  --url "https://www.linkedin.com/jobs/view/1234567890/" \
  --description-file /tmp/job.txt \
  --form-file /tmp/form.json

# Resolve a review item and regenerate:
python3 scripts/apply_packet.py ... --override "Authorized to work in the UK?=Yes"

# Tracker:
python3 scripts/tracker.py list
python3 scripts/tracker.py check --job-id 1234567890
```

## Workflow

See [`docs/workflow.md`](docs/workflow.md) for the full procedure: preflight
session check, per-job flow, batch mode, unattended mode (blanket approval,
skip-when-unsure, failure circuit breaker), tracker reconciliation, and
external ATS handling. The guardrail logic lives in `scripts/batch_guard.py`.

## Approval rule

The wrapper never calls `submit_easy_apply` itself. The OpenCode skill:
1. Reads the job and form with read-only tools.
2. Builds the packet with `apply_packet.py` and resolves review items with the user.
3. Shows the packet summary and gets explicit confirmation with the `question` tool.
4. Only then calls `linkedin_submit_easy_apply` with `confirm_submit=true`.
5. Logs the outcome with `tracker.py`.

Review `config/answer_bank.json` and replace every `null`/`confirmed: false` you care about before applying. The safest first run is a single job with the full packet reviewed.
