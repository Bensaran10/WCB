#!/usr/bin/env python3
"""Persist checksum-bound Agent06 Prompt facts for safe system-error recovery."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from wcb_repair_subset import load_active_subset


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/wcb_factory.json"
PROMPT_RE = re.compile(r"^Prompt([0-9]+)")
PASS_DECISIONS = {"LANGUAGE_PASS", "NO_VISIBLE_TEXT_CONFIRMED"}
ALLOWED_DECISIONS = PASS_DECISIONS | {"FIX_TEXT", "LANGUAGE_BLOCKED"}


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


def canonical_json_sha(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def normalize_packet_scope(packet: dict[str, Any]) -> dict[str, Any]:
    if not packet.get("prompt") or not isinstance(packet.get("item"), dict):
        return packet
    expected_sha = packet.get("packet_sha256")
    identity = {
        key: value for key, value in packet.items() if key != "packet_sha256"
    }
    if expected_sha != canonical_json_sha(identity):
        raise SystemExit("per-Prompt review QC packet checksum mismatch")
    prompt = normalize_prompt(str(packet["prompt"]))
    return {
        **packet,
        "required_set": [prompt],
        "items": {prompt: packet["item"]},
    }


def normalize_prompt(value: str) -> str:
    match = PROMPT_RE.match(value.strip())
    if not match:
        raise ValueError(f"invalid Prompt identifier: {value}")
    return f"Prompt{int(match.group(1))}"


def parse_expected(raw: str | None, required: list[str]) -> list[str]:
    if not raw:
        return list(required)
    expected: list[str] = []
    for value in raw.split(","):
        if not value.strip():
            continue
        prompt = normalize_prompt(value)
        if prompt not in expected:
            expected.append(prompt)
    unknown = sorted(set(expected) - set(required))
    if unknown:
        raise SystemExit(f"expected set contains unknown Prompts: {unknown}")
    if not expected:
        raise SystemExit("expected Prompt set must not be empty")
    return expected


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
    packet_required = packet.get("required_set")
    if (
        not isinstance(packet_required, list)
        or not packet_required
        or not set(packet_required).issubset(set(required))
    ):
        raise SystemExit("job/packet required_set mismatch")
    return (
        job_id,
        workflow_version,
        [str(prompt) for prompt in packet_required],
    )


def validate_repair_scope(
    card: dict[str, Any],
    packet: dict[str, Any],
    workspace: Path,
) -> None:
    subset = load_active_subset(card, workspace)
    packet_subset_sha = packet.get("repair_subset_sha256")
    if subset is None:
        if packet_subset_sha:
            raise SystemExit("packet carries inactive repair subset checksum")
        return
    if packet_subset_sha != subset["subset_sha256"]:
        raise SystemExit("Agent06 packet repair subset checksum mismatch")
    packet_prompts = set(packet.get("required_set", []))
    if not packet_prompts.issubset(set(subset["prompts"])):
        raise SystemExit("Agent06 packet Prompt is outside active repair subset")
    for prompt in packet_prompts:
        packet_round = (
            packet.get("repair_round")
            if packet.get("prompt") == prompt
            else packet.get("repair_round_by_prompt", {}).get(prompt)
        )
        if packet_round != subset["items"][prompt]["repair_round"]:
            raise SystemExit(f"{prompt}: Agent06 packet repair round mismatch")


def checkpoint_path(
    workspace: Path,
    job_id: str,
    config: dict[str, Any],
) -> Path:
    template = (
        config.get("language_qc_checkpoint", {})
        .get(
            "path",
            "jobs/Language QC/Report/{job_id}/language-qc-checkpoint.json",
        )
    )
    return (workspace / str(template).format(job_id=job_id)).resolve()


def prompt_fingerprint(packet: dict[str, Any], prompt: str) -> str:
    item = packet.get("items", {}).get(prompt)
    if not isinstance(item, dict):
        raise SystemExit(f"{prompt}: review QC packet item missing")
    dependencies = item.get("dependencies")
    if not isinstance(dependencies, dict) or not dependencies:
        raise SystemExit(f"{prompt}: dependency map missing")
    return canonical_json_sha({
        "prompt": prompt,
        "image_sha256": item.get("image_sha256"),
        "dimensions": item.get("dimensions"),
        "dependencies": dependencies,
        "approved_visible_text": item.get("approved_visible_text"),
        "on_image_language": item.get("on_image_language"),
    })


def fact_prompt(row: dict[str, Any]) -> str:
    raw = row.get("prompt") or row.get("file") or row.get("filename")
    return normalize_prompt(str(raw or ""))


def fact_decision(row: dict[str, Any]) -> str:
    return str(row.get("status") or row.get("decision") or "").upper()


def validate_fact(
    packet: dict[str, Any],
    prompt: str,
    row: dict[str, Any],
) -> str:
    if fact_prompt(row) != prompt:
        raise SystemExit(f"{prompt}: fact Prompt mismatch")
    decision = fact_decision(row)
    if decision not in ALLOWED_DECISIONS:
        raise SystemExit(f"{prompt}: invalid Language QC decision: {decision!r}")
    packet_item = packet["items"][prompt]
    actual_sha = str(row.get("image_sha256") or row.get("sha256") or "")
    if not actual_sha or actual_sha != packet_item.get("image_sha256"):
        raise SystemExit(f"{prompt}: fact image checksum mismatch")
    dimensions = row.get("dimensions")
    if dimensions is not None and dimensions != packet_item.get("dimensions"):
        raise SystemExit(f"{prompt}: fact dimensions mismatch")
    repair_subset_sha = packet.get("repair_subset_sha256")
    if (
        repair_subset_sha
        and row.get("repair_subset_sha256") != repair_subset_sha
    ):
        raise SystemExit(f"{prompt}: fact repair subset checksum mismatch")
    return decision


def load_or_create_checkpoint(
    path: Path,
    job_id: str,
    workflow_version: str,
) -> dict[str, Any]:
    if path.is_file():
        checkpoint = load_json(path)
        if checkpoint.get("job_id") != job_id:
            raise SystemExit("checkpoint job_id mismatch")
        if checkpoint.get("workflow_version") != workflow_version:
            raise SystemExit("checkpoint RULE_VERSION_MISMATCH")
        if not isinstance(checkpoint.get("items"), dict):
            raise SystemExit("checkpoint items missing")
        return checkpoint
    return {
        "schema_version": 1,
        "workflow_version": workflow_version,
        "status": "IN_PROGRESS",
        "job_id": job_id,
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "items": {},
    }


def checkpoint_status(
    checkpoint: dict[str, Any],
    packet: dict[str, Any],
    expected: list[str],
) -> dict[str, Any]:
    completed: list[str] = []
    pending: list[str] = []
    invalidated: dict[str, str] = {}
    items = checkpoint.get("items", {})
    for prompt in expected:
        entry = items.get(prompt)
        if not isinstance(entry, dict):
            pending.append(prompt)
            continue
        expected_fingerprint = prompt_fingerprint(packet, prompt)
        if entry.get("fingerprint") != expected_fingerprint:
            pending.append(prompt)
            invalidated[prompt] = "dependency_or_image_changed"
            continue
        row = entry.get("fact")
        if not isinstance(row, dict):
            pending.append(prompt)
            invalidated[prompt] = "fact_missing"
            continue
        try:
            decision = validate_fact(packet, prompt, row)
        except (ValueError, SystemExit):
            pending.append(prompt)
            invalidated[prompt] = "fact_validation_failed"
            continue
        if decision not in PASS_DECISIONS:
            pending.append(prompt)
            invalidated[prompt] = f"decision_not_reusable:{decision}"
            continue
        completed.append(prompt)
    return {
        "completed_prompts": completed,
        "pending_prompts": pending,
        "invalidated_prompts": invalidated,
    }


def command_record(args: argparse.Namespace) -> int:
    workspace = Path(args.workspace).resolve()
    config = load_json(Path(args.config).resolve())
    card = load_json(Path(args.job_card).resolve())
    packet = normalize_packet_scope(load_json(Path(args.packet).resolve()))
    job_id, workflow_version, required = validate_inputs(card, packet, config)
    validate_repair_scope(card, packet, workspace)
    prompt = normalize_prompt(args.prompt)
    if prompt not in required:
        raise SystemExit(f"{prompt}: outside job required_set")
    if bool(args.fact_json) == bool(args.fact_file):
        raise SystemExit("provide exactly one of --fact-json or --fact-file")
    row = (
        json.loads(args.fact_json)
        if args.fact_json
        else load_json(Path(args.fact_file).resolve())
    )
    if not isinstance(row, dict):
        raise SystemExit("fact must be a JSON object")
    decision = validate_fact(packet, prompt, row)
    path = checkpoint_path(workspace, job_id, config)
    checkpoint = load_or_create_checkpoint(path, job_id, workflow_version)
    fingerprint = prompt_fingerprint(packet, prompt)
    prior = checkpoint["items"].get(prompt)
    if (
        isinstance(prior, dict)
        and prior.get("fingerprint") == fingerprint
        and prior.get("fact") == row
    ):
        idempotency = "ALREADY_RECORDED"
    else:
        checkpoint["items"][prompt] = {
            "fingerprint": fingerprint,
            "recorded_at": now_iso(),
            "decision": decision,
            "fact": row,
        }
        checkpoint["status"] = "IN_PROGRESS"
        checkpoint.pop("finalized_at", None)
        checkpoint.pop("final_fact_sheet", None)
        checkpoint["updated_at"] = now_iso()
        atomic_json(path, checkpoint)
        idempotency = "RECORDED"
    print(json.dumps({
        "status": "PASS",
        "idempotency": idempotency,
        "job_id": job_id,
        "prompt": prompt,
        "decision": decision,
        "checkpoint": str(path),
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


def command_status(args: argparse.Namespace) -> int:
    workspace = Path(args.workspace).resolve()
    config = load_json(Path(args.config).resolve())
    card = load_json(Path(args.job_card).resolve())
    packet = normalize_packet_scope(load_json(Path(args.packet).resolve()))
    job_id, workflow_version, required = validate_inputs(card, packet, config)
    validate_repair_scope(card, packet, workspace)
    expected = parse_expected(args.expected, required)
    path = checkpoint_path(workspace, job_id, config)
    checkpoint = load_or_create_checkpoint(path, job_id, workflow_version)
    status = checkpoint_status(checkpoint, packet, expected)
    print(json.dumps({
        "status": "COMPLETE" if not status["pending_prompts"] else "IN_PROGRESS",
        "job_id": job_id,
        "expected_prompts": expected,
        "checkpoint": str(path),
        **status,
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


def command_finalize(args: argparse.Namespace) -> int:
    workspace = Path(args.workspace).resolve()
    config = load_json(Path(args.config).resolve())
    card = load_json(Path(args.job_card).resolve())
    packet = normalize_packet_scope(load_json(Path(args.packet).resolve()))
    job_id, workflow_version, required = validate_inputs(card, packet, config)
    validate_repair_scope(card, packet, workspace)
    expected = parse_expected(args.expected, required)
    path = checkpoint_path(workspace, job_id, config)
    checkpoint = load_or_create_checkpoint(path, job_id, workflow_version)
    status = checkpoint_status(checkpoint, packet, expected)
    if status["pending_prompts"]:
        raise SystemExit(
            "checkpoint incomplete: " + ",".join(status["pending_prompts"])
        )
    metadata: dict[str, Any] = {}
    if args.metadata_json:
        metadata = json.loads(args.metadata_json)
        if not isinstance(metadata, dict):
            raise SystemExit("--metadata-json must be a JSON object")
        reserved = {
            "schema_version",
            "station",
            "status",
            "job_id",
            "workflow_version",
            "checked_at",
            "checkpoint_path",
            "checkpoint_recovery_mode",
            "expected_prompts",
            "images",
            "items",
        }
        conflicts = sorted(reserved.intersection(metadata))
        if conflicts:
            raise SystemExit(
                "--metadata-json contains reserved keys: "
                + ",".join(conflicts)
            )
    images = [
        checkpoint["items"][prompt]["fact"]
        for prompt in expected
    ]
    output = (
        Path(args.output).resolve()
        if args.output
        else workspace
        / "jobs/Language QC/Report"
        / job_id
        / "qc-fact-sheet.json"
    )
    expected_parent = (
        workspace / "jobs/Language QC/Report" / job_id
    ).resolve()
    if output.parent != expected_parent:
        raise SystemExit(f"output must be under {expected_parent}")
    result = {
        "schema_version": 1,
        "station": "Agent06",
        "status": "LANGUAGE_PASS",
        "job_id": job_id,
        "workflow_version": workflow_version,
        "repair_subset_sha256": packet.get("repair_subset_sha256"),
        "checked_at": now_iso(),
        "checkpoint_path": str(path),
        "checkpoint_recovery_mode": "CHECKSUM_DEPENDENCY_GATED",
        "expected_prompts": expected,
        **metadata,
        "images": images,
        "items": {
            prompt: {
                "status": fact_decision(
                    checkpoint["items"][prompt]["fact"]
                ),
                "image_sha256": packet["items"][prompt]["image_sha256"],
                "dimensions": packet["items"][prompt].get("dimensions"),
                "dependencies": packet["items"][prompt]["dependencies"],
                "checkpoint_fingerprint": checkpoint["items"][prompt][
                    "fingerprint"
                ],
            }
            for prompt in expected
        },
    }
    atomic_json(output, result)
    checkpoint["status"] = "FINALIZED"
    checkpoint["finalized_at"] = now_iso()
    checkpoint["final_fact_sheet"] = str(output)
    atomic_json(path, checkpoint)
    print(json.dumps({
        "status": "PASS",
        "job_id": job_id,
        "output": str(output),
        "checkpoint": str(path),
        "prompts": expected,
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in ("record", "status", "finalize"):
        command = subparsers.add_parser(name)
        command.add_argument("--job-card", required=True)
        command.add_argument("--packet", required=True)
        command.add_argument("--workspace", default=str(ROOT))
        command.add_argument("--config", default=str(DEFAULT_CONFIG))
        if name == "record":
            command.add_argument("--prompt", required=True)
            command.add_argument("--fact-json")
            command.add_argument("--fact-file")
        else:
            command.add_argument(
                "--expected",
                help="Comma-separated Prompt set. Defaults to job required_set.",
            )
        if name == "finalize":
            command.add_argument("--metadata-json")
            command.add_argument("--output")
    args = parser.parse_args()
    if args.command == "record":
        return command_record(args)
    if args.command == "status":
        return command_status(args)
    return command_finalize(args)


if __name__ == "__main__":
    raise SystemExit(main())
