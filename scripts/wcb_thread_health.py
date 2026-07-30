#!/usr/bin/env python3
"""Assess WCB station thread health and emit idle-gated rotation candidates."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/wcb_factory.json"
DEFAULT_SESSIONS = Path.home() / ".codex/sessions"


def parse_time(raw: str) -> datetime:
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


def load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON object required: {path}")
    return value


def session_path_for(thread_id: str, sessions_root: Path) -> Path | None:
    matches = sorted(sessions_root.rglob(f"*{thread_id}.jsonl"))
    return matches[-1] if matches else None


def contains_system_error(value: Any) -> bool:
    if isinstance(value, dict):
        for key, child in value.items():
            lowered = str(key).lower()
            if lowered in {"systemerror", "system_error"} and bool(child):
                return True
            if lowered == "type" and str(child).lower() in {
                "systemerror",
                "system_error",
                "system-error",
            }:
                return True
            if contains_system_error(child):
                return True
    elif isinstance(value, list):
        return any(contains_system_error(child) for child in value)
    return False


def inspect_session(path: Path, now: datetime) -> dict[str, Any]:
    first_at: datetime | None = None
    last_at: datetime | None = None
    latest_input_tokens = 0
    system_errors = 0
    event_count = 0
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            event_count += 1
            raw_timestamp = event.get("timestamp")
            if raw_timestamp:
                timestamp = parse_time(str(raw_timestamp))
                first_at = first_at or timestamp
                last_at = timestamp
            payload = event.get("payload", {})
            if event.get("type") == "event_msg" and payload.get("type") == "token_count":
                usage = payload.get("info", {}).get("last_token_usage") or {}
                latest_input_tokens = int(usage.get("input_tokens") or latest_input_tokens)
            if contains_system_error(event):
                system_errors += 1
    age_days = (
        round((now - first_at).total_seconds() / 86400, 2)
        if first_at
        else None
    )
    return {
        "first_event_at": first_at.isoformat() if first_at else None,
        "last_event_at": last_at.isoformat() if last_at else None,
        "age_days": age_days,
        "latest_input_tokens": latest_input_tokens,
        "system_error_events": system_errors,
        "event_count": event_count,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--sessions-root", default=str(DEFAULT_SESSIONS))
    parser.add_argument("--station", action="append")
    parser.add_argument(
        "--idle-station",
        action="append",
        help="Station with externally confirmed idle status; repeat as needed.",
    )
    parser.add_argument("--now", help="ISO timestamp override for deterministic tests")
    args = parser.parse_args()

    config = load_json(Path(args.config).resolve())
    policy = config.get("thread_health", {})
    context_policy = config.get("context_policy", {})
    activation = config.get("workflow_activation", {})
    automatic = (
        activation.get("status") == "ACTIVE"
        and activation.get("auto_rotation_allowed") is True
        and policy.get("mode") == "auto_rotate_idle_only"
        and policy.get("recommendation_only") is False
        and policy.get("rotation_requires_user_command") is False
        and context_policy.get("thread_rotation_auto_allowed") is True
    )
    input_threshold = int(policy.get("input_token_threshold", 100000))
    age_threshold = float(policy.get("age_days_threshold", 7))
    error_enabled = policy.get("system_error_recommends_rotation", True) is True
    now = parse_time(args.now) if args.now else datetime.now(timezone.utc)
    wanted = set(args.station or [])
    idle_stations = set(args.idle_station or [])
    rows = []
    registry = config.get("registered_station_tasks", {})
    sessions_root = Path(args.sessions_root).expanduser().resolve()
    for station, spec in registry.items():
        if wanted and station not in wanted:
            continue
        thread_id = str(spec.get("thread_id") or "")
        path = session_path_for(thread_id, sessions_root) if thread_id else None
        reasons = []
        facts: dict[str, Any] = {
            "first_event_at": None,
            "last_event_at": None,
            "age_days": None,
            "latest_input_tokens": 0,
            "system_error_events": 0,
            "event_count": 0,
        }
        if path:
            facts = inspect_session(path, now)
            if int(facts["latest_input_tokens"]) >= input_threshold:
                reasons.append("INPUT_CONTEXT_THRESHOLD")
            if facts["age_days"] is not None and float(facts["age_days"]) >= age_threshold:
                reasons.append("THREAD_AGE_THRESHOLD")
            if error_enabled and int(facts["system_error_events"]) > 0:
                reasons.append("SYSTEM_ERROR_OBSERVED")
        else:
            reasons.append("SESSION_LOG_MISSING")
        session_missing = "SESSION_LOG_MISSING" in reasons
        eligible = bool(reasons) and automatic and not session_missing and station in idle_stations
        if eligible:
            status = "AUTO_ROTATION_REQUIRED"
        elif reasons and automatic:
            status = (
                "HEALTH_CHECK_BLOCKED_SESSION_LOG_MISSING"
                if session_missing
                else "ROTATION_PENDING_IDLE_CONFIRMATION"
            )
        elif reasons:
            status = policy.get("status", "ROTATION_RECOMMENDED")
        else:
            status = "HEALTHY"
        rows.append({
            "station": station,
            "thread_id": thread_id,
            "session_path": str(path) if path else None,
            "status": status,
            "reasons": reasons,
            "idle_confirmed": station in idle_stations,
            "auto_rotation_eligible": eligible,
            **facts,
        })

    candidates = [
        row["station"] for row in rows if row["auto_rotation_eligible"]
    ]
    pending_idle = [
        row["station"]
        for row in rows
        if row["status"] == "ROTATION_PENDING_IDLE_CONFIRMATION"
    ]
    if candidates:
        report_status = "AUTO_ROTATION_REQUIRED"
    elif pending_idle:
        report_status = "ROTATION_PENDING_IDLE_CONFIRMATION"
    elif any(row["reasons"] for row in rows):
        report_status = "ROTATION_RECOMMENDED"
    else:
        report_status = "HEALTHY"
    report = {
        "status": report_status,
        "automatic_rotation_enabled": automatic,
        "recommendation_only": not automatic,
        "mutations_performed": [],
        "auto_rotation_candidates": candidates,
        "pending_idle_confirmation": pending_idle,
        "checked_at": now.isoformat(),
        "thresholds": {
            "input_tokens": input_threshold,
            "age_days": age_threshold,
            "system_error": error_enabled,
        },
        "stations": rows,
        "transaction_order": context_policy.get(
            "thread_rotation_transaction_order",
            [],
        ),
        "next_action": (
            "PM rotates candidates transactionally before model preflight"
            if candidates
            else "confirm station idle before automatic rotation"
            if pending_idle
            else "no rotation required"
        ),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
