#!/usr/bin/env python3
"""Merge checksum-eligible prior WCB QC facts with a delta fact sheet."""

from __future__ import annotations

import argparse
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PROMPT_RE = re.compile(r"^Prompt([0-9]+)")
PASS_DECISIONS = {
    "PASS",
    "QC_PASS",
    "LANGUAGE_PASS",
    "NO_VISIBLE_TEXT_CONFIRMED",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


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


def prompt_from_row(row: dict[str, Any]) -> str:
    raw = row.get("prompt") or row.get("file") or row.get("filename")
    match = PROMPT_RE.match(str(raw or ""))
    if not match:
        raise ValueError(f"cannot identify Prompt from fact row: {raw!r}")
    return f"Prompt{int(match.group(1))}"


def fact_rows(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    raw = payload.get("images", payload.get("items"))
    if isinstance(raw, dict):
        rows = []
        for prompt, value in raw.items():
            if isinstance(value, dict):
                rows.append({"prompt": prompt, **value})
    elif isinstance(raw, list):
        rows = [row for row in raw if isinstance(row, dict)]
    else:
        raise ValueError("fact sheet must contain images or items")
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        prompt = prompt_from_row(row)
        if prompt in result:
            raise ValueError(f"duplicate fact row: {prompt}")
        result[prompt] = row
    return result


def row_sha(row: dict[str, Any]) -> str | None:
    value = row.get("sha256") or row.get("image_sha256")
    return str(value) if value else None


def row_decision(row: dict[str, Any]) -> str:
    return str(row.get("decision") or row.get("status") or "")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", required=True)
    parser.add_argument("--delta", required=True)
    parser.add_argument("--eligibility", required=True)
    parser.add_argument("--current-packet", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    previous = load_json(Path(args.previous).resolve())
    delta = load_json(Path(args.delta).resolve())
    eligibility = load_json(Path(args.eligibility).resolve())
    packet = load_json(Path(args.current_packet).resolve())
    job_id = packet.get("job_id")
    for label, payload in (
        ("previous", previous),
        ("delta", delta),
        ("eligibility", eligibility),
    ):
        if payload.get("job_id") != job_id:
            raise SystemExit(f"{label} job_id mismatch")
    if eligibility.get("status") == "FULL_RECHECK":
        reusable: list[str] = []
        inspect = packet.get("required_set", [])
    else:
        reusable = eligibility.get("reusable_prompts", [])
        inspect = eligibility.get("inspect_prompts", [])
    if not isinstance(reusable, list) or not isinstance(inspect, list):
        raise SystemExit("eligibility Prompt sets are invalid")

    prior_rows = fact_rows(previous)
    delta_rows = fact_rows(delta)
    current_items = packet.get("items", {})
    merged: list[dict[str, Any]] = []
    sources: dict[str, str] = {}
    for prompt in packet.get("required_set", []):
        current = current_items.get(prompt, {})
        current_sha = current.get("image_sha256")
        if prompt in reusable:
            row = prior_rows.get(prompt)
            if not row:
                raise SystemExit(f"{prompt}: reusable prior fact missing")
            if row_sha(row) != current_sha:
                raise SystemExit(f"{prompt}: reusable prior fact checksum mismatch")
            if row_decision(row) not in PASS_DECISIONS:
                raise SystemExit(f"{prompt}: reusable prior fact is not PASS")
            merged.append(row)
            sources[prompt] = "previous"
        elif prompt in inspect:
            row = delta_rows.get(prompt)
            if not row:
                raise SystemExit(f"{prompt}: delta fact missing")
            if row_sha(row) != current_sha:
                raise SystemExit(f"{prompt}: delta fact checksum mismatch")
            merged.append(row)
            sources[prompt] = "delta"
        else:
            raise SystemExit(f"{prompt}: not covered by eligibility")

    result = {
        **{
            key: value
            for key, value in delta.items()
            if key not in {"images", "items", "checked_at", "merged_at"}
        },
        "schema_version": max(
            int(previous.get("schema_version", 1)),
            int(delta.get("schema_version", 1)),
        ),
        "job_id": job_id,
        "workflow_version": packet.get("workflow_version"),
        "checked_at": now_iso(),
        "merge_mode": eligibility.get("status"),
        "fact_sources": sources,
        "images": merged,
    }
    atomic_json(Path(args.output).resolve(), result)
    print(json.dumps({
        "status": "PASS",
        "job_id": job_id,
        "output": str(Path(args.output).resolve()),
        "reused": reusable,
        "replaced": inspect,
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
