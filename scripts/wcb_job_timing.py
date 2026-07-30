#!/usr/bin/env python3
"""Build a critical-path timing and incident report from canonical WCB job events."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_time(raw: str) -> datetime:
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


def load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON object required: {path}")
    return value


def load_events(path: Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"invalid audit event JSON at {path}:{line_number}"
                ) from exc
            if not isinstance(value, dict) or not value.get("at"):
                raise ValueError(
                    f"invalid audit event object at {path}:{line_number}"
                )
            events.append(value)
    return events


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


def seconds(start: datetime, end: datetime) -> float:
    return round(max(0.0, (end - start).total_seconds()), 3)


def lifecycle_timing(
    events: list[dict[str, Any]],
    after: datetime,
    before: datetime,
) -> dict[str, Any] | None:
    ordered = sorted(
        (
            event
            for event in events
            if after <= parse_time(str(event["at"])) <= before
        ),
        key=lambda value: parse_time(str(value["at"])),
    )
    lifecycle_names = {
        "JOB_QUEUED",
        "STATION_DISPATCHED",
        "STATION_STARTED",
        "STATION_RESULT",
    }
    lifecycle_events = [
        event for event in ordered if event.get("event") in lifecycle_names
    ]
    if not any(
        event.get("event") in {"STATION_DISPATCHED", "STATION_STARTED"}
        for event in lifecycle_events
    ):
        return None

    occurrences: list[dict[str, Any]] = []
    warnings: list[str] = []
    queued_event = next(
        (
            event
            for event in lifecycle_events
            if event.get("event") == "JOB_QUEUED"
        ),
        None,
    )
    for event in lifecycle_events:
        name = event.get("event")
        station = str(
            event.get("station")
            or event.get("current_station")
            or "unknown"
        )
        timestamp = parse_time(str(event["at"]))
        if name == "STATION_DISPATCHED":
            occurrences.append({
                "station": station,
                "dispatched_at": timestamp,
                "started_at": None,
                "result_at": None,
                "status": None,
            })
            continue
        if name == "STATION_STARTED":
            target = next(
                (
                    row
                    for row in reversed(occurrences)
                    if row["station"] == station
                    and row["started_at"] is None
                    and row["result_at"] is None
                ),
                None,
            )
            if target is None:
                target = {
                    "station": station,
                    "dispatched_at": None,
                    "started_at": None,
                    "result_at": None,
                    "status": None,
                }
                occurrences.append(target)
                warnings.append(f"{station}:STATION_STARTED_WITHOUT_DISPATCH")
            target["started_at"] = timestamp
            continue
        if name == "STATION_RESULT":
            target = next(
                (
                    row
                    for row in occurrences
                    if row["station"] == station
                    and row["started_at"] is not None
                    and row["result_at"] is None
                ),
                None,
            )
            if target is None:
                target = next(
                    (
                        row
                        for row in occurrences
                        if row["station"] == station
                        and row["result_at"] is None
                    ),
                    None,
                )
            if target is None:
                target = {
                    "station": station,
                    "dispatched_at": None,
                    "started_at": None,
                    "result_at": None,
                    "status": None,
                }
                occurrences.append(target)
            if target["started_at"] is None:
                warnings.append(f"{station}:STATION_RESULT_WITHOUT_START")
            target["result_at"] = timestamp
            target["status"] = event.get("status")

    first_dispatch = next(
        (
            row["dispatched_at"]
            for row in occurrences
            if row["dispatched_at"] is not None
        ),
        None,
    )
    queued_at = (
        parse_time(str(queued_event["at"]))
        if queued_event is not None
        else None
    )
    pre_dispatch_wait = (
        seconds(queued_at, first_dispatch)
        if queued_at is not None and first_dispatch is not None
        else 0.0
    )
    if queued_at is None:
        warnings.append("JOB_QUEUED_EVENT_MISSING")

    queue_by_station: dict[str, float] = {}
    execution_by_station: dict[str, float] = {}
    deterministic_by_station: dict[str, float] = {}
    lifecycle_rows: list[dict[str, Any]] = []
    execution_phases: list[dict[str, Any]] = []
    queue_total = pre_dispatch_wait
    execution_total = 0.0
    for index, row in enumerate(occurrences, 1):
        station = row["station"]
        dispatched = row["dispatched_at"]
        started = row["started_at"]
        result = row["result_at"]
        queue_seconds = (
            seconds(dispatched, started)
            if dispatched is not None and started is not None
            else None
        )
        execution_seconds = (
            seconds(started, result)
            if started is not None and result is not None
            else None
        )
        deterministic_seconds = (
            seconds(dispatched, result)
            if dispatched is not None
            and started is None
            and result is not None
            else None
        )
        if queue_seconds is not None:
            queue_total += queue_seconds
            queue_by_station[station] = round(
                queue_by_station.get(station, 0.0) + queue_seconds,
                3,
            )
        if execution_seconds is not None:
            execution_total += execution_seconds
            execution_by_station[station] = round(
                execution_by_station.get(station, 0.0) + execution_seconds,
                3,
            )
            execution_phases.append({
                "station": station,
                "status": row["status"] or "INCOMPLETE_IN_WINDOW",
                "started_at": started.isoformat(),
                "ended_at": result.isoformat(),
                "elapsed_seconds": execution_seconds,
            })
        if deterministic_seconds is not None:
            deterministic_by_station[station] = round(
                deterministic_by_station.get(station, 0.0)
                + deterministic_seconds,
                3,
            )
        if dispatched is not None and started is None:
            warnings.append(f"{station}:DISPATCHED_NOT_STARTED_IN_WINDOW")
        if started is not None and result is None:
            warnings.append(f"{station}:STARTED_WITHOUT_RESULT_IN_WINDOW")
        lifecycle_rows.append({
            "sequence": index,
            "station": station,
            "status": row["status"] or "INCOMPLETE_IN_WINDOW",
            "dispatched_at": (
                dispatched.isoformat() if dispatched is not None else None
            ),
            "started_at": (
                started.isoformat() if started is not None else None
            ),
            "result_at": (
                result.isoformat() if result is not None else None
            ),
            "queue_wait_seconds": queue_seconds,
            "execution_seconds": execution_seconds,
            "deterministic_elapsed_seconds": deterministic_seconds,
        })

    first_start = next(
        (
            row["started_at"]
            for row in occurrences
            if row["started_at"] is not None
        ),
        None,
    )
    result_times = [
        row["result_at"]
        for row in occurrences
        if row["result_at"] is not None
    ]
    production_end = max(result_times) if result_times else None
    production_elapsed = (
        seconds(first_start, production_end or before)
        if first_start is not None
        else None
    )
    wall_elapsed = seconds(after, before)
    classified = queue_total + execution_total
    if classified > wall_elapsed + 0.001:
        warnings.append("LIFECYCLE_INTERVALS_OVERLAP")
    return {
        "mode": "LIFECYCLE_EVENTS",
        "job_queued_at": queued_at.isoformat() if queued_at else None,
        "production_started_at": (
            first_start.isoformat() if first_start else None
        ),
        "production_result_at": (
            production_end.isoformat() if production_end else None
        ),
        "pre_dispatch_queue_wait_seconds": pre_dispatch_wait,
        "queue_wait_seconds": round(queue_total, 3),
        "execution_time_seconds": round(execution_total, 3),
        "production_elapsed_seconds": production_elapsed,
        "unclassified_elapsed_seconds": round(
            max(0.0, wall_elapsed - classified),
            3,
        ),
        "station_queue_wait_seconds": queue_by_station,
        "station_execution_seconds": execution_by_station,
        "station_deterministic_elapsed_seconds": deterministic_by_station,
        "occurrences": lifecycle_rows,
        "phases": execution_phases,
        "warnings": warnings,
    }


def worker_lifecycle_timing(
    events: list[dict[str, Any]],
    after: datetime,
    before: datetime,
) -> dict[str, Any]:
    names = {
        "WORKER_DISPATCHED",
        "WORKER_STARTED",
        "WORKER_RESULT",
    }
    selected = sorted(
        (
            event
            for event in events
            if event.get("event") in names
            and after <= parse_time(str(event["at"])) <= before
        ),
        key=lambda value: parse_time(str(value["at"])),
    )
    rows: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    for event in selected:
        assignment = str(event.get("assignment_sha256") or "")
        if not assignment:
            warnings.append("WORKER_EVENT_WITHOUT_ASSIGNMENT_SHA256")
            continue
        row = rows.setdefault(assignment, {
            "assignment_sha256": assignment,
            "station": event.get("station"),
            "worker": event.get("worker"),
            "stage": event.get("stage"),
            "purpose": event.get("purpose"),
            "prompt": event.get("prompt"),
            "dispatched_at": None,
            "started_at": None,
            "result_at": None,
            "status": None,
        })
        timestamp = parse_time(str(event["at"]))
        if event["event"] == "WORKER_DISPATCHED":
            row["dispatched_at"] = timestamp
        elif event["event"] == "WORKER_STARTED":
            row["started_at"] = timestamp
        else:
            row["result_at"] = timestamp
            row["status"] = event.get("status")

    queue_by_worker: dict[str, float] = {}
    execution_by_worker: dict[str, float] = {}
    pool_windows: dict[str, dict[str, datetime]] = {}
    output_rows: list[dict[str, Any]] = []
    for row in rows.values():
        dispatched = row["dispatched_at"]
        started = row["started_at"]
        result = row["result_at"]
        worker = str(row.get("worker") or "unknown")
        pool = f"{row.get('stage')}/{row.get('purpose')}"
        queue_seconds = (
            seconds(dispatched, started)
            if dispatched is not None and started is not None
            else None
        )
        execution_seconds = (
            seconds(started, result)
            if started is not None and result is not None
            else None
        )
        if queue_seconds is not None:
            queue_by_worker[worker] = round(
                queue_by_worker.get(worker, 0.0) + queue_seconds,
                3,
            )
        if execution_seconds is not None:
            execution_by_worker[worker] = round(
                execution_by_worker.get(worker, 0.0) + execution_seconds,
                3,
            )
            window = pool_windows.setdefault(
                pool,
                {"started_at": started, "result_at": result},
            )
            window["started_at"] = min(window["started_at"], started)
            window["result_at"] = max(window["result_at"], result)
        if dispatched is not None and started is None:
            warnings.append(
                f"{worker}:{row.get('prompt')}:WORKER_DISPATCHED_NOT_STARTED"
            )
        if started is not None and result is None:
            warnings.append(
                f"{worker}:{row.get('prompt')}:WORKER_STARTED_WITHOUT_RESULT"
            )
        output_rows.append({
            **{
                key: value
                for key, value in row.items()
                if key not in {"dispatched_at", "started_at", "result_at"}
            },
            "dispatched_at": (
                dispatched.isoformat() if dispatched is not None else None
            ),
            "started_at": started.isoformat() if started is not None else None,
            "result_at": result.isoformat() if result is not None else None,
            "queue_wait_seconds": queue_seconds,
            "execution_seconds": execution_seconds,
        })
    pool_elapsed = {
        pool: seconds(window["started_at"], window["result_at"])
        for pool, window in pool_windows.items()
    }
    bottleneck_worker = (
        max(execution_by_worker, key=execution_by_worker.get)
        if execution_by_worker
        else None
    )
    return {
        "mode": "PROMPT_WORKER_EVENTS",
        "assignment_count": len(output_rows),
        "queue_wait_seconds_by_worker": queue_by_worker,
        "execution_seconds_by_worker": execution_by_worker,
        "pool_elapsed_seconds": pool_elapsed,
        "bottleneck": {
            "worker": bottleneck_worker,
            "elapsed_seconds": (
                execution_by_worker.get(bottleneck_worker, 0.0)
                if bottleneck_worker
                else 0.0
            ),
        },
        "assignments": output_rows,
        "warnings": warnings,
    }


def repair_rounds_from_card(card: dict[str, Any]) -> dict[str, int]:
    raw = card.get("state", {}).get("facts", {}).get("repair_quota_by_prompt", {})
    if not isinstance(raw, dict):
        return {}
    result: dict[str, int] = {}
    for prompt, value in raw.items():
        if not isinstance(value, dict):
            continue
        rounds = value.get("repair_rounds_authorized", [])
        if isinstance(rounds, list):
            result[str(prompt)] = len(rounds)
    return result


def system_error_rows(
    card: dict[str, Any],
    events: list[dict[str, Any]],
    after: datetime,
    before: datetime,
) -> tuple[list[dict[str, Any]], list[str]]:
    rows: list[dict[str, Any]] = []
    warnings: list[str] = []
    recorded_event_ids: set[str] = set()
    raw = card.get("state", {}).get("facts", {}).get("system_error_events", [])
    if isinstance(raw, list):
        for index, value in enumerate(raw):
            if not isinstance(value, dict):
                warnings.append(f"system_error_events[{index}] is not an object")
                continue
            station = str(value.get("station") or "unknown")
            event_id = str(value.get("event_id") or "")
            if event_id:
                recorded_event_ids.add(event_id)
            started_raw = value.get("started_at")
            recovered_raw = value.get("recovered_at")
            duration: float | None = None
            if started_raw and recovered_raw:
                started = parse_time(str(started_raw))
                recovered = parse_time(str(recovered_raw))
                duration = seconds(started, recovered)
            rows.append({
                "event_id": event_id or None,
                "station": station,
                "started_at": started_raw,
                "recovered_at": recovered_raw,
                "duration_seconds": duration,
                "source": "job_card",
                "note": value.get("note"),
            })

    open_errors: dict[str, tuple[datetime, str, str | None]] = {}
    for event in sorted(events, key=lambda value: parse_time(str(value["at"]))):
        timestamp = parse_time(str(event["at"]))
        if not after <= timestamp <= before:
            continue
        name = str(event.get("event") or "").upper()
        station = str(event.get("station") or event.get("current_station") or "unknown")
        event_id = str(event.get("event_id") or "")
        if event_id and event_id in recorded_event_ids:
            continue
        key = event_id or station
        if name == "SYSTEM_ERROR":
            started_raw = event.get("started_at") or event.get("at")
            open_errors[key] = (
                parse_time(str(started_raw)),
                station,
                event_id or None,
            )
        elif name == "SYSTEM_ERROR_RECOVERED" and key in open_errors:
            started, started_station, started_event_id = open_errors.pop(key)
            rows.append({
                "event_id": started_event_id,
                "station": started_station,
                "started_at": started.isoformat(),
                "recovered_at": timestamp.isoformat(),
                "duration_seconds": seconds(started, timestamp),
                "source": "audit_events",
                "note": event.get("note"),
            })
    for started, station, event_id in open_errors.values():
        rows.append({
            "event_id": event_id,
            "station": station,
            "started_at": started.isoformat(),
            "recovered_at": None,
            "duration_seconds": None,
            "source": "audit_events",
            "note": "unrecovered in execution window",
        })
    return rows, warnings


def soft_budget_assessment(
    card: dict[str, Any],
    config: dict[str, Any] | None,
    elapsed_seconds: float,
    repair_cycles: list[dict[str, Any]],
    system_errors: list[dict[str, Any]],
    elapsed_basis: str = "total_wall_from_queue",
) -> dict[str, Any]:
    policy = (config or {}).get("latency_diagnostics", {})
    if not isinstance(policy, dict):
        policy = {}
    job_type = str(card.get("job_type") or "unknown")
    elapsed_limits = policy.get("job_elapsed_warning_minutes", {})
    elapsed_limit = (
        elapsed_limits.get(job_type)
        if isinstance(elapsed_limits, dict)
        else None
    )
    repair_limit = policy.get("repair_cycle_warning_minutes")
    recovery_limit = policy.get("system_error_recovery_warning_minutes")
    violations: list[dict[str, Any]] = []
    if isinstance(elapsed_limit, (int, float)) and (
        elapsed_seconds > float(elapsed_limit) * 60
    ):
        violations.append({
            "code": "JOB_ELAPSED_SOFT_BUDGET_EXCEEDED",
            "basis": elapsed_basis,
            "actual_minutes": round(elapsed_seconds / 60, 2),
            "warning_minutes": float(elapsed_limit),
        })
    if isinstance(repair_limit, (int, float)):
        for row in repair_cycles:
            duration = row.get("elapsed_seconds")
            if isinstance(duration, (int, float)) and (
                float(duration) > float(repair_limit) * 60
            ):
                violations.append({
                    "code": "REPAIR_CYCLE_SOFT_BUDGET_EXCEEDED",
                    "cycle": row.get("cycle"),
                    "trigger_station": row.get("trigger_station"),
                    "actual_minutes": round(float(duration) / 60, 2),
                    "warning_minutes": float(repair_limit),
                })
    if isinstance(recovery_limit, (int, float)):
        for row in system_errors:
            duration = row.get("duration_seconds")
            if isinstance(duration, (int, float)) and (
                float(duration) > float(recovery_limit) * 60
            ):
                violations.append({
                    "code": "SYSTEM_ERROR_RECOVERY_SOFT_BUDGET_EXCEEDED",
                    "event_id": row.get("event_id"),
                    "station": row.get("station"),
                    "actual_minutes": round(float(duration) / 60, 2),
                    "warning_minutes": float(recovery_limit),
                })
    return {
        "authority": "WARNING_ONLY",
        "blocks_workflow": False,
        "elapsed_basis": elapsed_basis,
        "thresholds": {
            "job_elapsed_warning_minutes": elapsed_limit,
            "repair_cycle_warning_minutes": repair_limit,
            "system_error_recovery_warning_minutes": recovery_limit,
        },
        "violations": violations,
    }


def build_timing(
    card: dict[str, Any],
    events: list[dict[str, Any]],
    after: datetime,
    before: datetime,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    job_id = str(card.get("job_id") or "")
    if not job_id:
        raise ValueError("job card is missing job_id")
    milestones = [
        event
        for event in events
        if event.get("event") == "STATION_RESULT"
        and after <= parse_time(str(event["at"])) <= before
    ]
    milestones.sort(key=lambda value: parse_time(str(value["at"])))
    lifecycle = lifecycle_timing(events, after, before)
    worker_lifecycle = worker_lifecycle_timing(events, after, before)
    timing_warnings: list[str] = []
    if lifecycle is not None:
        phases = lifecycle["phases"]
        station_elapsed = lifecycle["station_execution_seconds"]
        timing_mode = lifecycle["mode"]
        queue_wait_seconds: float | None = lifecycle["queue_wait_seconds"]
        execution_time_seconds: float | None = lifecycle[
            "execution_time_seconds"
        ]
        production_elapsed_seconds: float | None = lifecycle[
            "production_elapsed_seconds"
        ]
        timing_warnings.extend(lifecycle["warnings"])
    else:
        phases = []
        station_elapsed = {}
        cursor = after
        for event in milestones:
            ended = parse_time(str(event["at"]))
            station = str(event.get("station") or "unknown")
            duration = seconds(cursor, ended)
            phases.append({
                "station": station,
                "status": event.get("status"),
                "started_at": cursor.isoformat(),
                "ended_at": ended.isoformat(),
                "elapsed_seconds": duration,
            })
            station_elapsed[station] = round(
                station_elapsed.get(station, 0.0) + duration,
                3,
            )
            cursor = max(cursor, ended)
        if cursor < before:
            duration = seconds(cursor, before)
            phases.append({
                "station": "PM_FINAL",
                "status": "EXECUTION_WINDOW_CLOSE",
                "started_at": cursor.isoformat(),
                "ended_at": before.isoformat(),
                "elapsed_seconds": duration,
            })
            station_elapsed["PM_FINAL"] = round(
                station_elapsed.get("PM_FINAL", 0.0) + duration,
                3,
            )
        timing_mode = "LEGACY_RESULT_BOUNDARY"
        queue_wait_seconds = None
        execution_time_seconds = None
        production_elapsed_seconds = None
        timing_warnings.append(
            "LIFECYCLE_EVENTS_MISSING_QUEUE_AND_EXECUTION_UNAVAILABLE"
        )

    repair_cycles: list[dict[str, Any]] = []
    repair_started_by_station: dict[str, tuple[datetime, dict[str, Any]]] = {}
    for event in milestones:
        station = str(event.get("station") or "unknown")
        timestamp = parse_time(str(event["at"]))
        status = str(event.get("status") or "")
        repair_started = repair_started_by_station.pop(station, None)
        if repair_started is not None:
            started, source = repair_started
            repair_cycles.append({
                "cycle": len(repair_cycles) + 1,
                "trigger_station": station,
                "started_at": started.isoformat(),
                "ended_at": timestamp.isoformat(),
                "elapsed_seconds": seconds(started, timestamp),
                "trigger_status": source.get("status"),
                "outcome_status": status,
            })
        if "REGENERATE" in status.upper() or status.upper() == "FIX_TEXT":
            repair_started_by_station[station] = (timestamp, event)

    agent04_results = [
        event
        for event in milestones
        if str(event.get("station") or "") == "Agent04"
    ]
    for trigger, outcome in zip(agent04_results, agent04_results[1:]):
        trigger_status = str(trigger.get("status") or "")
        if not trigger_status.startswith("PARTIAL_QC_"):
            continue
        started = parse_time(str(trigger["at"]))
        ended = parse_time(str(outcome["at"]))
        has_agent02_repair = any(
            event.get("event") == "STATION_STARTED"
            and str(event.get("station") or "") == "Agent02"
            and started < parse_time(str(event["at"])) < ended
            for event in events
        )
        if not has_agent02_repair:
            continue
        repair_cycles.append({
            "cycle": 0,
            "trigger_station": "Agent04",
            "started_at": started.isoformat(),
            "ended_at": ended.isoformat(),
            "elapsed_seconds": seconds(started, ended),
            "trigger_status": trigger_status,
            "outcome_status": str(outcome.get("status") or ""),
            "source": "AGENT04_PARTIAL_TO_NEXT_RESULT_WITH_AGENT02_REPAIR",
        })
    repair_cycles.sort(key=lambda row: parse_time(str(row["started_at"])))
    for index, row in enumerate(repair_cycles, 1):
        row["cycle"] = index

    incomplete_repair_triggers: list[dict[str, Any]] = []
    for station, (started, source) in sorted(
        repair_started_by_station.items(),
        key=lambda item: item[1][0],
    ):
        incomplete_repair_triggers.append({
            "trigger_station": station,
            "started_at": started.isoformat(),
            "ended_at": None,
            "elapsed_seconds": None,
            "trigger_status": source.get("status"),
            "outcome_status": "INCOMPLETE_IN_WINDOW",
        })

    system_errors, system_error_warnings = system_error_rows(
        card,
        events,
        after,
        before,
    )
    timing_warnings.extend(system_error_warnings)
    known_system_error_seconds = round(
        sum(
            float(row["duration_seconds"])
            for row in system_errors
            if row.get("duration_seconds") is not None
        ),
        3,
    )
    repair_elapsed_seconds = round(
        sum(
            float(row["elapsed_seconds"])
            for row in repair_cycles
            if row.get("elapsed_seconds") is not None
        ),
        3,
    )
    bottleneck_candidates = {
        station: duration
        for station, duration in station_elapsed.items()
        if station != "PM_FINAL"
    }
    bottleneck_station = (
        max(bottleneck_candidates, key=bottleneck_candidates.get)
        if bottleneck_candidates
        else None
    )
    bottleneck_seconds = (
        bottleneck_candidates.get(bottleneck_station, 0.0)
        if bottleneck_station
        else 0.0
    )
    elapsed_seconds = seconds(after, before)
    soft_budget = soft_budget_assessment(
        card,
        config,
        (
            execution_time_seconds
            if execution_time_seconds is not None
            else elapsed_seconds
        ),
        repair_cycles,
        system_errors,
        (
            "execution_time"
            if execution_time_seconds is not None
            else "total_wall_from_queue_legacy"
        ),
    )
    timing_warnings.extend(
        str(row["code"])
        for row in soft_budget["violations"]
    )
    timing_warnings.extend(worker_lifecycle["warnings"])
    summary_parts = [
        f"เวลารวมตั้งแต่เข้าคิว {elapsed_seconds / 60:.1f} นาที"
    ]
    if queue_wait_seconds is not None:
        summary_parts.append(
            f"รอคิว {queue_wait_seconds / 60:.1f} นาที"
        )
    if execution_time_seconds is not None:
        summary_parts.append(
            f"เวลาผลิตจริง {execution_time_seconds / 60:.1f} นาที"
        )
    if bottleneck_station:
        summary_parts.append(
            f"critical-path สูงสุดคือ {bottleneck_station} "
            f"{bottleneck_seconds / 60:.1f} นาที"
        )
    if repair_cycles:
        summary_parts.append(
            f"มีวงจรซ่อม {len(repair_cycles)} รอบ "
            f"{repair_elapsed_seconds / 60:.1f} นาที"
        )
    if system_errors:
        known_text = (
            f"{known_system_error_seconds / 60:.1f} นาทีที่ยืนยันได้"
            if known_system_error_seconds
            else "ยังไม่มี duration ที่ยืนยันได้"
        )
        summary_parts.append(
            f"มี system error {len(system_errors)} เหตุการณ์ ({known_text})"
        )

    return {
        "schema_version": 3,
        "status": "RECORDED",
        "job_id": job_id,
        "workflow_version": card.get("workflow_version"),
        "created_at": now_iso(),
        "execution_window": {
            "after": after.isoformat(),
            "before": before.isoformat(),
        },
        "elapsed_seconds": elapsed_seconds,
        "timing_mode": timing_mode,
        "queue_wait_seconds": queue_wait_seconds,
        "execution_time_seconds": execution_time_seconds,
        "production_elapsed_seconds": production_elapsed_seconds,
        "station_queue_wait_seconds": (
            lifecycle["station_queue_wait_seconds"]
            if lifecycle is not None
            else {}
        ),
        "station_elapsed_seconds": station_elapsed,
        "phases": phases,
        "lifecycle": lifecycle,
        "worker_lifecycle": worker_lifecycle,
        "repair_rounds_by_prompt": repair_rounds_from_card(card),
        "repair_cycles": repair_cycles,
        "incomplete_repair_triggers": incomplete_repair_triggers,
        "repair_elapsed_seconds": repair_elapsed_seconds,
        "system_error_events": system_errors,
        "system_error_elapsed_seconds_known": known_system_error_seconds,
        "bottleneck": {
            "station": bottleneck_station,
            "elapsed_seconds": round(bottleneck_seconds, 3),
        },
        "soft_budget": soft_budget,
        "human_summary_th": "สรุป: " + "; ".join(summary_parts) + "ครับ",
        "warnings": timing_warnings,
        "note": (
            "Queue wait is measured from dispatch to station start (plus any "
            "pre-dispatch wait). Execution time is measured only from "
            "STATION_STARTED to STATION_RESULT. Incomplete lifecycle pairs and "
            "legacy result-only jobs do not receive guessed durations; their "
            "time remains unclassified."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-card", required=True)
    parser.add_argument("--audit-events", required=True)
    parser.add_argument("--after", required=True)
    parser.add_argument("--before", required=True)
    parser.add_argument("--config")
    parser.add_argument("--output")
    parser.add_argument(
        "--record-job-facts",
        action="store_true",
        help="Atomically record the timing summary fields in the job card",
    )
    args = parser.parse_args()

    after = parse_time(args.after)
    before = parse_time(args.before)
    if after > before:
        raise SystemExit("--after must be at or before --before")
    card = load_json(Path(args.job_card).resolve())
    events = load_events(Path(args.audit_events).resolve())
    config = load_json(Path(args.config).resolve()) if args.config else None
    timing = build_timing(card, events, after, before, config)
    output_path: Path | None = None
    if args.output:
        output_path = Path(args.output).resolve()
        atomic_json(output_path, timing)
    if args.record_job_facts:
        if output_path is None:
            raise SystemExit("--record-job-facts requires --output")
        facts = card.setdefault("state", {}).setdefault("facts", {})
        facts.update({
            "timing_report_status": "RECORDED",
            "timing_report_json_path": str(output_path),
            "job_elapsed_seconds": timing["elapsed_seconds"],
            "timing_mode": timing["timing_mode"],
            "queue_wait_seconds": timing["queue_wait_seconds"],
            "execution_time_seconds": timing["execution_time_seconds"],
            "production_elapsed_seconds": timing[
                "production_elapsed_seconds"
            ],
            "station_critical_path_elapsed_seconds": timing[
                "station_elapsed_seconds"
            ],
            "worker_execution_seconds": timing["worker_lifecycle"][
                "execution_seconds_by_worker"
            ],
            "qc_pool_elapsed_seconds": timing["worker_lifecycle"][
                "pool_elapsed_seconds"
            ],
            "repair_cycle_count": len(timing["repair_cycles"]),
            "repair_elapsed_seconds": timing["repair_elapsed_seconds"],
            "system_error_event_count": len(
                timing["system_error_events"]
            ),
            "system_error_elapsed_seconds_known": timing[
                "system_error_elapsed_seconds_known"
            ],
            "timing_bottleneck_station": timing["bottleneck"]["station"],
            "timing_bottleneck_seconds": timing["bottleneck"][
                "elapsed_seconds"
            ],
            "timing_soft_budget_violation_count": len(
                timing["soft_budget"]["violations"]
            ),
        })
        atomic_json(Path(args.job_card).resolve(), card)
    print(json.dumps(timing, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
