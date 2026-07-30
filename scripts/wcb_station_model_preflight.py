#!/usr/bin/env python3
"""Verify registered WCB station task models before dispatch."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/wcb_factory.json"
DEFAULT_CODEX_SESSIONS = Path.home() / ".codex/sessions"
MODEL_RE = re.compile(r'^model\s*=\s*"([^"]+)"')


def load_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"JSON object required: {path}")
    return value


def model_from_agent_config(path: Path) -> str | None:
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = MODEL_RE.match(line.strip())
        if match:
            return match.group(1)
    return None


def session_path_for(thread_id: str, sessions_root: Path) -> Path | None:
    matches = sorted(sessions_root.rglob(f"*{thread_id}.jsonl"))
    return matches[-1] if matches else None


def collect_models(value: Any, target: list[str]) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if key in {"model", "model_slug"} and isinstance(child, str):
                target.append(child)
            collect_models(child, target)
    elif isinstance(value, list):
        for child in value:
            collect_models(child, target)


def latest_model_from_session(path: Path) -> str | None:
    latest: str | None = None
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            models: list[str] = []
            collect_models(event, models)
            if models:
                latest = models[-1]
    return latest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--sessions-root", default=str(DEFAULT_CODEX_SESSIONS))
    parser.add_argument("--station", action="append", help="Limit to one station; may repeat")
    parser.add_argument("--job-type", help="Limit checks to Agent00 plus stations in this configured route")
    parser.add_argument("--json", action="store_true", help="Print full JSON report")
    parser.add_argument(
        "--allow-pending-for-validation",
        action="store_true",
        help="Validate models without authorizing new-job dispatch; intended for rule-update tests only",
    )
    args = parser.parse_args()

    config_path = Path(args.config)
    config = load_json(config_path)
    activation = config.get("workflow_activation", {})
    activation_status = str(activation.get("status") or "ACTIVE")
    dispatch_allowed = activation.get("new_job_dispatch_allowed", True) is True
    rule_sync_status = str(
        activation.get("rule_sync_progress", {}).get("status")
        or activation.get("last_rule_sync", {}).get(
            "existing_threads_rule_update_status"
        )
        or ""
    )
    rule_sync_pending = rule_sync_status.startswith("PENDING")
    if (
        not args.allow_pending_for_validation
        and (
            activation_status != "ACTIVE"
            or not dispatch_allowed
            or rule_sync_pending
        )
    ):
        report = {
            "status": "WORKFLOW_ACTIVATION_BLOCKED",
            "workflow_version": config.get("workflow_version"),
            "activation_status": activation_status,
            "new_job_dispatch_allowed": dispatch_allowed,
            "rule_sync_status": rule_sync_status,
            "rule_update": activation.get("rule_update"),
            "affected_stations": activation.get("affected_stations", []),
            "next_action": activation.get("pending_action")
            or activation.get("last_rule_sync", {}).get("next_action")
            or "wait for explicit user station rule sync/rotation and activation command",
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1
    registry = config.get("registered_station_tasks", {})
    if not isinstance(registry, dict) or not registry:
        raise ValueError("config missing registered_station_tasks")

    wanted = set(args.station or registry.keys())
    if args.job_type:
        routes = config.get("routes", {})
        route = routes.get(args.job_type)
        if not isinstance(route, list):
            raise ValueError(f"unknown job_type route: {args.job_type}")
        route_stations = {station for station in route if station in registry}
        if args.job_type in set(config.get("review_efficiency", {}).get("job_types", [])):
            route_stations.update(
                station
                for station in config.get("review_efficiency", {}).get("registered_lanes", [])
                if station in registry
            )
            for pool_key in ("language_qc_pool", "visual_qc_pool"):
                route_stations.update(
                    station
                    for station in config.get(pool_key, {}).get("workers", [])
                    if station in registry
                )
        route_stations.add("Agent00")
        wanted &= route_stations
    rows = []
    failures = []
    sessions_root = Path(args.sessions_root).expanduser()
    for station, spec in registry.items():
        if station not in wanted:
            continue
        if not isinstance(spec, dict):
            failures.append({"station": station, "status": "FAIL", "reason": "invalid registry entry"})
            continue
        expected = spec.get("expected_model")
        thread_id = spec.get("thread_id")
        config_model = model_from_agent_config(ROOT / str(spec.get("agent_config", "")))
        session_path = session_path_for(str(thread_id), sessions_root) if thread_id else None
        session_model = latest_model_from_session(session_path) if session_path else None
        status = "PASS"
        reasons = []
        if not expected:
            status = "FAIL"
            reasons.append("missing expected_model")
        if config_model != expected:
            status = "FAIL"
            reasons.append(f"agent_config_model={config_model!r}")
        if session_model != expected:
            status = "FAIL"
            reasons.append(f"latest_session_model={session_model!r}")
        row = {
            "station": station,
            "status": status,
            "expected_model": expected,
            "agent_config_model": config_model,
            "latest_session_model": session_model,
            "thread_id": thread_id,
            "session_path": str(session_path) if session_path else None,
            "reason": "; ".join(reasons) if reasons else None,
        }
        rows.append(row)
        if status != "PASS":
            failures.append(row)

    report = {
        "status": "PASS" if not failures else "MODEL_PREFLIGHT_BLOCKED",
        "checked": len(rows),
        "failures": failures,
        "stations": rows,
    }
    if args.json or failures:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(json.dumps({"status": "PASS", "checked": len(rows)}, ensure_ascii=False))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
