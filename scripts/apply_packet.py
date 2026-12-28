#!/usr/bin/env python3
"""Build an approval packet for one LinkedIn Easy Apply job."""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from check_company import load_preferences, match_blacklist
from pick_cv import load_variants, recommend

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ANSWER_BANK = ROOT / "config" / "answer_bank.json"
DEFAULT_PREFERENCES = ROOT / "config" / "preferences.json"
DEFAULT_OUT_DIR = ROOT / "packets"

# Country whose answers are the base `value` of each answer-bank entry.
# Entries carrying `by_country` are location-dependent and must not fall back
# to the base value for any other country.
HOME_COUNTRY = "GB"

# Country detection patterns, ordered by priority inside each country.
# Deliberately country names and cities only -- no language adjectives
# ("German", "French"), which appear in job copy without implying a location.
COUNTRY_PATTERNS: dict[str, list[str]] = {
    "CH": ["switzerland", "swiss", "zurich", "geneva", "basel", "lausanne", "zug", "bern", "berne"],
    "GB": ["united kingdom", "great britain", "britain", "england", "scotland", "wales", "northern ireland", "uk", "£", "london", "manchester", "birmingham", "leeds", "edinburgh", "glasgow", "cardiff", "bristol"],
    "IE": ["ireland", "dublin"],
    "DE": ["germany", "berlin", "munich"],
    "FR": ["france", "paris", "lyon"],
    "NL": ["netherlands", "amsterdam"],
}

COUNTRY_NAMES: dict[str, list[str]] = {
    "CH": ["ch", "switzerland", "swiss"],
    "GB": ["gb", "uk", "united kingdom", "great britain", "britain", "england"],
    "IE": ["ie", "ireland"],
    "DE": ["de", "germany"],
    "FR": ["fr", "france"],
    "NL": ["nl", "netherlands"],
}


