#!/usr/bin/env python3
"""Guardrails for unattended LinkedIn batches.

Pure decision logic, kept separate from any LinkedIn calls so it can be
unit-tested: the agent feeds in a `get_session_status` result and the
outcomes of recent jobs, and these functions say whether it may proceed.

- The LinkedIn MCP server has degraded mid-batch before (browser stops,
  ``apply: unknown`` reads, upload echoes missing). A preflight check plus a
  failure-streak circuit breaker stops the batch early instead of burning
  calls job-by-job.
- Deliberate skips (``skipped``) do not reset the failure streak: only a
  confirmed success does.
"""

from __future__ import annotations

FAILURE_KINDS = {"unknown", "error", "browser_stopped"}
DEFAULT_THRESHOLD = 5


def preflight_ok(status: dict) -> bool:
    """True when a saved LinkedIn session looks usable.

    Expects the shape returned by the LinkedIn MCP ``get_session_status``
    tool: ``{"session": {"stored": bool, "profile": bool, "cookies": bool},
    "setup": "ready", "account_restricted": bool, ...}``.

    Fails closed: any missing/malformed field (including a missing
    ``account_restricted``) is blocked, never an exception.
    """
    if not isinstance(status, dict):
        return False
    session = status.get("session")
    if not isinstance(session, dict):
        return False
    if not (session.get("stored") is True and session.get("profile") is True and session.get("cookies") is True):
        return False
    if status.get("setup") != "ready":
        return False
    if status.get("account_restricted") is not False:
        return False
    return True


def circuit_open(events: list[str], threshold: int = DEFAULT_THRESHOLD) -> bool:
    """True when the trailing failure streak has reached `threshold`.

    Event kinds: ``success`` resets the streak; ``unknown`` / ``error`` /
    ``browser_stopped`` increment it; anything else (e.g. ``skipped``)
    leaves it unchanged. Only the trailing streak matters: a success after
    a failure run closes the circuit again.
    """
    streak = 0
    for event in events:
        if event == "success":
            streak = 0
        elif event in FAILURE_KINDS:
            streak += 1
    return streak >= threshold


def main() -> int:
    """CLI: `batch_guard.py preflight <status.json>` — exit 0 ok, 3 blocked."""
    import json
    import sys
    from pathlib import Path

    if len(sys.argv) != 3 or sys.argv[1] != "preflight":
        print("usage: batch_guard.py preflight <status.json>", file=sys.stderr)
        return 2
    try:
        status = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    except Exception as exc:  # unreadable status file fails closed
        print(f"BLOCKED: cannot read session status: {exc}")
        return 3
    if preflight_ok(status):
        print("OK: LinkedIn session preflight passed.")
        return 0
    print("BLOCKED: LinkedIn session preflight failed; re-login before batching.")
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
