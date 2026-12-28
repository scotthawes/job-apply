#!/usr/bin/env python3
"""Check whether a company is on the job-apply blacklist."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PREFERENCES = ROOT / "config" / "preferences.json"


def normalize(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", (value or "").lower())).strip()


def load_preferences(path: Path = DEFAULT_PREFERENCES) -> dict:
    if not path.exists():
        return {"blacklist_companies": []}
    return json.loads(path.read_text(encoding="utf-8"))


def match_title_exclusion(title: str, preferences: dict | None = None) -> str | None:
    """Return the excluded pattern matching a job title, or None if allowed."""
    prefs = preferences if preferences is not None else load_preferences()
    target = normalize(title)
    if not target:
        return None
    for pattern in prefs.get("excluded_title_patterns", []):
        needle = normalize(str(pattern))
        if needle and re.search(r"(?<!\w)" + re.escape(needle) + r"(?!\w)", target):
            return str(pattern)
    return None


def match_blacklist(company: str, preferences: dict | None = None) -> dict | None:
    """Return the matching blacklist entry, or None if the company is allowed."""
    prefs = preferences if preferences is not None else load_preferences()
    target = normalize(company)
    if not target:
        return None
    for entry in prefs.get("blacklist_companies", []):
        terms = [entry.get("name", "")] + list(entry.get("aliases", []))
        for term in terms:
            needle = normalize(term)
            if not needle:
                continue
            if re.search(r"(?<!\w)" + re.escape(needle) + r"(?!\w)", target):
                return entry
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company", required=True)
    parser.add_argument("--title", help="Job title to also check against excluded senior DS/ML title patterns")
    parser.add_argument("--preferences", default=str(DEFAULT_PREFERENCES))
    args = parser.parse_args()
    prefs = load_preferences(Path(args.preferences))
    if args.title:
        excluded = match_title_exclusion(args.title, prefs)
        if excluded:
            print(f"BLOCKED: title {args.title!r} matches excluded pattern {excluded!r} (no senior/principal/staff/lead data-science or ML roles).")
            return 3
    match = match_blacklist(args.company, prefs)
    if match:
        print(f"BLOCKED: {args.company!r} matches blacklisted company {match.get('name')!r} ({match.get('reason', 'blacklisted')}).")
        return 2
    print(f"ALLOWED: {args.company!r} is not on the blacklist.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
