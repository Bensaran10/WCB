#!/usr/bin/env python3
"""Stage and validate an Agent04 safe-zone mini-check before Language QC."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/wcb_factory.json"
CLEAR = "CLEAR"
OVERLAP = "OVERLAP"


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


def atomic_copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=target.suffix,
        dir=target.parent,
    )
    os.close(fd)
    try:
        shutil.copy2(source, temporary)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def relative(path: Path, workspace: Path) -> str:
    try:
        return str(path.resolve().relative_to(workspace))
    except ValueError:
        return str(path.resolve())


def validate_inputs(
    card: dict[str, Any],
    packet: dict[str, Any],
    config: dict[str, Any],
) -> tuple[str, str, list[str]]:
    job_id = str(card.get("job_id") or "")
    workflow_version = str(card.get("workflow_version") or "")
    required = card.get("required_set")
    if not job_id or not workflow_version:
        raise SystemExit("job card is missing job_id/workflow_version")
    if config.get("workflow_version") != workflow_version:
        raise SystemExit("job/config RULE_VERSION_MISMATCH")
    if packet.get("job_id") != job_id:
        raise SystemExit("job/packet job_id mismatch")
    if packet.get("workflow_version") != workflow_version:
        raise SystemExit("job/packet RULE_VERSION_MISMATCH")
    if not isinstance(required, list) or not required:
        raise SystemExit("job required_set missing")
    if packet.get("required_set") != required:
        raise SystemExit("job/packet required_set mismatch")
    return job_id, workflow_version, [str(prompt) for prompt in required]


def configured_warning_codes(config: dict[str, Any]) -> set[str]:
    raw = (
        config.get("review_pre_qc", {})
        .get("safe_zone_triage", {})
        .get(
            "trigger_warnings",
            [
                "SAFE_ZONE_HIGH_VISUAL_VARIANCE",
                "SAFE_ZONE_HIGH_EDGE_DENSITY",
            ],
        )
    )
    if not isinstance(raw, list):
        raise SystemExit("review_pre_qc.safe_zone_triage.trigger_warnings must be a list")
    return {str(value) for value in raw}


def suspect_rows(
    packet: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    trigger_codes = configured_warning_codes(config)
    rows: dict[str, dict[str, Any]] = {}
    items = packet.get("items")
    if not isinstance(items, dict):
        raise SystemExit("review QC packet items missing")
    for prompt in packet.get("required_set", []):
        item = items.get(prompt)
        if not isinstance(item, dict):
            raise SystemExit(f"{prompt}: review QC packet item missing")
        safe_zone = item.get("safe_zone")
        warnings = safe_zone.get("warnings", []) if isinstance(safe_zone, dict) else []
        matched = [str(code) for code in warnings if str(code) in trigger_codes]
        if not matched:
            continue
        rows[str(prompt)] = {
            "prompt": str(prompt),
            "image_path": item.get("image_path"),
            "image_sha256": item.get("image_sha256"),
            "safe_zone_crop": item.get("safe_zone_crop"),
            "safe_zone_crop_sha256": item.get("safe_zone_crop_sha256"),
            "safe_zone": safe_zone,
            "warnings": matched,
        }
    return rows


def validate_packet_images(
    packet: dict[str, Any],
    workspace: Path,
) -> dict[str, Path]:
    result: dict[str, Path] = {}
    items = packet.get("items", {})
    for prompt in packet.get("required_set", []):
        item = items.get(prompt, {})
        source = (workspace / str(item.get("image_path") or "")).resolve()
        expected = str(item.get("image_sha256") or "")
        if not source.is_file():
            raise SystemExit(f"{prompt}: packet image missing: {source}")
        if not expected or sha256_file(source) != expected:
            raise SystemExit(f"{prompt}: packet image checksum mismatch")
        result[str(prompt)] = source
    return result


def validate_suspect_crops(
    suspects: dict[str, dict[str, Any]],
    workspace: Path,
) -> None:
    for prompt, row in suspects.items():
        raw_path = str(row.get("safe_zone_crop") or "")
        expected = str(row.get("safe_zone_crop_sha256") or "")
        if not raw_path or not expected:
            raise SystemExit(f"{prompt}: safe-zone crop evidence missing")
        path = (workspace / raw_path).resolve()
        try:
            path.relative_to(workspace)
        except ValueError as exc:
            raise SystemExit(
                f"{prompt}: safe-zone crop is outside workspace"
            ) from exc
        if not path.is_file() or sha256_file(path) != expected:
            raise SystemExit(f"{prompt}: safe-zone crop checksum mismatch")


def triage_paths(
    workspace: Path,
    job_id: str,
    config: dict[str, Any],
) -> tuple[Path, Path]:
    policy = config.get("review_pre_qc", {}).get("safe_zone_triage", {})
    request_template = policy.get(
        "request_path",
        "jobs/QC/Report/{job_id}/safe-zone-triage-request.json",
    )
    result_template = policy.get(
        "result_path",
        "jobs/QC/Report/{job_id}/safe-zone-triage-result.json",
    )
    return (
        (workspace / str(request_template).format(job_id=job_id)).resolve(),
        (workspace / str(result_template).format(job_id=job_id)).resolve(),
    )


def valid_clearance(
    path: Path,
    job_id: str,
    workflow_version: str,
    suspects: dict[str, dict[str, Any]],
) -> tuple[bool, list[str]]:
    if not path.is_file():
        return False, ["clearance_missing"]
    result = load_json(path)
    reasons: list[str] = []
    if result.get("job_id") != job_id:
        reasons.append("job_id_mismatch")
    if result.get("workflow_version") != workflow_version:
        reasons.append("workflow_version_mismatch")
    if result.get("status") != "SAFE_ZONE_CLEAR":
        reasons.append("status_not_clear")
    decisions = result.get("decisions")
    if not isinstance(decisions, dict) or set(decisions) != set(suspects):
        reasons.append("suspect_set_mismatch")
        decisions = {}
    for prompt, suspect in suspects.items():
        row = decisions.get(prompt, {})
        if not isinstance(row, dict):
            reasons.append(f"{prompt}:decision_missing")
            continue
        if row.get("decision") != CLEAR:
            reasons.append(f"{prompt}:not_clear")
        if row.get("image_sha256") != suspect.get("image_sha256"):
            reasons.append(f"{prompt}:checksum_mismatch")
        if row.get("safe_zone_crop_sha256") != suspect.get(
            "safe_zone_crop_sha256"
        ):
            reasons.append(f"{prompt}:crop_checksum_mismatch")
        if row.get("inspected_full_frame") is not True:
            reasons.append(f"{prompt}:full_frame_not_inspected")
        if row.get("inspected_safe_zone_crop") is not True:
            reasons.append(f"{prompt}:crop_not_inspected")
    return not reasons, reasons


def command_status(args: argparse.Namespace) -> int:
    workspace = Path(args.workspace).resolve()
    config = load_json(Path(args.config).resolve())
    card = load_json(Path(args.job_card).resolve())
    packet = load_json(Path(args.packet).resolve())
    job_id, workflow_version, _ = validate_inputs(card, packet, config)
    suspects = suspect_rows(packet, config)
    if suspects:
        validate_suspect_crops(suspects, workspace)
    _, result_path = triage_paths(workspace, job_id, config)
    if not suspects:
        payload = {
            "status": "NOT_REQUIRED",
            "job_id": job_id,
            "suspect_prompts": [],
            "next_station": "Agent06",
        }
    else:
        cleared, reasons = valid_clearance(
            result_path,
            job_id,
            workflow_version,
            suspects,
        )
        payload = {
            "status": "CLEARED" if cleared else "REVIEW_REQUIRED",
            "job_id": job_id,
            "suspect_prompts": list(suspects),
            "clearance_path": relative(result_path, workspace),
            "clearance_invalid_reasons": [] if cleared else reasons,
            "next_station": "Agent06" if cleared else "Agent04",
        }
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    return 0


def command_request(args: argparse.Namespace) -> int:
    workspace = Path(args.workspace).resolve()
    config = load_json(Path(args.config).resolve())
    card_path = Path(args.job_card).resolve()
    packet_path = Path(args.packet).resolve()
    card = load_json(card_path)
    packet = load_json(packet_path)
    job_id, workflow_version, required = validate_inputs(card, packet, config)
    suspects = suspect_rows(packet, config)
    request_path, result_path = triage_paths(workspace, job_id, config)
    if not suspects:
        print(json.dumps({
            "status": "NOT_REQUIRED",
            "job_id": job_id,
            "suspect_prompts": [],
            "next_station": "Agent06",
        }, ensure_ascii=False, separators=(",", ":")))
        return 0
    cleared, _ = valid_clearance(
        result_path,
        job_id,
        workflow_version,
        suspects,
    )
    if cleared:
        print(json.dumps({
            "status": "ALREADY_CLEARED",
            "job_id": job_id,
            "suspect_prompts": list(suspects),
            "clearance_path": relative(result_path, workspace),
            "next_station": "Agent06",
        }, ensure_ascii=False, separators=(",", ":")))
        return 0

    sources = validate_packet_images(packet, workspace)
    validate_suspect_crops(suspects, workspace)
    qc_input = workspace / "jobs/QC/input" / job_id
    staged: list[dict[str, str]] = []
    for prompt in required:
        source = sources[prompt]
        target = qc_input / f"{prompt}.png"
        if not target.is_file() or sha256_file(target) != sha256_file(source):
            atomic_copy(source, target)
        staged.append({
            "prompt": prompt,
            "path": relative(target, workspace),
            "sha256": sha256_file(target),
        })

    request = {
        "schema_version": 1,
        "workflow_version": workflow_version,
        "status": "SAFE_ZONE_REVIEW_REQUIRED",
        "job_id": job_id,
        "created_at": now_iso(),
        "authority": "Agent04",
        "automatic_fail": False,
        "job_card": relative(card_path, workspace),
        "review_qc_packet": relative(packet_path, workspace),
        "required_set": required,
        "suspect_prompts": list(suspects),
        "suspects": suspects,
        "staged_full_set": staged,
        "next_station": "Agent04",
        "next_action": "Agent04 inspects only suspect full frames and safe-zone crops",
    }
    atomic_json(request_path, request)
    print(json.dumps({
        "status": request["status"],
        "job_id": job_id,
        "request_path": relative(request_path, workspace),
        "suspect_prompts": list(suspects),
        "next_station": "Agent04",
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


def normalize_decisions(
    raw: Any,
    suspects: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    if not isinstance(raw, dict) or set(raw) != set(suspects):
        raise SystemExit("decisions must exactly cover the suspect Prompt set")
    result: dict[str, dict[str, Any]] = {}
    for prompt, value in raw.items():
        row = {"decision": value} if isinstance(value, str) else value
        if not isinstance(row, dict):
            raise SystemExit(f"{prompt}: decision object required")
        decision = str(row.get("decision") or "").upper()
        if decision not in {CLEAR, OVERLAP}:
            raise SystemExit(f"{prompt}: decision must be CLEAR or OVERLAP")
        if row.get("inspected_full_frame") is not True:
            raise SystemExit(f"{prompt}: inspected_full_frame=true is required")
        if row.get("inspected_safe_zone_crop") is not True:
            raise SystemExit(
                f"{prompt}: inspected_safe_zone_crop=true is required"
            )
        note = str(row.get("note") or "").strip()
        if not note:
            raise SystemExit(f"{prompt}: nonblank note is required")
        result[prompt] = {
            "decision": decision,
            "note": note,
            "inspected_full_frame": True,
            "inspected_safe_zone_crop": True,
            "image_sha256": suspects[prompt].get("image_sha256"),
            "safe_zone_crop_sha256": suspects[prompt].get(
                "safe_zone_crop_sha256"
            ),
            "warnings": suspects[prompt].get("warnings", []),
        }
    return result


def command_resolve(args: argparse.Namespace) -> int:
    workspace = Path(args.workspace).resolve()
    config = load_json(Path(args.config).resolve())
    card = load_json(Path(args.job_card).resolve())
    packet = load_json(Path(args.packet).resolve())
    job_id, workflow_version, required = validate_inputs(card, packet, config)
    suspects = suspect_rows(packet, config)
    if not suspects:
        raise SystemExit("safe-zone triage is not required")
    validate_packet_images(packet, workspace)
    validate_suspect_crops(suspects, workspace)
    raw_decisions = json.loads(args.decisions_json)
    decisions = normalize_decisions(raw_decisions, suspects)
    request_path, result_path = triage_paths(workspace, job_id, config)
    if not request_path.is_file():
        raise SystemExit("safe-zone triage request is missing")
    request = load_json(request_path)
    if (
        request.get("job_id") != job_id
        or request.get("workflow_version") != workflow_version
        or request.get("suspect_prompts") != list(suspects)
    ):
        raise SystemExit("safe-zone triage request is stale")

    overlaps = [
        prompt
        for prompt, row in decisions.items()
        if row["decision"] == OVERLAP
    ]
    status = "SAFE_ZONE_OVERLAP_CONFIRMED" if overlaps else "SAFE_ZONE_CLEAR"
    staged: list[dict[str, str]] = []
    if not overlaps:
        language_input = workspace / "jobs/Language QC/input" / job_id
        sources = validate_packet_images(packet, workspace)
        for prompt in required:
            source = sources[prompt]
            target = language_input / f"{prompt}.png"
            if not target.is_file() or sha256_file(target) != sha256_file(source):
                atomic_copy(source, target)
            staged.append({
                "prompt": prompt,
                "path": relative(target, workspace),
                "sha256": sha256_file(target),
            })

    result = {
        "schema_version": 1,
        "workflow_version": workflow_version,
        "status": status,
        "job_id": job_id,
        "created_at": now_iso(),
        "authority": "Agent04",
        "automatic_decision": False,
        "request_path": relative(request_path, workspace),
        "suspect_prompts": list(suspects),
        "decisions": decisions,
        "overlap_prompts": overlaps,
        "staged_language_qc_full_set": staged,
        "next_station": "Agent02" if overlaps else "Agent06",
    }
    atomic_json(result_path, result)
    print(json.dumps({
        "status": status,
        "job_id": job_id,
        "result_path": relative(result_path, workspace),
        "overlap_prompts": overlaps,
        "next_station": result["next_station"],
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in ("status", "request", "resolve"):
        command = subparsers.add_parser(name)
        command.add_argument("--job-card", required=True)
        command.add_argument("--packet", required=True)
        command.add_argument("--workspace", default=str(ROOT))
        command.add_argument("--config", default=str(DEFAULT_CONFIG))
        if name == "resolve":
            command.add_argument("--decisions-json", required=True)
    args = parser.parse_args()
    if args.command == "status":
        return command_status(args)
    if args.command == "request":
        return command_request(args)
    return command_resolve(args)


if __name__ == "__main__":
    raise SystemExit(main())