def normalize(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", (value or "").lower())).strip()


def _first_pattern_hit(text: str, patterns: dict[str, list[str]]) -> tuple[str, int] | None:
    """Return (iso, index) of the earliest pattern hit in text, or None."""
    low = (text or "").lower()
    if not low.strip():
        return None
    best: tuple[str, int] | None = None
    for iso, pats in patterns.items():
        for pat in pats:
            m = re.search(r"(?<![a-z])" + re.escape(pat) + r"(?![a-z])", low)
            if m and (best is None or m.start() < best[1]):
                best = (iso, m.start())
    return best


def country_from_name(value: str) -> str | None:
    """Map a bare country name/code to an ISO-3166 alpha-2 code."""
    norm = normalize(value)
    if not norm:
        return None
    for iso, names in COUNTRY_NAMES.items():
        if norm in names:
            return iso
    hit = _first_pattern_hit(value, COUNTRY_PATTERNS)
    return hit[0] if hit else None


def detect_country(*texts: str) -> str | None:
    """First country found, scanning texts in priority order."""
    for text in texts:
        hit = _first_pattern_hit(text, COUNTRY_PATTERNS)
        if hit:
            return hit[0]
    return None


def job_country(job: dict) -> str | None:
    """Country for a job: explicit `country`, else `location`, else description."""
    explicit = str(job.get("country") or "").strip()
    if explicit:
        iso = country_from_name(explicit)
        if iso:
            return iso
    return detect_country(str(job.get("location") or ""), str(job.get("description") or ""))


def load_answer_bank(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("fields", [])


def match_field(label: str, bank: list[dict]) -> dict | None:
    norm_label = normalize(label)
    if not norm_label:
        return None
    best = None
    best_rank = -1
    for entry in bank:
        aliases = [entry.get("key", "").replace("_", " ")] + list(entry.get("aliases", []))
        for alias in aliases:
            na = normalize(alias)
            if not na:
                continue
            if norm_label == na or re.search(r"(?<!\w)" + re.escape(na) + r"(?!\w)", norm_label):
                rank = (10000 if norm_label == na else 0) + len(na)
                if rank > best_rank:
                    best = entry
                    best_rank = rank
    return best


def parse_steps(data) -> list[dict]:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        if isinstance(data.get("form"), dict):
            return list(data["form"].get("steps", []))
        if isinstance(data.get("steps"), list):
            return data["steps"]
        if "fields" in data:
            return [data]
    raise ValueError("form JSON must be a get_easy_apply_form result, a form object, a step list, or a single step")


def field_prefill(field: dict) -> str:
    selected = field.get("selected")
    if isinstance(selected, list) and selected:
        return " / ".join(str(v) for v in selected)
    value = field.get("value")
    if value is not None and value != "":
        return str(value)
    return ""


def match_option(value: str, options: list[str]) -> str | None:
    if not options:
        return None
    lv = str(value).strip().lower()
    exact = [opt for opt in options if str(opt).strip().lower() == lv]
    if len(exact) == 1:
        return exact[0]
    if not exact:
        partial = [opt for opt in options if lv and lv in str(opt).strip().lower()]
        if len(partial) == 1:
            return partial[0]
    return None


def scoped_entry(entry: dict, country: str | None, label: str) -> tuple[dict | None, str]:
    """Resolve an answer-bank entry for a country.

    Returns (resolved, review_note) where `resolved` has `value`, `confirmed`
    and `notes`. None means the field must go to review, and review_note says why.
    """
    resolved = {
        "value": entry.get("value"),
        "confirmed": entry.get("confirmed", False),
        "notes": entry.get("notes", ""),
    }
    by_country = entry.get("by_country") or {}
    if not by_country:
        return resolved, ""

    # A label that names its own country wins over the job's country: a Swiss
    # employer may still ask about UK right to work, and vice versa.
    effective = detect_country(label) or country

    if effective is None:
        return None, (
            "Location-dependent answer, but the job country could not be determined "
            "and the form label does not name a country."
        )
    if effective in by_country:
        for key, val in by_country[effective].items():
            if val is not None:
                resolved[key] = val
        return resolved, ""
    if effective == HOME_COUNTRY:
        return resolved, ""
    return None, f"No answer configured for country {effective} on this location-dependent field."


def resolve_field(
    field: dict,
    bank: list[dict],
    cv_pdf: str,
    step_heading: str,
    overrides: dict,
    leave_prefill: set[str] | None = None,
    country: str | None = None,
) -> dict:
    label = str(field.get("label", "")).strip()
    ftype = str(field.get("type", "text"))
    required = bool(field.get("required"))
    options = [str(o) for o in (field.get("options") or [])]
    prefill = field_prefill(field)
    override_present = label in overrides
    override_value = overrides.get(label) if override_present else None
    leave_prefill = leave_prefill or set()

    result = {
        "step": step_heading,
        "label": label,
        "type": ftype,
        "required": required,
        "options": options,
        "prefilled": prefill,
        "status": "REVIEW",
        "answer": None,
        "note": "",
        "bank_key": None,
    }

    if label in leave_prefill:
        result["status"] = "LEAVE_PREFILL"
        result["answer"] = None
        result["note"] = "Leave LinkedIn prefill unchanged." + ("" if prefill else " (No prefill was read; confirm this is intended.)")
        return result

    if override_present:
        result["status"] = "MANUAL"
        result["answer"] = override_value
        result["note"] = "Manual override supplied for this packet."
        return result

    if ftype == "file":
        lower = label.lower()
        if any(token in lower for token in ("resume", "cv", "curriculum vitae")):
            result["status"] = "FILE"
            result["answer"] = cv_pdf
            result["note"] = "Upload the selected CV variant."
        else:
            result["note"] = "Unrecognised file upload; user must provide the file."
        return result

    entry = match_field(label, bank)
    if not entry:
        result["note"] = "No matching answer-bank entry."
        return result

    result["bank_key"] = entry.get("key")

    variant, scope_note = scoped_entry(entry, country, label)
    if variant is None:
        result["note"] = scope_note
        return result

    value = variant["value"]
    confirmed = bool(variant["confirmed"])
    note = variant["notes"]

    if value is None:
        result["note"] = note or "Answer not yet confirmed."
        return result
    if not confirmed:
        result["answer"] = None
        result["note"] = (note or "Answer-bank entry is not confirmed.") + f" Suggested value: {value}"
        return result

    if ftype == "radio":
        option = match_option(str(value), options)
        if option is not None:
            result["status"] = "AUTO"
            result["answer"] = option
            result["note"] = note
        else:
            result["note"] = f"Answer {value!r} does not match radio options {options}." + (f" {note}" if note else "")
        return result

    if ftype == "checkbox":
        # Tool expects a list of option labels for a group, or a bool for a lone checkbox.
        if len(options) > 1:
            if isinstance(value, list) and all(any(str(v).lower() == o.lower() for o in options) for v in value):
                result["status"] = "AUTO"
                result["answer"] = value
                result["note"] = note
            else:
                result["note"] = f"Checkbox group needs a list of option labels; answer bank has {value!r}."
        elif isinstance(value, bool):
            result["status"] = "AUTO"
            result["answer"] = value
            result["note"] = note
        else:
            result["note"] = f"Lone checkbox expects true/false; answer bank has {value!r}."
        return result

    if ftype == "select":
        option = match_option(str(value), options)
        if option is not None:
            result["status"] = "AUTO"
            result["answer"] = option
            result["note"] = note or ("Matched option label: " + option if option != str(value) else "")
        else:
            result["note"] = f"Answer {value!r} not found in options {options}. {note}".strip()
        return result

    if ftype == "typeahead":
        result["status"] = "AUTO"
        result["answer"] = str(value)
        result["note"] = (note + " " if note else "") + "Typeahead value must be accepted as an offered suggestion."
        return result

    result["status"] = "AUTO"
    result["answer"] = str(value)
    result["note"] = note
    return result


def build_packet(job: dict, cv_result: dict, form_data, bank: list[dict], overrides: dict, leave_prefill: set[str] | None = None) -> dict:
    steps = parse_steps(form_data)
    country = job_country(job)
    fields = []
    for step in steps:
        heading = str(step.get("heading") or "")
        for field in step.get("fields") or []:
            fields.append(resolve_field(field, bank, cv_result["pdf"], heading, overrides, leave_prefill, country))

    answers = {}
    needs_review = []
    for item in fields:
        if item["status"] in ("AUTO", "FILE", "MANUAL") and item["answer"] is not None:
            answers[item["label"]] = item["answer"]
        elif item["status"] != "LEAVE_PREFILL":
            needs_review.append(item)

    cv_ok = Path(cv_result["pdf"]).exists()
    ready = bool(fields) and not needs_review and cv_ok
    warnings = list(cv_result.get("warnings", []))
    if not cv_ok:
        warnings.append(f"Selected CV PDF does not exist: {cv_result['pdf']}")
    if not fields:
        warnings.append("No Easy Apply form fields supplied.")
    if country is None:
        warnings.append(
            "Job country could not be determined; add `location` or `country` to the job record. "
            "Location-dependent answers were held for review rather than guessed."
        )

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "job": job,
        "country": country,
        "cv": cv_result,
        "ready": ready,
        "fields": fields,
        "answers": answers,
        "needs_review": needs_review,
        "follow_company": False,
        "warnings": warnings,
    }


def packet_to_markdown(packet: dict) -> str:
    job = packet["job"]
    cv = packet["cv"]
    lines = [
        "# LinkedIn Easy Apply packet",
        "",
        f"- **Generated:** {packet['generated_at']}",
        f"- **Job:** {job.get('title') or '(unknown title)'}",
        f"- **Company:** {job.get('company') or '(unknown company)'}",
        f"- **Job ID:** {job.get('job_id') or '(none)'}",
        f"- **URL:** {job.get('url') or '(none)'}",
        f"- **Job country:** {packet.get('country') or 'UNKNOWN — location-dependent answers held for review'}",
        f"- **CV variant:** `{cv['recommended']}` — {cv['label']}",
        f"- **CV PDF:** `{cv['pdf']}`",
        f"- **CV TXT:** `{cv['txt']}`",
        f"- **CV confidence:** {cv['confidence']:.0%} (manual override: {cv['manual_override']})",
        f"- **Ready to submit:** {'YES' if packet['ready'] else 'NO — resolve review items first'}",
        "",
        "## CV rationale",
    ]
    for name, score in cv.get("scores", {}).items():
        lines.append(f"- `{name}`: {score}")
    lines += ["", "## Form fields"]
    if not packet["fields"]:
        lines.append("_No form fields supplied._")
    for idx, item in enumerate(packet["fields"], 1):
        lines.append(f"### {idx}. {item['label']}")
        lines.append(f"- Step: {item['step'] or '-'} | Type: {item['type']} | Required: {'yes' if item['required'] else 'no'} | Status: **{item['status']}**")
        if item["answer"] is not None:
            lines.append(f"- Answer: `{item['answer']}`")
        if item["prefilled"]:
            lines.append(f"- LinkedIn prefill: `{item['prefilled']}`")
        if item["options"]:
            lines.append(f"- Options: {', '.join(item['options'])}")
        if item["note"]:
            lines.append(f"- Note: {item['note']}")
        lines.append("")
    if packet["needs_review"]:
        lines += ["## Needs review before submission"]
        for item in packet["needs_review"]:
            lines.append(f"- **{item['label']}** ({'required' if item['required'] else 'optional'}, {item['type']}) — {item['note'] or 'no confirmed answer'}")
    else:
        lines.append("## Needs review before submission")
        lines.append("- None.")
    if packet["warnings"]:
        lines += ["", "## Warnings"]
        for warning in packet["warnings"]:
            lines.append(f"- {warning}")
    lines += ["", "## Submit call shape (after approval)", "", "Use the `linkedin` MCP tool `submit_easy_apply` with:", "", "```json", json.dumps({
        "job_id": job.get("job_id"),
        "answers": packet["answers"],
        "follow_company": False,
        "confirm_submit": True,
    }, indent=2, ensure_ascii=False), "```", ""]
    return "\n".join(lines)


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-")[:80] or "job"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-file", help="JSON with job_id, title, company, url, description")
    parser.add_argument("--job-id")
    parser.add_argument("--title")
    parser.add_argument("--company")
    parser.add_argument("--url")
    parser.add_argument("--description-file")
    parser.add_argument("--description")
    parser.add_argument("--form-file", required=True, help="JSON result from linkedin get_easy_apply_form")
    parser.add_argument("--variant", help="Manual CV variant override")
    parser.add_argument("--answer-bank", default=str(DEFAULT_ANSWER_BANK))
    parser.add_argument("--preferences", default=str(DEFAULT_PREFERENCES))
    parser.add_argument("--overrides-file", help="JSON object mapping exact form label to answer")
    parser.add_argument("--override", action="append", default=[], help="LABEL=VALUE override (repeatable)")
    parser.add_argument("--leave-prefill", action="append", default=[], help="Exact form label to leave at LinkedIn's prefilled value (repeatable)")
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--json-output", action="store_true", help="Print packet JSON on stdout")
    args = parser.parse_args()

    job = {}
    if args.job_file:
        job.update(json.loads(Path(args.job_file).read_text(encoding="utf-8")))
    for key in ("job_id", "title", "company", "url"):
        val = getattr(args, key)
        if val is not None:
            job[key] = val
    if args.description is not None:
        job["description"] = args.description
    elif args.description_file:
        job["description"] = Path(args.description_file).read_text(encoding="utf-8")
    job.setdefault("description", "")

    blocked = match_blacklist(str(job.get("company") or ""), load_preferences(Path(args.preferences)))
    if blocked:
        print(
            f"BLOCKED: company {job.get('company')!r} matches blacklisted company "
            f"{blocked.get('name')!r} ({blocked.get('reason', 'blacklisted')}). No packet written.",
            file=sys.stderr,
        )
        return 2

    cv_result = recommend(job.get("description", ""), job.get("title", ""), load_variants(), manual_variant=args.variant)
    bank = load_answer_bank(Path(args.answer_bank))
    overrides = {}
    if args.overrides_file:
        overrides.update(json.loads(Path(args.overrides_file).read_text(encoding="utf-8")))
    for item in args.override:
        if "=" not in item:
            parser.error(f"--override must be LABEL=VALUE, got {item!r}")
        label, raw = item.split("=", 1)
        try:
            overrides[label] = json.loads(raw)
        except json.JSONDecodeError:
            overrides[label] = raw

    form_data = json.loads(Path(args.form_file).read_text(encoding="utf-8"))
    packet = build_packet(job, cv_result, form_data, bank, overrides, set(args.leave_prefill))

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = safe_name(str(job.get("job_id") or job.get("title") or "job"))
    json_path = out_dir / f"{stem}.packet.json"
    md_path = out_dir / f"{stem}.packet.md"
    json_path.write_text(json.dumps(packet, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    md_path.write_text(packet_to_markdown(packet) + "\n", encoding="utf-8")

    if args.json_output:
        print(json.dumps(packet, indent=2, ensure_ascii=False))
    else:
        print(f"Packet JSON: {json_path}")
        print(f"Packet MD:   {md_path}")
        print(f"CV:          {packet['cv']['recommended']} ({packet['cv']['confidence']:.0%} confidence)")
        print(f"Ready:       {'YES' if packet['ready'] else 'NO'}")
        print(f"Needs review: {len(packet['needs_review'])} field(s)")
        for item in packet["needs_review"]:
            print(f"  - {item['label']} [{item['status']}] {item['note']}".rstrip())
        for warning in packet["warnings"]:
            print(f"WARNING: {warning}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
