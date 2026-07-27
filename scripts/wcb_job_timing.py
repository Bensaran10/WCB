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

    phases: list[dict[str, Any]] = []
    station_elapsed: dict[str, float] = {}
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

    system_errors, timing_warnings = system_error_rows(
        card,
        events,
        after,
        before,
    )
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
        elapsed_seconds,
        repair_cycles,
        system_errors,
    )
    timing_warnings.extend(
        str(row["code"])
        for row in soft_budget["violations"]
    )
    summary_parts = [
        f"งานใช้เวลาจริง {elapsed_seconds / 60:.1f} นาที"
    ]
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
        "schema_version": 1,
        "status": "RECORDED",
        "job_id": job_id,
        "workflow_version": card.get("workflow_version"),
        "created_at": now_iso(),
        "execution_window": {
            "after": after.isoformat(),
            "before": before.isoformat(),
        },
        "elapsed_seconds": elapsed_seconds,
        "station_elapsed_seconds": station_elapsed,
        "phases": phases,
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
            "station_elapsed_seconds is non-overlapping critical-path elapsed time. "
            "It is different from summed station active time, which may overlap."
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
            "station_critical_path_elapsed_seconds": timing[
                "station_elapsed_seconds"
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
