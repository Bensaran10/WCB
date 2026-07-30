#!/usr/bin/env python3
"""Create one canonical semantic station result and advance its job atomically enough for handoff."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from wcb_station_queue import reserve_next


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/wcb_factory.json"


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, text=True, capture_output=True, check=False)


def load_object(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON object required: {path}")
    return value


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

    workspace = Path(args.workspace).resolve()
    config = load_object(Path(args.config).resolve())
    job_card_path = Path(args.job_card)
    if not job_card_path.is_absolute():
        job_card_path = workspace / job_card_path
    committed_result_path = str(
        advanced_payload.get("committed_result_path") or result_path
    )
    result_file = Path(committed_result_path)
    if not result_file.is_absolute():
        result_file = workspace / result_file
    next_station = created_payload.get("next_station")
    automatic_export = None
    automatic_export_failed = False
    if (
        next_station == "MCP_WEBP_EXPORT"
        and args.station == "Agent04"
        and created_payload.get("status")
        in {
            "QC_PASS_READY_FOR_WEBP_EXPORT",
            "PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT",
        }
    ):
        exported = run([
            sys.executable,
            str(ROOT / "scripts/wcb_prompt_export_dispatch.py"),
            "--job-card", str(job_card_path.resolve()),
            "--agent04-result", str(result_file.resolve()),
            "--workspace", str(workspace),
            "--config", str(Path(args.config).resolve()),
        ])
        if exported.returncode != 0:
            automatic_export_failed = True
            automatic_export = {
                "status": "AUTOMATIC_EXPORT_BLOCKED",
                "error": (exported.stderr or exported.stdout).strip(),
                "retry_owner": "AUTOMATIC_PROMPT_EXPORT_SCRIPT",
                "agent04_result_snapshot": str(result_file.resolve()),
            }
        else:
            try:
                automatic_export = json.loads(exported.stdout)
            except json.JSONDecodeError as exc:
                automatic_export_failed = True
                automatic_export = {
                    "status": "AUTOMATIC_EXPORT_BLOCKED",
                    "error": (
                        f"invalid automatic export response: {exc}; "
                        f"{exported.stdout}"
                    ),
                    "retry_owner": "AUTOMATIC_PROMPT_EXPORT_SCRIPT",
                    "agent04_result_snapshot": str(result_file.resolve()),
                }

    registry = config.get("registered_station_tasks", {})
    station_spec = registry.get(next_station, {})
    sendable_dispatches: list[dict] = []
    queue_events: list[dict] = []
    if automatic_export is not None:
        dispatch = {
            "mode": (
                "AUTOMATIC_SCRIPT_BLOCKED"
                if automatic_export_failed
                else "AUTOMATIC_SCRIPT"
            ),
            "station": "MCP_WEBP_EXPORT",
            "thread_id": None,
            "job_id": created_payload.get("job_id"),
            "job_card": str(job_card_path.resolve()),
            "result_path": str(result_file.resolve()),
            "message": None,
            "automatic_export": automatic_export,
        }
    elif (
        next_station
        and isinstance(station_spec, dict)
        and station_spec.get("thread_id")
    ):
        reservation = reserve_next(
            workspace=workspace,
            config=config,
            station=str(next_station),
        )
        queue_events.append(reservation)
        selected = reservation.get("dispatch")
        if isinstance(selected, dict):
            sendable_dispatches.append(selected)
        if (
            isinstance(selected, dict)
            and selected.get("job_id") == created_payload.get("job_id")
        ):
            dispatch = selected
        else:
            dispatch = {
                "mode": "QUEUED_REGISTERED_STATION",
                "queue_status": reservation["status"],
                "station": next_station,
                "thread_id": None,
                "job_id": created_payload.get("job_id"),
                "job_card": str(job_card_path.resolve()),
                "result_path": str(result_file.resolve()),
                "message": None,
            }
    elif next_station:
        dispatch = {
            "mode": "DETERMINISTIC_NODE",
            "station": next_station,
            "thread_id": None,
            "job_id": created_payload.get("job_id"),
            "job_card": str(job_card_path.resolve()),
            "result_path": str(result_file.resolve()),
            "message": {
                "job_id": created_payload.get("job_id"),
                "job_card": str(job_card_path.resolve()),
                "result_path": str(result_file.resolve()),
            },
        }
        sendable_dispatches.append(dispatch)
    else:
        dispatch = {
            "mode": "NONE",
            "station": None,
            "thread_id": None,
            "job_id": created_payload.get("job_id"),
            "job_card": str(job_card_path.resolve()),
            "result_path": str(result_file.resolve()),
            "message": None,
        }

    released_spec = registry.get(args.station, {})
    if (
        isinstance(released_spec, dict)
        and released_spec.get("thread_id")
        and args.station != next_station
    ):
        released = reserve_next(
            workspace=workspace,
            config=config,
            station=args.station,
        )
        queue_events.append(released)
        released_dispatch = released.get("dispatch")
        if (
            isinstance(released_dispatch, dict)
            and all(
                row.get("wake_id") != released_dispatch.get("wake_id")
                for row in sendable_dispatches
            )
        ):
            sendable_dispatches.append(released_dispatch)
    print(json.dumps({
        "status": advanced_payload.get("status"),
        "result_status": created_payload.get("status"),
        "job_id": created_payload.get("job_id"),
        "station": args.station,
        "result_path": committed_result_path,
        "next_station": next_station,
        "next_action": advanced_payload.get("next_action"),
        "dispatch": dispatch,
        "dispatches": sendable_dispatches,
        "queue_events": queue_events,
        "automatic_export": automatic_export,
        "coordination_owner": "DETERMINISTIC_DISPATCH_ENVELOPE",
        "agent00_routine_read_required": False,
    }, ensure_ascii=False, separators=(",", ":")))
    return (
        1
        if (
            created.returncode == 1
            or advanced.returncode == 1
            or automatic_export_failed
        )
        else 0
    )


if __name__ == "__main__":
    raise SystemExit(main())
