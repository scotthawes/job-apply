#!/usr/bin/env python3
"""Prepare approval packets for a batch of LinkedIn jobs.

Input manifest: JSON list of jobs, or {"jobs": [...]}.
Each job: job_id (or url), title, company, url, description (or description_file),
optional variant override.

The script:
- deduplicates by job_id and normalised company+title
- enforces the company blacklist (Howden by default)
- skips jobs already in the tracker
- writes jobs/<id>.json and <id>.txt under data/
- builds a packet for each job whose form JSON exists at data/forms/<id>.json
- leaves jobs without a form as needs_form for the agent to fetch

It never contacts LinkedIn and never submits.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from apply_packet import build_packet, job_country, load_answer_bank, packet_to_markdown
from check_company import load_preferences, match_blacklist, match_title_exclusion
from pick_cv import load_variants, recommend

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA = ROOT / "data"
DEFAULT_PACKETS = ROOT / "packets"
DEFAULT_TRACKER_DB = ROOT / "data" / "applications.sqlite"


def normalize(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", (value or "").lower())).strip()


def derive_job_id(job: dict) -> str:
    if job.get("job_id"):
        return str(job["job_id"])
    url = str(job.get("url") or "")
    m = re.search(r"/jobs/view/(\d+)", url)
    return m.group(1) if m else ""


def tracked_job_ids(db_path: Path) -> dict[str, str]:
    if not db_path.exists():
        return {}
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from tracker import connect

    conn = connect(db_path)
    rows = conn.execute("SELECT job_id, status FROM applications").fetchall()
    return {r["job_id"]: r["status"] for r in rows}


def load_manifest(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("jobs"), list):
        return data["jobs"]
    if isinstance(data, list):
        return data
    raise ValueError("manifest must be a JSON list or an object with a jobs list")


def prepare(manifest_path: Path, data_dir: Path, packets_dir: Path, tracker_db: Path, leave_prefill: list[str], answer_bank_path: Path | None = None) -> dict:
    prefs = load_preferences()
    bank = load_answer_bank(answer_bank_path or ROOT / "config" / "answer_bank.json")
    config = load_variants()
    tracked = tracked_job_ids(tracker_db)
    jobs = load_manifest(manifest_path)

    jobs_dir = data_dir / "jobs"
    forms_dir = data_dir / "forms"
    jobs_dir.mkdir(parents=True, exist_ok=True)
    forms_dir.mkdir(parents=True, exist_ok=True)
    packets_dir.mkdir(parents=True, exist_ok=True)

    seen_ids: set[str] = set()
    seen_keys: set[str] = set()
    summary = []

    for raw in jobs:
        job = dict(raw)
        job_id = derive_job_id(job)
        if not job_id:
            summary.append({"job_id": "", "status": "invalid", "reason": "missing job_id/url"})
            continue
        job["job_id"] = job_id
        job.setdefault("url", f"https://www.linkedin.com/jobs/view/{job_id}/")
        job.setdefault("title", "")
        job.setdefault("company", "")

        if "description_file" in job and job["description_file"] and "description" not in job:
            job["description"] = Path(job["description_file"]).read_text(encoding="utf-8")
        job.setdefault("description", "")

        key = f"{normalize(str(job.get('company')))}|{normalize(str(job.get('title')))}"
        if job_id in seen_ids or (key in seen_keys and key != "|"):
            summary.append({"job_id": job_id, "status": "duplicate_in_batch", "title": job.get("title"), "company": job.get("company")})
            continue
        seen_ids.add(job_id)
        if key != "|":
            seen_keys.add(key)

        excluded_title = match_title_exclusion(str(job.get("title") or ""), prefs)
        if excluded_title:
            summary.append({
                "job_id": job_id,
                "status": "blocked",
                "title": job.get("title"),
                "company": job.get("company"),
                "reason": f"excluded title pattern: {excluded_title} (no senior/principal/staff/lead data-science or ML roles)",
            })
            continue

        blocked = match_blacklist(str(job.get("company") or ""), prefs)
        if blocked:
            summary.append({
                "job_id": job_id,
                "status": "blocked",
                "title": job.get("title"),
                "company": job.get("company"),
                "reason": f"blacklisted: {blocked.get('name')} ({blocked.get('reason', 'blacklisted')})",
            })
            continue

        tracked_status = tracked.get(job_id)
        if tracked_status:
            summary.append({
                "job_id": job_id,
                "status": "already_tracked",
                "tracked_status": tracked_status,
                "title": job.get("title"),
                "company": job.get("company"),
            })
            continue

        # Persist clean job files for later steps.
        clean_job = {
            "job_id": job_id,
            "title": job.get("title", ""),
            "company": job.get("company", ""),
            "url": job.get("url", ""),
            "description": job.get("description", ""),
        }
        if job.get("location"):
            clean_job["location"] = job["location"]
        if job.get("country"):
            clean_job["country"] = job["country"]
        if not clean_job.get("country"):
            inferred = job_country(clean_job)
            if inferred:
                clean_job["country"] = inferred
        if job.get("variant"):
            clean_job["variant"] = job["variant"]
        (jobs_dir / f"{job_id}.json").write_text(json.dumps(clean_job, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        (jobs_dir / f"{job_id}.txt").write_text(str(job.get("description", "")), encoding="utf-8")

        form_path = forms_dir / f"{job_id}.json"
        if not form_path.exists():
            rec = recommend(str(job.get("description", "")), str(job.get("title", "")), config, manual_variant=job.get("variant"))
            summary.append({
                "job_id": job_id,
                "status": "needs_form",
                "title": job.get("title"),
                "company": job.get("company"),
                "country": clean_job.get("country"),
                "location": clean_job.get("location", ""),
                "variant": rec["recommended"],
                "confidence": rec["confidence"],
                "url": job.get("url"),
            })
            continue

        form_data = json.loads(form_path.read_text(encoding="utf-8"))
        rec = recommend(str(job.get("description", "")), str(job.get("title", "")), config, manual_variant=job.get("variant"))
        packet = build_packet(
            clean_job,
            rec,
            form_data,
            bank,
            {},
            set(leave_prefill),
        )
        (packets_dir / f"{job_id}.packet.json").write_text(json.dumps(packet, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        (packets_dir / f"{job_id}.packet.md").write_text(packet_to_markdown(packet) + "\n", encoding="utf-8")
        summary.append({
            "job_id": job_id,
            "status": "ready" if packet["ready"] else "needs_review",
            "title": job.get("title"),
            "company": job.get("company"),
            "variant": rec["recommended"],
            "confidence": rec["confidence"],
            "country": packet.get("country"),
            "location": clean_job.get("location", ""),
            "needs_review": [item["label"] for item in packet["needs_review"]],
            "url": job.get("url"),
        })

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "counts": {
            status: sum(1 for item in summary if item.get("status") == status)
            for status in sorted({item.get("status", "") for item in summary})
        },
        "jobs": summary,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, help="JSON manifest of jobs to prepare")
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA))
    parser.add_argument("--packets-dir", default=str(DEFAULT_PACKETS))
    parser.add_argument("--tracker-db", default=str(DEFAULT_TRACKER_DB))
    parser.add_argument("--leave-prefill", action="append", default=[], help="Exact form label to leave at LinkedIn prefill (repeatable)")
    parser.add_argument("--answer-bank", help="Answer bank JSON path (default: config/answer_bank.json)")
    parser.add_argument("--output", help="Write summary JSON here (default stdout)")
    args = parser.parse_args()

    result = prepare(
        Path(args.manifest),
        Path(args.data_dir),
        Path(args.packets_dir),
        Path(args.tracker_db),
        args.leave_prefill,
        Path(args.answer_bank) if args.answer_bank else None,
    )
    out = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output:
        Path(args.output).write_text(out + "\n", encoding="utf-8")
        print(f"Wrote batch summary to {args.output}")
    else:
        print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
