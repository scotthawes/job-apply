#!/usr/bin/env python3
"""Small local SQLite tracker for LinkedIn Easy Apply applications."""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "applications.sqlite"
VALID_STATUSES = ["drafted", "approved", "submitted", "skipped", "error", "external"]


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS applications (
            job_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            company TEXT NOT NULL,
            url TEXT,
            variant TEXT,
            status TEXT NOT NULL,
            packet_path TEXT,
            notes TEXT,
            answers_json TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            submitted_at TEXT
        )
        """
    )
    conn.commit()
    return conn


def row_to_dict(row: sqlite3.Row) -> dict:
    return dict(row)


def cmd_add(args: argparse.Namespace) -> int:
    conn = connect(Path(args.db))
    now = utc_now()
    existing = conn.execute("SELECT * FROM applications WHERE job_id = ?", (args.job_id,)).fetchone()
    if existing:
        print(f"ERROR: job_id {args.job_id} already exists (status={existing['status']}). Use update to change it.", file=sys.stderr)
        return 1
    if args.status not in VALID_STATUSES:
        print(f"ERROR: invalid status {args.status}; choose from {', '.join(VALID_STATUSES)}", file=sys.stderr)
        return 1
    answers_json = None
    if args.answers_file:
        answers_json = Path(args.answers_file).read_text(encoding="utf-8")
    submitted_at = now if args.status == "submitted" else None
    conn.execute(
        """
        INSERT INTO applications (job_id, title, company, url, variant, status, packet_path, notes, answers_json, created_at, updated_at, submitted_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (args.job_id, args.title, args.company, args.url, args.variant, args.status, args.packet, args.notes, answers_json, now, now, submitted_at),
    )
    conn.commit()
    print(f"Added {args.job_id}: {args.title} @ {args.company} [{args.status}]")
    return 0


def cmd_update(args: argparse.Namespace) -> int:
    conn = connect(Path(args.db))
    existing = conn.execute("SELECT * FROM applications WHERE job_id = ?", (args.job_id,)).fetchone()
    if not existing:
        print(f"ERROR: no application for job_id {args.job_id}", file=sys.stderr)
        return 1
    updates = []
    params: list = []
    if args.status:
        if args.status not in VALID_STATUSES:
            print(f"ERROR: invalid status {args.status}", file=sys.stderr)
            return 1
        updates.append("status = ?")
        params.append(args.status)
    if args.notes is not None:
        updates.append("notes = ?")
        params.append(args.notes)
    if args.packet is not None:
        updates.append("packet_path = ?")
        params.append(args.packet)
    if args.variant is not None:
        updates.append("variant = ?")
        params.append(args.variant)
    if args.answers_file is not None:
        updates.append("answers_json = ?")
        params.append(Path(args.answers_file).read_text(encoding="utf-8"))
    if args.status == "submitted":
        updates.append("submitted_at = COALESCE(submitted_at, ?)")
        params.append(utc_now())
    if not updates:
        print("Nothing to update.")
        return 0
    updates.append("updated_at = ?")
    params.append(utc_now())
    params.append(args.job_id)
    conn.execute(f"UPDATE applications SET {', '.join(updates)} WHERE job_id = ?", params)
    conn.commit()
    print(f"Updated {args.job_id}: status={args.status or existing['status']}")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    conn = connect(Path(args.db))
    row = conn.execute("SELECT * FROM applications WHERE job_id = ?", (args.job_id,)).fetchone()
    if not row:
        print(f"No application for job_id {args.job_id}", file=sys.stderr)
        return 1
    print(json.dumps(row_to_dict(row), indent=2, ensure_ascii=False))
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    conn = connect(Path(args.db))
    sql = "SELECT job_id, title, company, variant, status, submitted_at, url FROM applications"
    params: list = []
    if args.status:
        sql += " WHERE status = ?"
        params.append(args.status)
    sql += " ORDER BY updated_at DESC"
    rows = conn.execute(sql, params).fetchall()
    if args.json:
        print(json.dumps([row_to_dict(r) for r in rows], indent=2, ensure_ascii=False))
        return 0
    if not rows:
        print("No applications tracked yet.")
        return 0
    for r in rows:
        print(f"{r['job_id']}\t{r['status']}\t{r['variant'] or '-'}\t{r['title']} @ {r['company']}\t{r['url'] or ''}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    conn = connect(Path(args.db))
    row = conn.execute("SELECT job_id, status, title, company, submitted_at FROM applications WHERE job_id = ?", (args.job_id,)).fetchone()
    if not row:
        print(f"Not tracked: {args.job_id}")
        return 1
    print(f"Tracked: {args.job_id} status={row['status']} title={row['title']} company={row['company']} submitted_at={row['submitted_at']}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    conn = connect(Path(args.db))
    rows = conn.execute("SELECT * FROM applications ORDER BY created_at").fetchall()
    data = [row_to_dict(r) for r in rows]
    if args.format == "json":
        out = json.dumps(data, indent=2, ensure_ascii=False)
    else:
        fields = ["job_id", "title", "company", "url", "variant", "status", "packet_path", "notes", "created_at", "updated_at", "submitted_at"]
        lines = []
        from io import StringIO
        buf = StringIO()
        writer = csv.DictWriter(buf, fieldnames=fields)
        writer.writeheader()
        for row in data:
            writer.writerow({k: row.get(k) for k in fields})
        out = buf.getvalue()
    if args.output:
        Path(args.output).write_text(out, encoding="utf-8")
        print(f"Exported {len(data)} applications to {args.output}")
    else:
        print(out, end="")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB), help="SQLite database path")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("add", help="Add a new application record")
    p.add_argument("--job-id", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--company", required=True)
    p.add_argument("--url")
    p.add_argument("--variant")
    p.add_argument("--status", default="drafted")
    p.add_argument("--packet")
    p.add_argument("--notes")
    p.add_argument("--answers-file")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("update", help="Update an application")
    p.add_argument("--job-id", required=True)
    p.add_argument("--status")
    p.add_argument("--notes")
    p.add_argument("--packet")
    p.add_argument("--variant")
    p.add_argument("--answers-file")
    p.set_defaults(func=cmd_update)

    p = sub.add_parser("show", help="Show one application")
    p.add_argument("--job-id", required=True)
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("list", help="List applications")
    p.add_argument("--status")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("check", help="Check whether a job is already tracked")
    p.add_argument("--job-id", required=True)
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("export", help="Export all applications")
    p.add_argument("--format", choices=["csv", "json"], default="csv")
    p.add_argument("--output")
    p.set_defaults(func=cmd_export)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
