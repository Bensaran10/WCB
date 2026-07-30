#!/usr/bin/env python3
"""Filesystem-backed FIFO reservations for registered WCB stations."""

from __future__ import annotations

import fcntl
import json
import os
import argparse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


TERMINAL_EXACT = {
    "FINAL_DONE",
    "STOP",
    "BLOCKED",
    "CANCELLED_USER_DELETE",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON object required: {path}")
    return value


def is_terminal(status: str) -> bool:
    upper = status.upper()
    return (
        upper in TERMINAL_EXACT
        or upper.startswith("FINAL_DONE")
        or upper.startswith("CANCELLED_USER_DELETE")
    )


def report_root(workspace: Path) -> Path:
    return workspace / "jobs/Project Manager/Report ประจำวัน"


def audit_path(card_path: Path) -> Path:
    return card_path.with_name("audit-events.ndjson")


def card_paths(workspace: Path) -> list[Path]:
    root = report_root(workspace)
    return sorted(root.glob("*/job-card.json")) if root.is_dir() else []


def load_events(card_path: Path) -> list[dict[str, Any]]:
    path = audit_path(card_path)
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if not line.strip():
                continue
            value = json.loads(line)
            if isinstance(value, dict):
                rows.append(value)
    return rows


def lifecycle(events: list[dict[str, Any]], station: str) -> dict[str, Any]:
    indexes: dict[str, int | None] = {
        "STATION_DISPATCHED": None,
        "STATION_WAKE_ISSUED": None,
        "STATION_STARTED": None,
        "STATION_RESULT": None,
        "STATION_WAKE_TIMEOUT": None,
    }
    selected: dict[str, dict[str, Any] | None] = {
        key: None for key in indexes
    }
    for index, event in enumerate(events):
        if event.get("station") != station:
            continue
        name = str(event.get("event") or "")
        if name in indexes:
            indexes[name] = index
            selected[name] = event

    dispatch_index = indexes["STATION_DISPATCHED"]
    wake_index = indexes["STATION_WAKE_ISSUED"]
    start_index = indexes["STATION_STARTED"]
    result_index = indexes["STATION_RESULT"]
    timeout_index = indexes["STATION_WAKE_TIMEOUT"]
    has_open_dispatch = dispatch_index is not None and (
        result_index is None or dispatch_index > result_index
    )
    reservation_open = bool(
        has_open_dispatch
        and wake_index is not None
        and wake_index > dispatch_index
        and (timeout_index is None or wake_index > timeout_index)
        and (start_index is None or wake_index > start_index)
    )
    execution_open = bool(
        has_open_dispatch
        and start_index is not None
        and start_index > dispatch_index
        and (result_index is None or start_index > result_index)
    )
    queued = bool(
        has_open_dispatch
        and not reservation_open
        and not execution_open
    )
    return {
        "queued": queued,
        "reservation_open": reservation_open,
        "execution_open": execution_open,
        "dispatch": selected["STATION_DISPATCHED"],
        "wake": selected["STATION_WAKE_ISSUED"],
        "start": selected["STATION_STARTED"],
        "result": selected["STATION_RESULT"],
        "timeout": selected["STATION_WAKE_TIMEOUT"],
    }


def append_event(card_path: Path, payload: dict[str, Any]) -> None:
    path = audit_path(card_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        handle.seek(0, os.SEEK_END)
        handle.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def station_occupancy(
    workspace: Path,
    station: str,
) -> dict[str, Any] | None:
    for path in card_paths(workspace):
        try:
            card = load_json(path)
            state = card.get("state", {})
            status = str(state.get("status") or "")
            if is_terminal(status):
                continue
            life = lifecycle(load_events(path), station)
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if life["execution_open"] or life["reservation_open"]:
            return {
                "job_id": str(card.get("job_id") or path.parent.name),
                "status": status,
                "station": station,
                "mode": (
                    "EXECUTING"
                    if life["execution_open"]
                    else "WAKE_RESERVED"
                ),
                "card_path": str(path),
                "wake_id": (
                    str((life["wake"] or {}).get("wake_id") or "")
                    if life["reservation_open"]
                    else None
                ),
                "wake_at": (
                    str((life["wake"] or {}).get("at") or "")
                    if life["reservation_open"]
                    else None
                ),
            }
    return None


def queued_cards(
    workspace: Path,
    station: str,
    config: dict[str, Any],
    allowed_job_ids: set[str] | None = None,
) -> list[tuple[str, Path, dict[str, Any]]]:
    rows: list[tuple[str, Path, dict[str, Any]]] = []
    for path in card_paths(workspace):
        try:
            card = load_json(path)
            state = card.get("state", {})
            job_id = str(card.get("job_id") or path.parent.name)
            if allowed_job_ids is not None and job_id not in allowed_job_ids:
                continue
            if state.get("current_station") != station:
                continue
            if is_terminal(str(state.get("status") or "")):
                continue
            life = lifecycle(load_events(path), station)
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if not life["queued"]:
            continue
        dispatch_at = str((life["dispatch"] or {}).get("at") or card.get("created_at") or "")
        rows.append((dispatch_at, path, card))
    lanes = config.get("station_queue", {}).get("queue_lanes", {})
    lane_priority = (
        {"PRODUCTION": 0, "REPAIR": 1}
        if isinstance(lanes, dict) and lanes
        else {}
    )

    def queue_lane(card: dict[str, Any]) -> str:
        subset = card.get("state", {}).get("active_prompt_subset")
        return "REPAIR" if isinstance(subset, dict) and subset else "PRODUCTION"

    rows.sort(
        key=lambda row: (
            lane_priority.get(queue_lane(row[2]), 0),
            row[0],
            str(row[1]),
        )
    )
    return rows


def build_dispatch(
    *,
    workspace: Path,
    config: dict[str, Any],
    station: str,
    card_path: Path,
    card: dict[str, Any],
    wake_id: str,
) -> dict[str, Any]:
    spec = config.get("registered_station_tasks", {}).get(station, {})
    if not isinstance(spec, dict) or not spec.get("thread_id"):
        raise ValueError(f"registered station thread is missing: {station}")
    job_id = str(card["job_id"])
    result_template = config.get("station_result_paths", {}).get(station)
    expected_result = (
        workspace / str(result_template).format(job_id=job_id)
        if isinstance(result_template, str) and result_template
        else None
    )
    previous_result = card.get("state", {}).get("latest_result")
    return {
        "mode": "REGISTERED_STATION",
        "queue_status": "WAKE_RESERVED",
        "wake_id": wake_id,
        "station": station,
        "job_id": job_id,
        "thread_id": spec["thread_id"],
        "job_card": str(card_path.resolve()),
        "result_path": previous_result,
        "expected_result_path": (
            str(expected_result.resolve()) if expected_result is not None else None
        ),
        "message": {
            "job_id": job_id,
            "job_card": str(card_path.resolve()),
            "result_path": previous_result,
            "wake_id": wake_id,
        },
    }


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("queue timestamps must include a timezone")
    return parsed.astimezone(timezone.utc)


def wake_timeout(
    busy: dict[str, Any],
    config: dict[str, Any],
    *,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    policy = config.get("station_queue", {})
    seconds = int(policy.get("wake_ack_timeout_seconds") or 0)
    if busy.get("mode") != "WAKE_RESERVED" or seconds <= 0:
        return None
    wake_at = str(busy.get("wake_at") or "")
    if not wake_at:
        return None
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    age_seconds = max(0, int((current - parse_time(wake_at)).total_seconds()))
    if age_seconds < seconds:
        return None
    return {
        "status": "WAKE_ACK_TIMEOUT",
        "station": busy["station"],
        "job_id": busy["job_id"],
        "wake_id": busy.get("wake_id"),
        "wake_at": wake_at,
        "age_seconds": age_seconds,
        "timeout_seconds": seconds,
        "pm_verification_required": True,
        "automatic_requeue_allowed": False,
        "card_path": busy["card_path"],
    }


def reserve_next(
    *,
    workspace: Path,
    config: dict[str, Any],
    station: str,
    allowed_job_ids: set[str] | None = None,
    commit: bool = True,
) -> dict[str, Any]:
    if not commit:
        busy = station_occupancy(workspace, station)
        if busy is not None:
            timeout = wake_timeout(busy, config)
            if timeout is not None:
                return timeout
            return {"status": "BUSY", "station": station, "busy": busy}
        queued = queued_cards(
            workspace,
            station,
            config,
            allowed_job_ids=allowed_job_ids,
        )
        if not queued:
            return {"status": "EMPTY", "station": station}
        _, selected_path, selected_card = queued[0]
        wake_id = f"{station}:{selected_card['job_id']}:{now_iso()}"
        return {
            "status": "PREVIEW",
            "station": station,
            "dispatch": build_dispatch(
                workspace=workspace,
                config=config,
                station=station,
                card_path=selected_path,
                card=selected_card,
                wake_id=wake_id,
            ),
        }
    lock_path = (
        workspace
        / "jobs/Project Manager/Station Queue"
        / f"{station}.lock"
    )
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        busy = station_occupancy(workspace, station)
        if busy is not None:
            timeout = wake_timeout(busy, config)
            result = (
                timeout
                if timeout is not None
                else {"status": "BUSY", "station": station, "busy": busy}
            )
        else:
            queued = queued_cards(
                workspace,
                station,
                config,
                allowed_job_ids=allowed_job_ids,
            )
            if not queued:
                result = {"status": "EMPTY", "station": station}
            else:
                _, selected_path, selected_card = queued[0]
                wake_id = (
                    f"{station}:{selected_card['job_id']}:"
                    f"{now_iso()}"
                )
                append_event(
                    selected_path,
                    {
                        "at": now_iso(),
                        "event": "STATION_WAKE_ISSUED",
                        "station": station,
                        "status": "WAKE_RESERVED",
                        "wake_id": wake_id,
                    },
                )
                result = {
                    "status": "RESERVED",
                    "station": station,
                    "dispatch": build_dispatch(
                        workspace=workspace,
                        config=config,
                        station=station,
                        card_path=selected_path,
                        card=selected_card,
                        wake_id=wake_id,
                    ),
                }
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    return result


def recover_timeout(
    *,
    workspace: Path,
    config: dict[str, Any],
    station: str,
    wake_id: str,
    pm_verified: bool,
    now: datetime | None = None,
) -> dict[str, Any]:
    if not pm_verified:
        raise ValueError("PM verification is required before timeout recovery")
    lock_path = (
        workspace / "jobs/Project Manager/Station Queue" / f"{station}.lock"
    )
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        busy = station_occupancy(workspace, station)
        if busy is None:
            raise ValueError(f"{station}: no active wake reservation")
        timeout = wake_timeout(busy, config, now=now)
        if timeout is None:
            raise ValueError(f"{station}: wake reservation has not timed out")
        if timeout.get("wake_id") != wake_id:
            raise ValueError(f"{station}: wake_id does not match active reservation")
        card_path = Path(str(timeout["card_path"]))
        recovered_at = (now or datetime.now(timezone.utc)).isoformat().replace(
            "+00:00", "Z"
        )
        append_event(card_path, {
            "at": recovered_at,
            "event": "STATION_WAKE_TIMEOUT",
            "station": station,
            "status": "WAKE_ACK_TIMEOUT",
            "wake_id": wake_id,
            "pm_verified_unresponsive": True,
        })
        append_event(card_path, {
            "at": recovered_at,
            "event": "STATION_REQUEUED",
            "station": station,
            "status": "QUEUED",
            "wake_id": wake_id,
            "reason": "WAKE_ACK_TIMEOUT_PM_VERIFIED",
        })
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    reservation = reserve_next(
        workspace=workspace,
        config=config,
        station=station,
    )
    return {
        "status": "REQUEUED",
        "station": station,
        "job_id": timeout["job_id"],
        "expired_wake_id": wake_id,
        "next_reservation": reservation,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument(
        "--config",
        default=str(Path(__file__).resolve().parents[1] / "config/wcb_factory.json"),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    audit = subparsers.add_parser("audit")
    audit.add_argument("--station", required=True)
    recover = subparsers.add_parser("recover-timeout")
    recover.add_argument("--station", required=True)
    recover.add_argument("--wake-id", required=True)
    recover.add_argument("--pm-verified-unresponsive", action="store_true")
    args = parser.parse_args()

    workspace = Path(args.workspace).resolve()
    config = load_json(Path(args.config).resolve())
    if args.command == "audit":
        busy = station_occupancy(workspace, args.station)
        result = (
            {"status": "IDLE", "station": args.station}
            if busy is None
            else (
                wake_timeout(busy, config)
                or {"status": "BUSY", "station": args.station, "busy": busy}
            )
        )
    else:
        result = recover_timeout(
            workspace=workspace,
            config=config,
            station=args.station,
            wake_id=args.wake_id,
            pm_verified=args.pm_verified_unresponsive,
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
