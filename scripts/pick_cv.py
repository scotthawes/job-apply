#!/usr/bin/env python3
"""Choose the most relevant CV variant for a LinkedIn job description."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "cv_variants.json"


def load_variants(path: Path = CONFIG_PATH) -> dict:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def count_term(text: str, term: str) -> int:
    term = term.lower().strip()
    if not term:
        return 0
    # Whole-word/phrase matching; supports punctuation in terms like "c/c++" if added later.
    pattern = r"(?<!\w)" + re.escape(term) + r"(?!\w)"
    return len(re.findall(pattern, text))


def recommend(text: str, title: str = "", config: dict | None = None, manual_variant: str | None = None) -> dict:
    config = config or load_variants()
    variants = config["variants"]
    if manual_variant:
        if manual_variant not in variants:
            raise ValueError(f"unknown variant: {manual_variant}")
        rec = manual_variant

    combined = (text or "").lower()
    title_l = (title or "").lower()
    scores: dict[str, float] = {}
    matches: dict[str, list[dict]] = {}

    for name, meta in variants.items():
        score = 0.0
        hits: list[dict] = []
        for term, weight in meta.get("keywords", {}).items():
            body_count = count_term(combined, term)
            title_count = count_term(title_l, term)
            weighted_count = body_count + (title_count * 2)
            if weighted_count:
                score += weight * weighted_count
                hits.append({"term": term, "weight": weight, "count": body_count, "title_count": title_count})
        scores[name] = round(score, 2)
        matches[name] = sorted(hits, key=lambda h: (h["weight"] * (h["count"] + h["title_count"] * 2), h["term"]), reverse=True)

    ranked = sorted(scores, key=lambda name: (scores[name], name == config.get("default")), reverse=True)
    recommended = manual_variant or ranked[0]
    top_score = scores.get(recommended, 0.0)
    total = sum(scores.values())
    confidence = round(top_score / total, 3) if total else 0.0

    meta = variants[recommended]
    return {
        "recommended": recommended,
        "label": meta["label"],
        "manual_override": bool(manual_variant),
        "confidence": confidence,
        "scores": dict(sorted(scores.items(), key=lambda kv: kv[1], reverse=True)),
        "top_terms": {
            name: matches[name][:8]
            for name in ranked
        },
        "pdf": meta["pdf"],
        "txt": meta["txt"],
        "warnings": (
            ["No keyword matches; falling back to the default variant."] if total == 0 and not manual_variant else []
        ) + (
            [f"CV PDF not found: {meta['pdf']}"] if not Path(meta["pdf"]).exists() else []
        ),
    }


def read_input(args: argparse.Namespace) -> str:
    if args.text:
        return args.text
    if args.text_file:
        return Path(args.text_file).read_text(encoding="utf-8")
    if not sys.stdin.isatty():
        return sys.stdin.read()
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--text", help="Job description text")
    parser.add_argument("--text-file", help="Path to job description text")
    parser.add_argument("--title", default="", help="Job title (weighted extra)")
    parser.add_argument("--variant", choices=["data-engineer", "lead", "analytics", "ml", "technical-projects"], help="Manual variant override")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Print JSON")
    args = parser.parse_args()

    text = read_input(args)
    result = recommend(text, args.title, manual_variant=args.variant)
    if args.as_json:
        print(json.dumps(result, indent=2))
        return 0

    print(f"Recommended CV: {result['recommended']} — {result['label']}")
    print(f"PDF: {result['pdf']}")
    print(f"TXT: {result['txt']}")
    print(f"Confidence: {result['confidence']:.0%}")
    print("Scores:")
    for name, score in result["scores"].items():
        print(f"  {name:18s} {score:7.1f}")
    print("Top matched terms:")
    for name, hits in result["top_terms"].items():
        if not hits:
            continue
        terms = ", ".join(f"{h['term']} (x{h['count'] + h['title_count'] * 2})" for h in hits[:6])
        print(f"  {name:18s} {terms}")
    for warning in result["warnings"]:
        print(f"WARNING: {warning}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
