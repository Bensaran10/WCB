#!/usr/bin/env python3
"""Discover auditable WCB job turn IDs inside an exact execution window."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any


def parse_time(raw: str) -> datetime:
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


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


def contains(value: Any, needle: str) -> bool:
    try:
        return needle in json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return False


def collect_candidates(
    session_path: Path,
    job_id: str,
    after: datetime,
    before: datetime,
) -> list[dict[str, Any]]:
    turns: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    with session_path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            raw_timestamp = event.get("timestamp")
            timestamp = parse_time(str(raw_timestamp)) if raw_timestamp else None
            if timestamp is not None and timestamp > before:
                break
            payload = event.get("payload", {})
            if event.get("type") == "event_msg" and payload.get("type") == "task_started":
                current = None
                if timestamp is not None and after <= timestamp <= before:
                    current = {
                        "turn_id": str(payload.get("turn_id") or ""),
                        "started_at": timestamp.isoformat(),
                        "completed_at": None,
                        "has_job": False,
                    }
                    turns.append(current)
            if current is not None:
                current["has_job"] = current["has_job"] or contains(event, job_id)
            if event.get("type") == "event_msg" and payload.get("type") == "task_complete":
                if current is not None:
                    current["completed_at"] = timestamp.isoformat() if timestamp else None
                current = None
    return [
        turn
        for turn in turns
        if turn["turn_id"] and turn["has_job"] and turn["completed_at"]
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--session-map", required=True)
    parser.add_argument("--after", required=True)
    parser.add_argument("--before", required=True)
    parser.add_argument(
        "--cost-bucket-map",
        default="{}",
        help=(
            "Explicit JSON mapping of selected turn_id to normal_work, "
            "delta_repair, or incident_overhead. Unmapped turns are normal_work."
        ),
    )
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    after = parse_time(args.after)
    before = parse_time(args.before)
    if after > before:
        raise SystemExit("--after must be at or before --before")
    session_map = json.loads(args.session_map)
    if not isinstance(session_map, dict):
        raise SystemExit("--session-map must be a JSON object")
    explicit_buckets = json.loads(args.cost_bucket_map)
    if not isinstance(explicit_buckets, dict):
        raise SystemExit("--cost-bucket-map must be a JSON object")
    valid_buckets = {"normal_work", "delta_repair", "incident_overhead"}
    invalid_buckets = sorted(
        {str(value) for value in explicit_buckets.values()} - valid_buckets
    )
    if invalid_buckets:
        raise SystemExit(f"invalid cost buckets: {invalid_buckets}")

    turn_map: dict[str, list[str]] = {}
    bucket_map: dict[str, str] = {}
    evidence: dict[str, list[dict[str, Any]]] = {}
    seen: set[str] = set()
    duplicate_turn_ids: list[str] = []
    for station, raw_path in session_map.items():
        path = Path(str(raw_path)).expanduser()
        candidates = (
            collect_candidates(path, args.job_id, after, before)
            if path.is_file()
            else []
        )
        turn_map[str(station)] = []
        evidence[str(station)] = []
        for candidate in candidates:
            turn_id = candidate["turn_id"]
            if turn_id in seen:
                duplicate_turn_ids.append(turn_id)
                continue
            seen.add(turn_id)
            turn_map[str(station)].append(turn_id)
            bucket = str(explicit_buckets.get(turn_id, "normal_work"))
            bucket_map[turn_id] = bucket
            evidence[str(station)].append({
                "turn_id": turn_id,
                "started_at": candidate["started_at"],
                "completed_at": candidate["completed_at"],
                "bucket": bucket,
            })

    unknown_turn_ids = sorted(set(explicit_buckets) - seen)
    if unknown_turn_ids:
        raise SystemExit(
            "--cost-bucket-map contains turn IDs outside the selected execution "
            f"window: {unknown_turn_ids}"
        )

    result = {
        "schema_version": 2,
        "status": "PASS",
        "job_id": args.job_id,
        "execution_window": {"after": args.after, "before": args.before},
        "turn_id_map": turn_map,
        "cost_bucket_map": bucket_map,
        "evidence": evidence,
        "deduplicated_turn_ids": sorted(set(duplicate_turn_ids)),
        "selection_rule": "complete turn within exact window containing exact job_id; only an explicit turn_id bucket map may classify repair or incident cost",
    }
    output = Path(args.output)
    atomic_json(output, result)
    print(json.dumps({
        "status": "PASS",
        "job_id": args.job_id,
        "output": str(output),
        "unique_turns": len(seen),
        "deduplicated_turns": len(set(duplicate_turn_ids)),
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
