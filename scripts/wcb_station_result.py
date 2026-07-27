#!/usr/bin/env python3
"""Write a schema-shaped compact WCB station-result.json."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/wcb_factory.json"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def load_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON object required: {path}")
    return value


def parse_list(value: str | None) -> list[str]:
    if not value or value.lower() == "none":
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def is_blocking_status(status: str) -> bool:
    upper = status.upper()
    return upper == "STOP" or "BLOCKED" in upper


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-card", required=True)
    parser.add_argument("--station", required=True)
    parser.add_argument("--status", required=True)
    parser.add_argument("--done", default="none")
    parser.add_argument("--missing", default="none")
    parser.add_argument("--blocked", default="none")
    parser.add_argument("--manifest-path")
    parser.add_argument("--next-station")
    parser.add_argument("--next-action", required=True)
    parser.add_argument("--preflight-result", default="NOT_APPLICABLE")
    parser.add_argument("--facts-path")
    parser.add_argument("--output", help="Optional; must equal the canonical config path")
    parser.add_argument("--workspace", default=str(ROOT))
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    args = parser.parse_args()

    card = load_object(Path(args.job_card))
    job_id = card["job_id"]
    required_set = card["required_set"]
    done = parse_list(args.done)
    missing = parse_list(args.missing)
    blocked = parse_list(args.blocked)
    known = set(required_set)
    for label, values in (("done", done), ("missing", missing)):
        unknown = sorted(set(values) - known)
        if unknown:
            raise SystemExit(f"{label} contains items outside required_set: {','.join(unknown)}")
    if blocked and "PASS" in args.status:
        raise SystemExit("PASS status cannot contain blocked items")

    workspace = Path(args.workspace).resolve()
    config = load_object(Path(args.config))
    result_paths = config.get("station_result_paths", {})
    template = result_paths.get(args.station)
    if not template:
        raise SystemExit(f"station has no canonical result path: {args.station}")
    canonical_output = (workspace / template.format(job_id=job_id)).resolve()
    output = Path(args.output).resolve() if args.output else canonical_output
    if output != canonical_output:
        raise SystemExit(
            f"station-result path mismatch: expected={canonical_output} actual={output}"
        )
    try:
        relative_output = output.relative_to(workspace / "jobs")
    except ValueError as exc:
        raise SystemExit("station-result output must be under workspace/jobs") from exc
    if job_id not in relative_output.parts and job_id not in output.name:
        raise SystemExit("station-result output must contain the job_id scope")
    payload = {
        "schema_version": 1,
        "workflow_version": card.get("workflow_version") or config.get("workflow_version"),
        "status": args.status,
        "job_id": job_id,
        "station": args.station,
        "required_set": required_set,
        "done": done,
        "missing": missing,
        "blocked": blocked,
        "manifest_path": args.manifest_path,
        "next_station": args.next_station,
        "next_action": args.next_action,
        "created_at": now_iso(),
        "preflight_result": args.preflight_result,
        "facts_path": args.facts_path,
    }
    atomic_json(output, payload)
    print(json.dumps({
        "status": payload["status"],
        "job_id": job_id,
        "station": args.station,
        "result": str(output),
        "next_station": args.next_station,
    }, ensure_ascii=False, separators=(",", ":")))
    return 1 if is_blocking_status(args.status) else 0


if __name__ == "__main__":
    raise SystemExit(main())
