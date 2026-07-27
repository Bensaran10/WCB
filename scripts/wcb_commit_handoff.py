#!/usr/bin/env python3
"""Create one canonical semantic station result and advance its job atomically enough for handoff."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/wcb_factory.json"


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, text=True, capture_output=True, check=False)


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
    parser.add_argument("--facts-json")
    parser.add_argument("--workspace", default=str(ROOT))
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    args = parser.parse_args()

    result_command = [
        sys.executable,
        str(ROOT / "scripts/wcb_station_result.py"),
        "--job-card", args.job_card,
        "--station", args.station,
        "--status", args.status,
        "--done", args.done,
        "--missing", args.missing,
        "--blocked", args.blocked,
        "--next-action", args.next_action,
        "--preflight-result", args.preflight_result,
        "--workspace", args.workspace,
        "--config", args.config,
    ]
    for flag, value in (
        ("--manifest-path", args.manifest_path),
        ("--next-station", args.next_station),
        ("--facts-path", args.facts_path),
    ):
        if value:
            result_command.extend([flag, value])

    created = run(result_command)
    if created.returncode not in {0, 1}:
        sys.stderr.write(created.stderr or created.stdout)
        return created.returncode
    try:
        created_payload = json.loads(created.stdout)
        result_path = str(created_payload["result"])
    except (json.JSONDecodeError, KeyError) as exc:
        sys.stderr.write(f"invalid station-result response: {exc}\n{created.stdout}")
        return 2

    advance_command = [
        sys.executable,
        str(ROOT / "scripts/wcb_job_state.py"),
        "advance",
        "--job-card", args.job_card,
        "--result", result_path,
        "--workspace", args.workspace,
        "--config", args.config,
    ]
    if args.facts_json:
        advance_command.extend(["--facts-json", args.facts_json])
    advanced = run(advance_command)
    if advanced.returncode not in {0, 1}:
        sys.stderr.write(advanced.stderr or advanced.stdout)
        return advanced.returncode
    try:
        advanced_payload = json.loads(advanced.stdout)
    except json.JSONDecodeError as exc:
        sys.stderr.write(f"invalid job-state response: {exc}\n{advanced.stdout}")
        return 2

    print(json.dumps({
        "status": advanced_payload.get("status"),
        "result_status": created_payload.get("status"),
        "job_id": created_payload.get("job_id"),
        "station": args.station,
        "result_path": result_path,
        "next_station": created_payload.get("next_station"),
        "next_action": advanced_payload.get("next_action"),
    }, ensure_ascii=False, separators=(",", ":")))
    return 1 if created.returncode == 1 or advanced.returncode == 1 else 0


if __name__ == "__main__":
    raise SystemExit(main())
