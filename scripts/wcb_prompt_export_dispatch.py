#!/usr/bin/env python3
"""Automatically export Prompt-level Agent04 PASS results."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/wcb_factory.json"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def load_object(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise SystemExit(f"{label} is missing: {path}")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise SystemExit(f"{label} must be a JSON object: {path}")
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


def append_event(card_path: Path, event: str, **facts: Any) -> None:
    audit_path = card_path.with_name("audit-events.ndjson")
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    with audit_path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        handle.seek(0, os.SEEK_END)
        handle.write(json.dumps({
            "at": now_iso(),
            "event": event,
            **facts,
        }, ensure_ascii=False, separators=(",", ":")) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def run(command: list[str], workspace: Path) -> dict[str, Any]:
    completed = subprocess.run(
        command,
        cwd=workspace,
        text=True,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        raise SystemExit(completed.stderr or completed.stdout)
    try:
        value = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise SystemExit(
            f"automatic export command returned invalid JSON: {completed.stdout}"
        ) from exc
    if not isinstance(value, dict):
        raise SystemExit("automatic export command must return a JSON object")
    return value


def resolve_inside_workspace(raw: str, workspace: Path, label: str) -> Path:
    path = Path(raw)
    resolved = path.resolve() if path.is_absolute() else (workspace / path).resolve()
    try:
        resolved.relative_to(workspace)
    except ValueError as exc:
        raise SystemExit(f"{label} is outside workspace: {resolved}") from exc
    return resolved


def ensure_output_lock(
    card_path: Path,
    config: dict[str, Any],
    workspace: Path,
) -> Path:
    lock_path = card_path.with_suffix(".lock")
    with lock_path.open("a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        card = load_object(card_path, "job card")
        facts = card.setdefault("state", {}).setdefault("facts", {})
        final_policy = config.get("final_output", {})
        lock_field = str(
            final_policy.get("locked_dir_fact") or "locked_final_output_dir"
        )
        raw = facts.get(lock_field)
        if not isinstance(raw, str) or not raw.strip():
            policy = config.get("automatic_prompt_export", {})
            template = str(
                policy.get("fallback_output_dir")
                or "output/{yyyymmdd}/auto/{job_id}"
            )
            date = datetime.now(ZoneInfo("Asia/Bangkok")).strftime("%Y%m%d")
            raw = template.format(yyyymmdd=date, job_id=card["job_id"])
            facts[lock_field] = raw
            facts["locked_final_output_dir_owner"] = (
                "AUTOMATIC_PROMPT_EXPORT_SCRIPT"
            )
            facts["locked_final_output_dir_at"] = now_iso()
            atomic_json(card_path, card)
        output_dir = resolve_inside_workspace(raw, workspace, lock_field)
        output_root = (workspace / "output").resolve()
        try:
            output_dir.relative_to(output_root)
        except ValueError as exc:
            raise SystemExit(
                f"{lock_field} must be inside {output_root}"
            ) from exc
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-card", required=True)
    parser.add_argument("--agent04-result", required=True)
    parser.add_argument("--workspace", default=str(ROOT))
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    args = parser.parse_args()

    workspace = Path(args.workspace).resolve()
    config_path = Path(args.config).resolve()
    config = load_object(config_path, "config")
    card_path = Path(args.job_card).resolve()
    card = load_object(card_path, "job card")
    result_path = Path(args.agent04_result).resolve()
    result = load_object(result_path, "immutable Agent04 result")
    job_id = str(card.get("job_id") or "")
    allowed = set(
        config.get("automatic_prompt_export", {}).get(
            "trigger_statuses",
            [
                "QC_PASS_READY_FOR_WEBP_EXPORT",
                "PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT",
            ],
        )
    )
    if (
        result.get("job_id") != job_id
        or result.get("station") != "Agent04"
        or result.get("status") not in allowed
        or not result.get("done")
    ):
        raise SystemExit("Agent04 result is not eligible for automatic export")

    gate = config.get("final_output", {}).get("agent04_export_gate", {})
    input_dir = (
        workspace
        / str(gate.get("approved_png_dir", "jobs/QC/output/{job_id}")).format(
            job_id=job_id
        )
    ).resolve()
    output_dir = ensure_output_lock(card_path, config, workspace)
    append_event(
        card_path,
        "PROMPT_EXPORT_DISPATCHED",
        station="MCP_WEBP_EXPORT",
        source_station="Agent04",
        source_result_path=str(result_path),
        prompts=result["done"],
    )

    guard_result = run([
        sys.executable,
        str(ROOT / "scripts/wcb_webp_export_guard.py"),
        "--job-card", str(card_path),
        "--agent04-result", str(result_path),
        "--input-dir", str(input_dir),
        "--workspace", str(workspace),
        "--config", str(config_path),
    ], workspace)
    guard_path = resolve_inside_workspace(
        str(guard_result["guard"]),
        workspace,
        "WebP export permit",
    )
    export_batch_id = str(guard_result["export_batch_id"])
    manifest_template = str(
        config.get("automatic_prompt_export", {}).get("manifest_path")
        or (
            "jobs/Project Manager/Report ประจำวัน/{job_id}/"
            "webp-export-manifests/{export_batch_id}.json"
        )
    )
    manifest_path = (
        workspace
        / manifest_template.format(
            job_id=job_id,
            export_batch_id=export_batch_id,
        )
    ).resolve()
    export_result = run([
        sys.executable,
        str(ROOT / "scripts/wcb_export_webp.py"),
        "--job-id", job_id,
        "--job-card", str(card_path),
        "--guard", str(guard_path),
        "--input-dir", str(input_dir),
        "--output-dir", str(output_dir),
        "--workspace", str(workspace),
        "--manifest", str(manifest_path),
    ], workspace)

    current_station = (
        load_object(card_path, "job card")
        .get("state", {})
        .get("current_station")
    )
    if current_station == "PM_FINAL":
        advanced = {"status": "ALREADY_AT_PM_FINAL"}
    else:
        station_result = run([
            sys.executable,
            str(ROOT / "scripts/wcb_station_result.py"),
            "--job-card", str(card_path),
            "--station", "MCP_WEBP_EXPORT",
            "--status", "WEBP_EXPORT_PASS",
            "--done", ",".join(str(value) for value in result["done"]),
            "--next-station", "PM_FINAL",
            "--next-action", "PM finalize only when every Prompt is exported or stopped",
            "--manifest-path", str(manifest_path),
            "--workspace", str(workspace),
            "--config", str(config_path),
        ], workspace)
        advanced = run([
            sys.executable,
            str(ROOT / "scripts/wcb_job_state.py"),
            "advance",
            "--job-card", str(card_path),
            "--result", str(station_result["result"]),
            "--workspace", str(workspace),
            "--config", str(config_path),
        ], workspace)
    append_event(
        card_path,
        "PROMPT_EXPORT_RESULT",
        station="MCP_WEBP_EXPORT",
        status=export_result["status"],
        export_batch_id=export_batch_id,
        prompts=result["done"],
        permit_path=str(guard_path),
        manifest_path=str(manifest_path),
    )
    print(json.dumps({
        "status": export_result["status"],
        "job_id": job_id,
        "export_batch_id": export_batch_id,
        "approved_prompts": result["done"],
        "permit": str(guard_path),
        "manifest": str(manifest_path),
        "output_dir": str(output_dir),
        "job_state": advanced.get("status"),
        "next_station": "PM_FINAL",
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
