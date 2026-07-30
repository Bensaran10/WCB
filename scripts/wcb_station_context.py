#!/usr/bin/env python3
"""Gate persistent WCB station sessions into compact, versioned work context."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.9 factory runtime
    tomllib = None


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/wcb_factory.json"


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


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sha256_json(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def agent_instructions(path: Path) -> dict[str, Any]:
    content = path.read_text(encoding="utf-8")
    if tomllib is not None:
        agent = tomllib.loads(content)
        instructions = agent.get("instructions", {})
        if isinstance(instructions, dict):
            return instructions
        raise ValueError(f"agent instructions missing: {path}")

    # The factory's Python 3.9 runtime has no TOML module. Read only the two
    # JSON-compatible basic string keys required by this gate.
    section = ""
    selected: dict[str, str] = {}
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            continue
        if section != "instructions" or "=" not in line:
            continue
        key, raw_value = (part.strip() for part in line.split("=", 1))
        if key not in {"policy_source", "procedure_source"}:
            continue
        value = json.loads(raw_value)
        if not isinstance(value, str):
            raise ValueError(f"agent instruction path must be a string: {path}")
        selected[key] = value
    if {"policy_source", "procedure_source"} - selected.keys():
        raise ValueError(f"agent instruction sources missing: {path}")
    return selected


def workspace_path(raw: str, workspace: Path) -> Path:
    path = Path(raw)
    resolved = path.resolve() if path.is_absolute() else (workspace / path).resolve()
    try:
        resolved.relative_to(workspace)
    except ValueError as exc:
        raise ValueError(f"path outside workspace: {resolved}") from exc
    return resolved


def relative(path: Path, workspace: Path) -> str:
    return str(path.resolve().relative_to(workspace))


def station_spec(
    config: dict[str, Any],
    station: str,
) -> dict[str, Any]:
    raw = config.get("registered_station_tasks", {}).get(station)
    if not isinstance(raw, dict):
        raise ValueError(f"unregistered station: {station}")
    return raw


def rule_sources(
    config: dict[str, Any],
    station: str,
    workspace: Path,
) -> dict[str, Path]:
    spec = station_spec(config, station)
    agent_path = workspace_path(str(spec.get("agent_config") or ""), workspace)
    if not agent_path.is_file():
        raise ValueError(f"agent config missing: {agent_path}")
    instructions = agent_instructions(agent_path)
    sources = {
        "agent_config": agent_path,
        "policy_source": workspace_path(
            str(instructions.get("policy_source") or ""),
            workspace,
        ),
        "procedure_source": workspace_path(
            str(instructions.get("procedure_source") or ""),
            workspace,
        ),
    }
    missing = [str(path) for path in sources.values() if not path.is_file()]
    if missing:
        raise ValueError(f"rule source missing: {missing}")
    return sources


def rule_identity(
    config: dict[str, Any],
    station: str,
    workspace: Path,
) -> dict[str, Any]:
    spec = station_spec(config, station)
    sources = rule_sources(config, station, workspace)
    source_hashes = {
        label: {
            "path": relative(path, workspace),
            "sha256": sha256_file(path),
        }
        for label, path in sources.items()
    }
    cache_policy = (
        config.get("context_policy", {})
        .get("persistent_station_rule_cache", {})
    )
    identity = {
        "cache_schema_version": cache_policy.get("schema_version", 1),
        "workflow_version": str(config.get("workflow_version") or ""),
        "station": station,
        "expected_model": spec.get("expected_model"),
        "source_hashes": source_hashes,
        "context_policy_sha256": sha256_json(cache_policy),
    }
    return {
        **identity,
        "rule_fingerprint": sha256_json(identity),
    }


def receipt_path(
    config: dict[str, Any],
    station: str,
    workspace: Path,
) -> Path:
    policy = (
        config.get("context_policy", {})
        .get("persistent_station_rule_cache", {})
    )
    root = str(
        policy.get("receipt_root")
        or "jobs/Project Manager/Station Rule Cache"
    )
    return workspace_path(root, workspace) / f"{station}.json"


def compact_state(card: dict[str, Any]) -> dict[str, Any]:
    state = card.get("state", {})
    if not isinstance(state, dict):
        state = {}
    active = state.get("active_prompt_subset")
    if isinstance(active, dict):
        active = {
            key: active.get(key)
            for key in ("prompts", "subset_sha256")
            if key in active
        }
    return {
        key: state.get(key)
        for key in (
            "status",
            "current_station",
            "next_station",
            "latest_result",
            "next_action",
        )
        if key in state
    } | ({"active_prompt_subset": active} if active is not None else {})


def compact_language_translation_rubric(
    config: dict[str, Any],
) -> dict[str, Any] | None:
    rubric = config.get("language_translation_qc_rubric")
    if not isinstance(rubric, dict) or rubric.get("enabled") is not True:
        return None
    reference = rubric.get("source_reference", {})
    return {
        "enabled": True,
        "mode": rubric.get("mode"),
        "rubric_version": rubric.get("rubric_version"),
        "source_reference_sha256": (
            reference.get("sha256") if isinstance(reference, dict) else None
        ),
        "applies_when": rubric.get("applies_when", {}),
        "total_max": rubric.get("total_max"),
        "pass_score": rubric.get("pass_score"),
        "score_enforcement": rubric.get("score_enforcement"),
        "below_pass_score_recommended_status": rubric.get(
            "below_pass_score_recommended_status"
        ),
        "hard_gates_affect_status": rubric.get("hard_gates_affect_status"),
        "dimensions": rubric.get("dimensions", {}),
        "hard_gates": rubric.get("hard_gates", []),
        "required_fact_fields": rubric.get("required_fact_fields", []),
        "status_mapping": rubric.get("status_mapping", {}),
        "routine_rule": (
            "use this compact rubric; do not reread the source reference "
            "during routine QC"
        ),
    }


def load_work_identity(
    workspace: Path,
    job_card_raw: str | None,
    packet_raw: str | None,
) -> tuple[dict[str, Any], Path | None, Path | None]:
    packet_path = workspace_path(packet_raw, workspace) if packet_raw else None
    packet = load_json(packet_path) if packet_path else {}
    job_id = str(packet.get("job_id") or "")
    card_path = workspace_path(job_card_raw, workspace) if job_card_raw else None
    if card_path is None and job_id:
        candidate = (
            workspace
            / "jobs/Project Manager/Report ประจำวัน"
            / job_id
            / "job-card.json"
        )
        if candidate.is_file():
            card_path = candidate
    card = load_json(card_path) if card_path and card_path.is_file() else {}
    if not card and not packet:
        raise ValueError("--job-card or --packet is required")
    if packet and card:
        if packet.get("job_id") != card.get("job_id"):
            raise ValueError("packet/job-card job_id mismatch")
        if packet.get("workflow_version") != card.get("workflow_version"):
            raise ValueError("packet/job-card workflow_version mismatch")
    return card or packet, card_path, packet_path


def changed_sources(
    previous: dict[str, Any],
    current: dict[str, Any],
) -> list[str]:
    old = previous.get("source_hashes", {})
    new = current.get("source_hashes", {})
    changed = []
    for label, row in new.items():
        if old.get(label, {}).get("sha256") != row.get("sha256"):
            changed.append(str(row.get("path") or label))
    if previous.get("context_policy_sha256") != current.get(
        "context_policy_sha256"
    ):
        changed.append("config:context_policy.persistent_station_rule_cache")
    if previous.get("workflow_version") != current.get("workflow_version"):
        changed.append("config:workflow_version")
    return changed


def sync(
    config: dict[str, Any],
    station: str,
    thread_id: str,
    workspace: Path,
) -> dict[str, Any]:
    spec = station_spec(config, station)
    registered_thread = str(spec.get("thread_id") or "")
    if thread_id != registered_thread:
        raise ValueError("thread id does not match registered station")
    identity = rule_identity(config, station, workspace)
    receipt = {
        "schema_version": 1,
        "status": "RULE_CACHE_SYNCED",
        "station": station,
        "thread_id": thread_id,
        "synced_at": now_iso(),
        **identity,
    }
    path = receipt_path(config, station, workspace)
    atomic_json(path, receipt)
    return {
        "status": "RULE_CACHE_SYNCED",
        "station": station,
        "workflow_version": identity["workflow_version"],
        "rule_fingerprint": identity["rule_fingerprint"],
        "receipt": relative(path, workspace),
    }


def check(
    config: dict[str, Any],
    station: str,
    workspace: Path,
    job_card_raw: str | None,
    packet_raw: str | None,
    result_raw: str | None,
) -> tuple[dict[str, Any], int]:
    work, card_path, packet_path = load_work_identity(
        workspace,
        job_card_raw,
        packet_raw,
    )
    config_version = str(config.get("workflow_version") or "")
    work_version = str(work.get("workflow_version") or "")
    if not work_version or work_version != config_version:
        return {
            "status": "RULE_VERSION_MISMATCH",
            "station": station,
            "config_workflow_version": config_version,
            "work_workflow_version": work_version,
        }, 1

    identity = rule_identity(config, station, workspace)
    path = receipt_path(config, station, workspace)
    receipt = load_json(path) if path.is_file() else {}
    spec = station_spec(config, station)
    registered_thread = str(spec.get("thread_id") or "")
    cache_hit = (
        receipt.get("status") == "RULE_CACHE_SYNCED"
        and receipt.get("thread_id") == registered_thread
        and receipt.get("workflow_version") == config_version
        and receipt.get("rule_fingerprint") == identity["rule_fingerprint"]
    )
    if not cache_hit:
        return {
            "status": "RULE_CACHE_REFRESH_REQUIRED",
            "station": station,
            "workflow_version": config_version,
            "registered_thread_id": registered_thread,
            "rule_fingerprint": identity["rule_fingerprint"],
            "sources_to_refresh": changed_sources(receipt, identity),
            "next_action": "sync changed rule sources once before routine work",
        }, 1

    compact = {
        key: work.get(key)
        for key in (
            "job_id",
            "job_type",
            "workflow_version",
            "run_group_id",
            "test_run",
            "target_country",
            "resolved_on_image_language",
            "route",
            "required_set",
        )
        if key in work
    }
    if card_path:
        compact["state"] = compact_state(work)
    if station in {"Agent06", "Agent06A", "Agent06B", "Agent06C"}:
        rubric = compact_language_translation_rubric(config)
        if rubric is not None:
            compact["language_translation_qc_rubric"] = rubric
    return {
        "status": "RULE_CACHE_HIT",
        "station": station,
        "thread_id": registered_thread,
        "workflow_version": config_version,
        "rule_fingerprint": identity["rule_fingerprint"],
        "work_context": compact,
        "paths": {
            "job_card": relative(card_path, workspace) if card_path else None,
            "packet": relative(packet_path, workspace) if packet_path else None,
            "result": (
                relative(workspace_path(result_raw, workspace), workspace)
                if result_raw
                else None
            ),
        },
        "model_read_policy": {
            "rule_sources": "DO_NOT_REREAD_ON_CACHE_HIT",
            "job_card": "PASS_TO_SCRIPTS; USE_COMPACT_WORK_CONTEXT",
            "allowed": "current staged packet and files explicitly referenced by it",
        },
    }, 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", default=str(ROOT))
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    subparsers = parser.add_subparsers(dest="command", required=True)

    sync_parser = subparsers.add_parser("sync")
    sync_parser.add_argument("--station", required=True)
    sync_parser.add_argument("--thread-id", required=True)

    check_parser = subparsers.add_parser("check")
    check_parser.add_argument("--station", required=True)
    check_parser.add_argument("--job-card")
    check_parser.add_argument("--packet")
    check_parser.add_argument("--result")
    args = parser.parse_args()

    workspace = Path(args.workspace).resolve()
    config = load_json(Path(args.config).resolve())
    if args.command == "sync":
        payload = sync(config, args.station, args.thread_id, workspace)
        code = 0
    else:
        payload, code = check(
            config,
            args.station,
            workspace,
            args.job_card,
            args.packet,
            args.result,
        )
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
