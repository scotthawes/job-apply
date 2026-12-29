# Retro improvements — implementation plan

Source: session retrospective (2026-12-28/29). Scope agreed in conversation: implement #1 (guardrails) and #2 (CI), plus the #3 docs pointer.

## Seams for TDD

- `scripts/batch_guard.py` — pure decision logic, testable without LinkedIn:
  - `preflight_ok(status)`: session is usable only when stored/profile/cookies are present, setup is ready, and the account is not restricted.
  - `circuit_open(events, threshold=5)`: stop a batch after N consecutive `unknown`/browser failures; a success resets the streak; any other event kind does not.
- Behavioural tests only: given a session-status dict / event sequence, assert allow vs stop. No mocking of LinkedIn internals.

## Work

1. Add `scripts/batch_guard.py` (red → green).
2. Add GitHub Actions CI: `py_compile` + unit tests on push/PR.
3. Add `docs/workflow.md` summarising setup, per-job flow, batch/unattended mode, exclusions, reconciliation; point README at it.
4. Update the global `linkedin-easy-apply` skill: preflight step, unattended-mode branch (blanket approval scope, skip-unsure list, circuit breaker, tracker/export on exit). The skill file lives outside this repo; the repo copy of the workflow is `docs/workflow.md`.
5. Run full test suite, commit, push, then run the code-review skill over the diff.
