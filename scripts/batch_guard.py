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
    """
    if not isinstance(status, dict):
        return False
    session = status.get("session") or {}
    if not (session.get("stored") and session.get("profile") and session.get("cookies")):
        return False
    if status.get("setup") != "ready":
        return False
    if status.get("account_restricted"):
        return False
    return True


def circuit_open(events: list[str], threshold: int = DEFAULT_THRESHOLD) -> bool:
    """True once `threshold` consecutive failure events have occurred.

    Event kinds: ``success`` resets the streak; ``unknown`` / ``error`` /
    ``browser_stopped`` increment it; anything else (e.g. ``skipped``)
    leaves it unchanged.
    """
    streak = 0
    for event in events:
        if event == "success":
            streak = 0
        elif event in FAILURE_KINDS:
            streak += 1
            if streak >= threshold:
                return True
    return False
