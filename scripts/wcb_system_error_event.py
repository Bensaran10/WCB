#!/usr/bin/env python3
"""Record WCB station system-error start/recovery timestamps in job evidence."""

from __future__ import annotations

import argparse
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


EVENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_time(raw: str) -> datetime:
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


def load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON object required: {path}")
    return value


def atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def append_audit(card_path: Path, event: str, **facts: Any) -> None:
    audit_path = card_path.with_name("audit-events.ndjson")
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"at": now_iso(), "event": event, **facts}
    with audit_path.open("a", encoding="utf-8") as handle:
        handle.write(
            json.dumps(
                payload,
                ensure_ascii=False,
                separators=(",", ":"),
            )
            + "\n"
        )


def validate_event_id(raw: str) -> str:
    value = raw.strip()
    if not EVENT_ID_RE.fullmatch(value):
        raise SystemExit(
            "event-id may contain only letters, numbers, dot, underscore, "
            "colon, and hyphen"
        )
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "recover", "status"])
    parser.add_argument("--job-card", required=True)
    parser.add_argument("--event-id")
    parser.add_argument("--station")
    parser.add_argument("--at")
    parser.add_argument("--note")
    args = parser.parse_args()

    card_path = Path(args.job_card).resolve()
    card = load_json(card_path)
    job_id = str(card.get("job_id") or "")
    if not job_id:
        raise SystemExit("job card is missing job_id")
    facts = card.setdefault("state", {}).setdefault("facts", {})
    rows = facts.setdefault("system_error_events", [])
    if not isinstance(rows, list):
        raise SystemExit("system_error_events must be a list")

    if args.action == "status":
        print(json.dumps({
            "status": "PASS",
            "job_id": job_id,
            "system_error_events": rows,
        }, ensure_ascii=False, separators=(",", ":")))
        return 0

    if not args.event_id:
        raise SystemExit("--event-id is required")
    event_id = validate_event_id(args.event_id)
    timestamp_raw = args.at or now_iso()
    timestamp = parse_time(timestamp_raw)
    timestamp_iso = timestamp.isoformat().replace("+00:00", "Z")
    existing = next(
        (
            row
            for row in rows
            if isinstance(row, dict) and row.get("event_id") == event_id
        ),
        None,
    )

    if args.action == "start":
        station = str(args.station or "").strip()
        if not station:
            raise SystemExit("--station is required for start")
        if existing:
            if existing.get("station") != station:
                raise SystemExit("event-id already belongs to another station")
            status = "ALREADY_RECORDED"
        else:
            existing = {
                "event_id": event_id,
                "station": station,
                "started_at": timestamp_iso,
                "recovered_at": None,
                "duration_seconds": None,
                "note": args.note,
            }
            rows.append(existing)
            atomic_json(card_path, card)
            append_audit(
                card_path,
                "SYSTEM_ERROR",
                event_id=event_id,
                station=station,
                started_at=timestamp_iso,
                note=args.note,
            )
            status = "RECORDED"
    else:
        if not existing:
            raise SystemExit(f"system-error event is missing: {event_id}")
        if existing.get("recovered_at"):
            if existing.get("recovered_at") != timestamp_iso and args.at:
                raise SystemExit(
                    "system-error event was already recovered at another time"
                )
            status = "ALREADY_RECORDED"
        else:
            started = parse_time(str(existing["started_at"]))
            if timestamp < started:
                raise SystemExit("recovery time cannot be before start time")
            existing["recovered_at"] = timestamp_iso
            existing["duration_seconds"] = round(
                (timestamp - started).total_seconds(),
                3,
            )
            if args.note:
                existing["recovery_note"] = args.note
            atomic_json(card_path, card)
            append_audit(
                card_path,
                "SYSTEM_ERROR_RECOVERED",
                event_id=event_id,
                station=existing.get("station"),
                recovered_at=timestamp_iso,
                duration_seconds=existing["duration_seconds"],
                note=args.note,
            )
            status = "RECORDED"

    print(json.dumps({
        "status": status,
        "job_id": job_id,
        "event": existing,
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
