#!/usr/bin/env python3
"""Assign, record, and collect Prompt-scoped WCB semantic QC workers."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from wcb_repair_brief import RepairBriefError, normalize_repair_row
from wcb_repair_subset import active_prompts


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/wcb_factory.json"
POOL_KEYS = {
    "language": "language_qc_pool",
    "visual": "visual_qc_pool",
}
LANGUAGE_STATUSES = {
    "LANGUAGE_PASS",
    "NO_VISIBLE_TEXT_CONFIRMED",
    "FIX_TEXT",
    "LANGUAGE_BLOCKED",
}
VISUAL_STATUSES = {
    "QC_PASS_READY_FOR_WEBP_EXPORT",
    "PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT",
    "REGENERATE",
    "STOP_BRIEF_REQUIRED",
    "QC_BLOCKED",
}
SAFE_ZONE_STATUSES = {
    "SAFE_ZONE_CLEAR",
    "SAFE_ZONE_OVERLAP",
}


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


def sha256_json(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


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


def format_path(
    template: str,
    workspace: Path,
    *,
    job_id: str,
    stage: str,
    purpose: str,
    worker: str = "",
    prompt: str = "",
) -> Path:
    return workspace_path(
        template.format(
            job_id=job_id,
            stage=stage,
            purpose=purpose,
            worker=worker,
            prompt=prompt,
        ),
        workspace,
    )


def packet_identity(packet: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in packet.items()
        if key != "packet_sha256"
    }


def validate_packet(
    packet: dict[str, Any],
    path: Path,
    card: dict[str, Any],
    prompt: str,
    workspace: Path,
    config: dict[str, Any],
) -> tuple[str, str]:
    if (
        packet.get("job_id") != card.get("job_id")
        or packet.get("workflow_version") != card.get("workflow_version")
        or packet.get("prompt") != prompt
        or packet.get("processing_set") != [prompt]
    ):
        raise ValueError(f"{prompt}: QC packet identity mismatch")
    expected_packet_sha = str(packet.get("packet_sha256") or "")
    if expected_packet_sha != sha256_json(packet_identity(packet)):
        raise ValueError(f"{prompt}: QC packet checksum mismatch")
    item = packet.get("item")
    if not isinstance(item, dict):
        raise ValueError(f"{prompt}: QC packet item is missing")
    image_path = workspace_path(str(item.get("image_path") or ""), workspace)
    image_sha = str(item.get("image_sha256") or "")
    if not image_path.is_file() or sha256_file(image_path) != image_sha:
        raise ValueError(f"{prompt}: QC image checksum mismatch")
    if path.resolve() == image_path:
        raise ValueError(f"{prompt}: packet path cannot equal image path")
    budget = config.get("packet_budget", {})
    if budget.get("enabled") is True:
        hard_max = int(budget.get("hard_max_chars", 0) or 0)
        packet_chars = len(json.dumps(packet, ensure_ascii=False))
        if hard_max and packet_chars > hard_max:
            raise ValueError(
                f"{prompt}: PACKET_BUDGET_EXCEEDED "
                f"chars={packet_chars} max={hard_max}"
            )
    return expected_packet_sha, image_sha


def pool_config(config: dict[str, Any], stage: str) -> dict[str, Any]:
    key = POOL_KEYS[stage]
    raw = config.get(key)
    if not isinstance(raw, dict) or raw.get("enabled") is not True:
        raise ValueError(f"{key} is not enabled")
    workers = raw.get("workers")
    if not isinstance(workers, list) or not workers:
        raise ValueError(f"{key}.workers must not be empty")
    if len(set(workers)) != len(workers):
        raise ValueError(f"{key}.workers contains duplicates")
    return raw


def validate_job(
    card: dict[str, Any],
    config: dict[str, Any],
    workspace: Path,
) -> tuple[str, list[str], list[str], dict[str, Any] | None]:
    job_id = str(card.get("job_id") or "")
    workflow_version = str(card.get("workflow_version") or "")
    if not job_id or workflow_version != config.get("workflow_version"):
        raise ValueError("RULE_VERSION_MISMATCH")
    if card.get("job_type") not in {"review", "article_image"}:
        raise ValueError("semantic QC worker pools are review/article-image only")
    required = card.get("required_set")
    if not isinstance(required, list) or not required:
        raise ValueError("job required_set must not be empty")
    maximum = int(config.get("review_efficiency", {}).get("max_prompts_per_job", 8))
    if len(required) > maximum:
        raise ValueError(
            f"REVIEW_PROMPT_LIMIT_BLOCKED: maximum={maximum} actual={len(required)}"
        )
    processing, subset = active_prompts(card, workspace)
    if not set(processing).issubset(set(required)):
        raise ValueError("processing set is outside required_set")
    return job_id, list(required), processing, subset


def stable_owner_map(prompts: list[str], workers: list[str]) -> dict[str, str]:
    return {
        prompt: workers[index % len(workers)]
        for index, prompt in enumerate(prompts)
    }


def selected_prompts(
    raw: str | None,
    processing: list[str],
) -> list[str]:
    if not raw:
        return list(processing)
    selected = [item.strip() for item in raw.split(",") if item.strip()]
    if len(selected) != len(set(selected)):
        raise ValueError("--prompts contains duplicates")
    unknown = sorted(set(selected) - set(processing))
    if unknown:
        raise ValueError(f"--prompts outside active processing set: {unknown}")
    return [prompt for prompt in processing if prompt in set(selected)]


def prompt_packet_path(
    config: dict[str, Any],
    workspace: Path,
    job_id: str,
    prompt: str,
) -> Path:
    template = str(
        config.get("review_pre_qc", {}).get(
            "per_prompt_packet_path",
            "jobs/Image Producer/Report/{job_id}/review-qc-packets/{prompt}.json",
        )
    )
    return format_path(
        template,
        workspace,
        job_id=job_id,
        stage="",
        purpose="",
        prompt=prompt,
    )


def manifest_path(
    pool: dict[str, Any],
    workspace: Path,
    job_id: str,
    stage: str,
    purpose: str,
) -> Path:
    return format_path(
        str(pool["manifest_path"]),
        workspace,
        job_id=job_id,
        stage=stage,
        purpose=purpose,
    )


def assignment_path(
    pool: dict[str, Any],
    workspace: Path,
    job_id: str,
    stage: str,
    purpose: str,
    worker: str,
    prompt: str,
) -> Path:
    return format_path(
        str(pool["assignment_path"]),
        workspace,
        job_id=job_id,
        stage=stage,
        purpose=purpose,
        worker=worker,
        prompt=prompt,
    )


def result_path(
    pool: dict[str, Any],
    workspace: Path,
    job_id: str,
    stage: str,
    purpose: str,
    worker: str,
    prompt: str,
) -> Path:
    return format_path(
        str(pool["worker_result_path"]),
        workspace,
        job_id=job_id,
        stage=stage,
        purpose=purpose,
        worker=worker,
        prompt=prompt,
    )


def append_worker_event(
    card_path: Path,
    *,
    event: str,
    event_id: str,
    logical_station: str,
    worker: str,
    stage: str,
    purpose: str,
    prompt: str,
    assignment_sha256: str,
    status: str,
) -> None:
    audit_path = card_path.with_name("audit-events.ndjson")
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "event": event,
        "event_id": event_id,
        "at": now_iso(),
        "station": logical_station,
        "worker": worker,
        "stage": stage,
        "purpose": purpose,
        "prompt": prompt,
        "assignment_sha256": assignment_sha256,
        "status": status,
    }
    with audit_path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        handle.seek(0)
        existing_ids = {
            str(value.get("event_id") or "")
            for line in handle
            if line.strip()
            for value in [json.loads(line)]
            if isinstance(value, dict)
        }
        if event_id not in existing_ids:
            handle.seek(0, os.SEEK_END)
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def has_worker_event(
    card_path: Path,
    event: str,
    assignment_sha256: str,
) -> bool:
    audit_path = card_path.with_name("audit-events.ndjson")
    if not audit_path.is_file():
        return False
    with audit_path.open(encoding="utf-8", errors="replace") as handle:
        return any(
            isinstance(value, dict)
            and value.get("event") == event
            and value.get("assignment_sha256") == assignment_sha256
            for line in handle
            if line.strip()
            for value in [json.loads(line)]
        )


def active_worker_assignment(
    workspace: Path,
    worker: str,
) -> dict[str, Any] | None:
    report_root = workspace / "jobs/Project Manager/Report ประจำวัน"
    if not report_root.is_dir():
        return None
    for audit_path in sorted(report_root.glob("*/audit-events.ndjson")):
        active: dict[str, dict[str, Any]] = {}
        with audit_path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if not line.strip():
                    continue
                event = json.loads(line)
                if not isinstance(event, dict) or event.get("worker") != worker:
                    continue
                assignment_sha = str(event.get("assignment_sha256") or "")
                if not assignment_sha:
                    continue
                if event.get("event") == "WORKER_STARTED":
                    active[assignment_sha] = event
                elif event.get("event") == "WORKER_RESULT":
                    active.pop(assignment_sha, None)
        if active:
            assignment_sha, event = next(iter(active.items()))
            return {
                "assignment_sha256": assignment_sha,
                "job_id": audit_path.parent.name,
                "prompt": event.get("prompt"),
                "stage": event.get("stage"),
                "purpose": event.get("purpose"),
            }
    return None


def allowed_statuses(stage: str, purpose: str) -> set[str]:
    if stage == "language":
        return LANGUAGE_STATUSES
    if purpose == "safe_zone":
        return SAFE_ZONE_STATUSES
    return VISUAL_STATUSES


def is_pass_status(stage: str, purpose: str, status: str) -> bool:
    if stage == "language":
        return status in {"LANGUAGE_PASS", "NO_VISIBLE_TEXT_CONFIRMED"}
    if purpose == "safe_zone":
        return status == "SAFE_ZONE_CLEAR"
    return status in {
        "QC_PASS_READY_FOR_WEBP_EXPORT",
        "PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT",
    }


def is_repair_status(stage: str, purpose: str, status: str) -> bool:
    if stage == "language":
        return status == "FIX_TEXT"
    if purpose == "safe_zone":
        return status == "SAFE_ZONE_OVERLAP"
    return status == "REGENERATE"


def validate_repair_fact(
    *,
    stage: str,
    purpose: str,
    status: str,
    fact: dict[str, Any],
    assignment: dict[str, Any],
    workspace: Path,
) -> None:
    if not is_repair_status(stage, purpose, status):
        return
    raw = fact.get("repair_row")
    if not isinstance(raw, dict):
        raise ValueError(
            f"{assignment['prompt']}: DEFECT_SPECIFIC_REPAIR_BRIEF_REQUIRED"
        )
    try:
        fact["repair_row"] = normalize_repair_row(
            raw,
            prompt=str(assignment["prompt"]),
            expected_image_path=str(assignment["image_path"]),
            expected_image_sha256=str(assignment["image_sha256"]),
            workspace=workspace,
        )
    except RepairBriefError as exc:
        raise ValueError(
            f"{assignment['prompt']}: "
            f"DEFECT_SPECIFIC_REPAIR_BRIEF_REQUIRED: {exc}"
        ) from exc


def load_current_result(
    path: Path,
    assignment: dict[str, Any],
) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    result = load_json(path)
    if (
        result.get("job_id") != assignment.get("job_id")
        or result.get("workflow_version") != assignment.get("workflow_version")
        or result.get("stage") != assignment.get("stage")
        or result.get("purpose") != assignment.get("purpose")
        or result.get("worker") != assignment.get("worker")
        or result.get("prompt") != assignment.get("prompt")
        or result.get("assignment_sha256")
        != assignment.get("assignment_sha256")
        or result.get("packet_sha256") != assignment.get("packet_sha256")
        or result.get("image_sha256") != assignment.get("image_sha256")
        or result.get("repair_round") != assignment.get("repair_round")
        or result.get("repair_subset_sha256")
        != assignment.get("repair_subset_sha256")
    ):
        return None
    expected_sha = result.get("result_sha256")
    identity = {
        key: value
        for key, value in result.items()
        if key not in {"result_sha256", "recorded_at"}
    }
    if expected_sha != sha256_json(identity):
        raise ValueError(f"{assignment['prompt']}: worker result checksum mismatch")
    return result


def safe_zone_clearance(
    config: dict[str, Any],
    card: dict[str, Any],
    workspace: Path,
    prompt: str,
) -> dict[str, Any] | None:
    pool = pool_config(config, "visual")
    owners = stable_owner_map(card["required_set"], pool["workers"])
    worker = owners[prompt]
    path = assignment_path(
        pool,
        workspace,
        card["job_id"],
        "visual",
        "safe_zone",
        worker,
        prompt,
    )
    if not path.is_file():
        return None
    assignment = load_json(path)
    result = load_current_result(
        result_path(
            pool,
            workspace,
            card["job_id"],
            "visual",
            "safe_zone",
            worker,
            prompt,
        ),
        assignment,
    )
    if result and result.get("status") == "SAFE_ZONE_CLEAR":
        return result
    return None


def language_pass_result(
    config: dict[str, Any],
    card: dict[str, Any],
    workspace: Path,
    prompt: str,
) -> dict[str, Any] | None:
    pool = pool_config(config, "language")
    owners = stable_owner_map(card["required_set"], pool["workers"])
    worker = owners[prompt]
    path = assignment_path(
        pool,
        workspace,
        card["job_id"],
        "language",
        "final",
        worker,
        prompt,
    )
    if not path.is_file():
        return None
    assignment = load_json(path)
    result = load_current_result(
        result_path(
            pool,
            workspace,
            card["job_id"],
            "language",
            "final",
            worker,
            prompt,
        ),
        assignment,
    )
    if result and is_pass_status("language", "final", str(result.get("status"))):
        return result
    return None


def assignment_identity(
    *,
    card: dict[str, Any],
    stage: str,
    purpose: str,
    logical_station: str,
    worker: str,
    prompt: str,
    packet_path_value: str,
    packet_sha: str,
    image_path_value: str,
    image_sha: str,
    repair_round: int,
    repair_subset_sha: str | None,
    prerequisite_result: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "job_id": card["job_id"],
        "job_type": card["job_type"],
        "workflow_version": card["workflow_version"],
        "stage": stage,
        "purpose": purpose,
        "logical_station": logical_station,
        "worker": worker,
        "prompt": prompt,
        "packet_path": packet_path_value,
        "packet_sha256": packet_sha,
        "image_path": image_path_value,
        "image_sha256": image_sha,
        "repair_round": repair_round,
        "repair_subset_sha256": repair_subset_sha,
        "prerequisite_result_sha256": (
            prerequisite_result.get("result_sha256")
            if prerequisite_result
            else None
        ),
    }


def prepare_assignments(
    *,
    card_path: Path,
    card: dict[str, Any],
    config: dict[str, Any],
    workspace: Path,
    stage: str,
    purpose: str,
    prompts: list[str],
) -> dict[str, Any]:
    pool = pool_config(config, stage)
    job_id, required, processing, subset = validate_job(card, config, workspace)
    if not set(prompts).issubset(set(processing)):
        raise ValueError("assignment prompts are outside active processing set")
    owners = stable_owner_map(required, pool["workers"])
    registry = config.get("registered_station_tasks", {})
    for worker in pool["workers"]:
        spec = registry.get(worker)
        if not isinstance(spec, dict) or not spec.get("thread_id"):
            raise ValueError(f"registered worker thread is missing: {worker}")

    path = manifest_path(pool, workspace, job_id, stage, purpose)
    existing = load_json(path) if path.is_file() else {}
    if existing and (
        existing.get("job_id") != job_id
        or existing.get("workflow_version") != card["workflow_version"]
        or existing.get("stage") != stage
        or existing.get("purpose") != purpose
    ):
        raise ValueError(f"{stage}/{purpose}: stale pool manifest")
    manifest_assignments = (
        dict(existing.get("assignments", {}))
        if isinstance(existing.get("assignments"), dict)
        else {}
    )
    dispatch_by_worker: dict[str, list[dict[str, Any]]] = {}

    for prompt in prompts:
        packet_path = prompt_packet_path(config, workspace, job_id, prompt)
        packet = load_json(packet_path)
        packet_sha, image_sha = validate_packet(
            packet,
            packet_path,
            card,
            prompt,
            workspace,
            config,
        )
        if purpose == "safe_zone":
            if (
                stage != "visual"
                or packet.get("safe_zone_triage", {}).get("status")
                != "REVIEW_REQUIRED"
            ):
                raise ValueError(
                    f"{prompt}: Safe-Zone mini-check is not required"
                )
            prerequisite = None
        elif stage == "language":
            if (
                packet.get("safe_zone_triage", {}).get("status")
                == "REVIEW_REQUIRED"
            ):
                prerequisite = safe_zone_clearance(
                    config,
                    card,
                    workspace,
                    prompt,
                )
                if prerequisite is None:
                    raise ValueError(
                        f"{prompt}: SAFE_ZONE_REVIEW_REQUIRED before Language QC"
                    )
            else:
                prerequisite = None
        else:
            prerequisite = language_pass_result(
                config,
                card,
                workspace,
                prompt,
            )
            if prerequisite is None:
                raise ValueError(
                    f"{prompt}: checksum-bound Language PASS is required"
                )

        item = packet["item"]
        worker = owners[prompt]
        identity = assignment_identity(
            card=card,
            stage=stage,
            purpose=purpose,
            logical_station=str(pool["logical_station"]),
            worker=worker,
            prompt=prompt,
            packet_path_value=relative(packet_path, workspace),
            packet_sha=packet_sha,
            image_path_value=str(item["image_path"]),
            image_sha=image_sha,
            repair_round=int(packet.get("repair_round", 0) or 0),
            repair_subset_sha=packet.get("repair_subset_sha256"),
            prerequisite_result=prerequisite,
        )
        assignment_sha = sha256_json(identity)
        assignment = {
            **identity,
            "status": "ASSIGNED",
            "assigned_at": now_iso(),
            "assignment_sha256": assignment_sha,
        }
        assignment_file = assignment_path(
            pool,
            workspace,
            job_id,
            stage,
            purpose,
            worker,
            prompt,
        )
        staged_packet = assignment_file.with_name("review-qc-packet.json")
        existing_assignment = (
            load_json(assignment_file) if assignment_file.is_file() else {}
        )
        if (
            existing_assignment.get("assignment_sha256") != assignment_sha
            or not staged_packet.is_file()
            or sha256_file(staged_packet) != sha256_file(packet_path)
        ):
            atomic_copy(packet_path, staged_packet)
            atomic_json(assignment_file, assignment)
        else:
            assignment = existing_assignment
        if prerequisite is not None:
            atomic_json(
                assignment_file.with_name("prerequisite-result.json"),
                prerequisite,
            )
        manifest_assignments[prompt] = {
            "worker": worker,
            "assignment_path": relative(assignment_file, workspace),
            "assignment_sha256": assignment_sha,
            "packet_sha256": packet_sha,
            "image_sha256": image_sha,
            "repair_round": assignment["repair_round"],
            "repair_subset_sha256": assignment["repair_subset_sha256"],
        }
        dispatch_by_worker.setdefault(worker, []).append({
            "prompt": prompt,
            "assignment_path": relative(assignment_file, workspace),
            "assignment_sha256": assignment_sha,
        })
        append_worker_event(
            card_path,
            event="WORKER_DISPATCHED",
            event_id=(
                f"WORKER_DISPATCHED:{stage}:{purpose}:{prompt}:"
                f"{assignment_sha}"
            ),
            logical_station=str(pool["logical_station"]),
            worker=worker,
            stage=stage,
            purpose=purpose,
            prompt=prompt,
            assignment_sha256=assignment_sha,
            status="ASSIGNED",
        )

    manifest_identity = {
        "schema_version": 1,
        "job_id": job_id,
        "job_type": card["job_type"],
        "workflow_version": card["workflow_version"],
        "stage": stage,
        "purpose": purpose,
        "logical_station": pool["logical_station"],
        "workers": pool["workers"],
        "owner_by_prompt": owners,
        "maximum_prompts": int(pool.get("maximum_prompts", 8)),
        "assignment_policy": pool["assignment_policy"],
        "repair_owner_policy": pool["repair_owner_policy"],
        "repair_subset_sha256": (
            subset.get("subset_sha256") if subset is not None else None
        ),
        "assignments": manifest_assignments,
    }
    manifest = {
        **manifest_identity,
        "status": "DISPATCH_READY",
        "updated_at": now_iso(),
        "manifest_sha256": sha256_json(manifest_identity),
    }
    atomic_json(path, manifest)
    dispatches = [
        {
            "mode": "REGISTERED_QC_WORKER",
            "logical_station": pool["logical_station"],
            "worker": worker,
            "thread_id": registry[worker]["thread_id"],
            "stage": stage,
            "purpose": purpose,
            "prompts": [row["prompt"] for row in rows],
            "assignments": rows,
            "message": {
                "job_id": job_id,
                "stage": stage,
                "purpose": purpose,
                "assignment_paths": [
                    str(workspace / row["assignment_path"])
                    for row in rows
                ],
            },
        }
        for worker, rows in dispatch_by_worker.items()
    ]
    return {
        "stage": stage,
        "purpose": purpose,
        "manifest": relative(path, workspace),
        "assigned_prompts": prompts,
        "dispatches": dispatches,
    }


def validate_visual_fact(
    status: str,
    purpose: str,
    fact: dict[str, Any],
    config: dict[str, Any],
) -> None:
    if purpose == "safe_zone":
        if status == "SAFE_ZONE_CLEAR":
            required = {
                "inspected_full_frame": True,
                "inspected_safe_zone_crop": True,
                "safe_zone_visual_status": (
                    "PASS_NO_VISIBLE_SAFE_ZONE_PLACEHOLDER"
                ),
            }
            for key, value in required.items():
                if fact.get(key) != value:
                    raise ValueError(
                        f"SAFE_ZONE_CLEAR requires {key}={value!r}"
                    )
        return
    if not is_pass_status("visual", purpose, status):
        return
    rubric = config.get("review_qc_rubric", {})
    required_fields = rubric.get("required_fact_fields", [])
    missing = [field for field in required_fields if field not in fact]
    if missing:
        raise ValueError(f"visual PASS missing rubric facts: {missing}")
    score = fact.get("score")
    if not isinstance(score, (int, float)) or isinstance(score, bool):
        raise ValueError("visual PASS score must be numeric")
    if float(score) < float(rubric.get("pass_score", 8.5)):
        raise ValueError("visual PASS score is below configured threshold")
    total_max = float(
        rubric.get(
            "total_max",
            sum(
                float(value["max"])
                for value in rubric.get("dimensions", {}).values()
            ),
        )
    )
    if float(score) > total_max:
        raise ValueError("visual PASS score exceeds configured total")
    breakdown = fact.get("score_breakdown")
    if not isinstance(breakdown, dict):
        raise ValueError("visual PASS score_breakdown must be an object")
    dimensions = rubric.get("dimensions", {})
    if set(breakdown) != set(dimensions):
        raise ValueError(
            "visual PASS score_breakdown keys must exactly match rubric"
        )
    for name, dimension in dimensions.items():
        value = breakdown.get(name)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ValueError(f"visual PASS missing numeric dimension: {name}")
        if not float(dimension["minimum"]) <= float(value) <= float(
            dimension["max"]
        ):
            raise ValueError(f"visual PASS dimension outside gate: {name}")
    if round(sum(float(value) for value in breakdown.values()), 6) != round(
        float(score),
        6,
    ):
        raise ValueError("visual PASS score does not equal score_breakdown sum")
    comparison = fact.get("reference_comparison")
    if not isinstance(comparison, dict) or comparison.get("matched") is not True:
        raise ValueError("visual PASS requires matched Reference comparison")
    reference_fields = rubric.get(
        "reference_comparison_fields",
        [
            "reference_sha256s",
            "reference_contract_sha256",
            "matched",
            "deviations",
        ],
    )
    missing_reference = [
        field for field in reference_fields if field not in comparison
    ]
    if missing_reference:
        raise ValueError(
            "visual PASS missing Reference comparison fields: "
            f"{missing_reference}"
        )
    if (
        not isinstance(comparison.get("reference_sha256s"), list)
        or not comparison["reference_sha256s"]
        or not str(comparison.get("reference_contract_sha256") or "")
        or not isinstance(comparison.get("deviations"), list)
    ):
        raise ValueError("visual PASS Reference comparison is incomplete")
    broker = fact.get("broker_identity_check")
    expected_broker = config.get("broker_identity_policy", {}).get(
        "required_qc_status",
        "PASS_PROMINENT_AND_ACCURATE",
    )
    if not isinstance(broker, dict) or broker.get("status") != expected_broker:
        raise ValueError("visual PASS requires prominent accurate broker identity")
    if fact.get("critical_defects") != []:
        raise ValueError("visual PASS requires critical_defects=[]")
    safe_status = config.get("logo_safe_zone_policy", {}).get(
        "required_visual_status",
        "PASS_NO_VISIBLE_SAFE_ZONE_PLACEHOLDER",
    )
    if fact.get("safe_zone_visual_status") != safe_status:
        raise ValueError("visual PASS requires configured Safe-Zone visual status")


def command_prepare(args: argparse.Namespace) -> int:
    workspace = Path(args.workspace).resolve()
    config = load_json(Path(args.config).resolve())
    card_path = Path(args.job_card).resolve()
    card = load_json(card_path)
    _, _, processing, _ = validate_job(card, config, workspace)
    selected = selected_prompts(args.prompts, processing)
    results: list[dict[str, Any]] = []
    if args.stage == "language":
        direct: list[str] = []
        safe_zone: list[str] = []
        for prompt in selected:
            packet = load_json(
                prompt_packet_path(
                    config,
                    workspace,
                    card["job_id"],
                    prompt,
                )
            )
            if (
                packet.get("safe_zone_triage", {}).get("status")
                == "REVIEW_REQUIRED"
                and safe_zone_clearance(config, card, workspace, prompt) is None
            ):
                safe_zone.append(prompt)
            else:
                direct.append(prompt)
        if direct:
            results.append(prepare_assignments(
                card_path=card_path,
                card=card,
                config=config,
                workspace=workspace,
                stage="language",
                purpose="final",
                prompts=direct,
            ))
        if safe_zone:
            results.append(prepare_assignments(
                card_path=card_path,
                card=card,
                config=config,
                workspace=workspace,
                stage="visual",
                purpose="safe_zone",
                prompts=safe_zone,
            ))
    else:
        results.append(prepare_assignments(
            card_path=card_path,
            card=card,
            config=config,
            workspace=workspace,
            stage="visual",
            purpose=args.purpose,
            prompts=selected,
        ))
    print(json.dumps({
        "status": "DISPATCH_READY",
        "job_id": card["job_id"],
        "requested_stage": args.stage,
        "requested_prompts": selected,
        "results": results,
        "dispatches": [
            dispatch
            for result in results
            for dispatch in result["dispatches"]
        ],
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


def load_assignment_for_action(
    args: argparse.Namespace,
) -> tuple[
    Path,
    Path,
    dict[str, Any],
    dict[str, Any],
    dict[str, Any],
    dict[str, Any],
]:
    workspace = Path(args.workspace).resolve()
    config_path = Path(args.config).resolve()
    config = load_json(config_path)
    card_path = Path(args.job_card).resolve()
    card = load_json(card_path)
    validate_job(card, config, workspace)
    pool = pool_config(config, args.stage)
    owners = stable_owner_map(card["required_set"], pool["workers"])
    if owners.get(args.prompt) != args.worker:
        raise ValueError(
            f"{args.prompt}: assigned worker is {owners.get(args.prompt)}, "
            f"not {args.worker}"
        )
    path = assignment_path(
        pool,
        workspace,
        card["job_id"],
        args.stage,
        args.purpose,
        args.worker,
        args.prompt,
    )
    if not path.is_file():
        raise ValueError(f"worker assignment is missing: {path}")
    assignment = load_json(path)
    if (
        assignment.get("worker") != args.worker
        or assignment.get("prompt") != args.prompt
        or assignment.get("stage") != args.stage
        or assignment.get("purpose") != args.purpose
    ):
        raise ValueError("worker assignment identity mismatch")
    identity = {
        key: value
        for key, value in assignment.items()
        if key not in {"status", "assigned_at", "assignment_sha256"}
    }
    if assignment.get("assignment_sha256") != sha256_json(identity):
        raise ValueError("worker assignment checksum mismatch")
    pool_manifest_path = manifest_path(
        pool,
        workspace,
        card["job_id"],
        args.stage,
        args.purpose,
    )
    pool_manifest = load_json(pool_manifest_path)
    manifest_identity = {
        key: value
        for key, value in pool_manifest.items()
        if key not in {"status", "updated_at", "manifest_sha256"}
    }
    if pool_manifest.get("manifest_sha256") != sha256_json(
        manifest_identity
    ):
        raise ValueError("pool manifest checksum mismatch")
    manifest_row = pool_manifest.get("assignments", {}).get(args.prompt)
    if (
        not isinstance(manifest_row, dict)
        or manifest_row.get("worker") != args.worker
        or manifest_row.get("assignment_sha256")
        != assignment.get("assignment_sha256")
        or manifest_row.get("assignment_path") != relative(path, workspace)
    ):
        raise ValueError("worker assignment is not current in pool manifest")
    packet = load_json(workspace / assignment["packet_path"])
    validate_packet(
        packet,
        workspace / assignment["packet_path"],
        card,
        args.prompt,
        workspace,
        config,
    )
    return workspace, card_path, card, config, pool, assignment


def command_start(args: argparse.Namespace) -> int:
    workspace, card_path, card, _, pool, assignment = load_assignment_for_action(args)
    assignment_sha = str(assignment["assignment_sha256"])
    lock_path = (
        workspace
        / "jobs/Project Manager/Worker Leases"
        / f"{args.worker}.lock"
    )
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        active = active_worker_assignment(workspace, args.worker)
        if (
            active is not None
            and active.get("assignment_sha256") != assignment_sha
        ):
            raise ValueError(
                f"{args.worker}: WORKER_ACTIVE_ASSIGNMENT_BLOCKED "
                f"job={active['job_id']} prompt={active['prompt']}"
            )
        append_worker_event(
            card_path,
            event="WORKER_STARTED",
            event_id=(
                f"WORKER_STARTED:{args.stage}:{args.purpose}:{args.prompt}:"
                f"{assignment_sha}"
            ),
            logical_station=str(pool["logical_station"]),
            worker=args.worker,
            stage=args.stage,
            purpose=args.purpose,
            prompt=args.prompt,
            assignment_sha256=assignment_sha,
            status="EXECUTING",
        )
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    print(json.dumps({
        "status": "STARTED",
        "job_id": card["job_id"],
        "stage": args.stage,
        "purpose": args.purpose,
        "worker": args.worker,
        "prompt": args.prompt,
        "assignment_sha256": assignment_sha,
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


def fact_value(args: argparse.Namespace) -> dict[str, Any]:
    if bool(args.fact_json) == bool(args.fact_file):
        raise ValueError("provide exactly one of --fact-json or --fact-file")
    value = (
        json.loads(args.fact_json)
        if args.fact_json
        else load_json(Path(args.fact_file).resolve())
    )
    if not isinstance(value, dict):
        raise ValueError("worker fact must be a JSON object")
    return value


def command_record(args: argparse.Namespace) -> int:
    workspace, card_path, card, config, pool, assignment = (
        load_assignment_for_action(args)
    )
    if args.status not in allowed_statuses(args.stage, args.purpose):
        raise ValueError(
            f"unsupported {args.stage}/{args.purpose} status: {args.status}"
        )
    if not has_worker_event(
        card_path,
        "WORKER_STARTED",
        str(assignment["assignment_sha256"]),
    ):
        raise ValueError(
            f"{args.prompt}: WORKER_STARTED is required before worker result"
        )
    fact = fact_value(args)
    for key, expected in (
        ("prompt", args.prompt),
        ("image_sha256", assignment["image_sha256"]),
        ("repair_round", assignment["repair_round"]),
        ("repair_subset_sha256", assignment["repair_subset_sha256"]),
    ):
        if key in fact and fact.get(key) != expected:
            raise ValueError(f"worker fact {key} mismatch")
    if args.stage == "visual":
        validate_visual_fact(
            args.status,
            args.purpose,
            fact,
            config,
        )
    validate_repair_fact(
        stage=args.stage,
        purpose=args.purpose,
        status=args.status,
        fact=fact,
        assignment=assignment,
        workspace=workspace,
    )
    identity = {
        "schema_version": 1,
        "job_id": card["job_id"],
        "job_type": card["job_type"],
        "workflow_version": card["workflow_version"],
        "stage": args.stage,
        "purpose": args.purpose,
        "logical_station": pool["logical_station"],
        "worker": args.worker,
        "prompt": args.prompt,
        "status": args.status,
        "assignment_sha256": assignment["assignment_sha256"],
        "packet_sha256": assignment["packet_sha256"],
        "image_sha256": assignment["image_sha256"],
        "repair_round": assignment["repair_round"],
        "repair_subset_sha256": assignment["repair_subset_sha256"],
        "fact": fact,
    }
    result = {
        **identity,
        "recorded_at": now_iso(),
        "result_sha256": sha256_json(identity),
    }
    path = result_path(
        pool,
        workspace,
        card["job_id"],
        args.stage,
        args.purpose,
        args.worker,
        args.prompt,
    )
    if path.is_file():
        existing = load_json(path)
        if (
            existing.get("assignment_sha256")
            == assignment["assignment_sha256"]
        ):
            if existing.get("result_sha256") != result["result_sha256"]:
                raise ValueError(
                    f"{args.prompt}: assignment already has a different result"
                )
            result = existing
        else:
            history = (
                path.parent
                / "history"
                / f"{existing.get('assignment_sha256', 'unknown')}.json"
            )
            if not history.exists():
                atomic_json(history, existing)
            atomic_json(path, result)
    else:
        atomic_json(path, result)
    append_worker_event(
        card_path,
        event="WORKER_RESULT",
        event_id=(
            f"WORKER_RESULT:{args.stage}:{args.purpose}:{args.prompt}:"
            f"{assignment['assignment_sha256']}:{result['result_sha256']}"
        ),
        logical_station=str(pool["logical_station"]),
        worker=args.worker,
        stage=args.stage,
        purpose=args.purpose,
        prompt=args.prompt,
        assignment_sha256=str(assignment["assignment_sha256"]),
        status=args.status,
    )
    downstream: list[dict[str, Any]] = []
    if args.stream_next and is_pass_status(
        args.stage,
        args.purpose,
        args.status,
    ):
        if args.stage == "language":
            downstream.append(prepare_assignments(
                card_path=card_path,
                card=card,
                config=config,
                workspace=workspace,
                stage="visual",
                purpose="final",
                prompts=[args.prompt],
            ))
        elif args.purpose == "safe_zone":
            downstream.append(prepare_assignments(
                card_path=card_path,
                card=card,
                config=config,
                workspace=workspace,
                stage="language",
                purpose="final",
                prompts=[args.prompt],
            ))
    print(json.dumps({
        "status": "RECORDED",
        "job_id": card["job_id"],
        "stage": args.stage,
        "purpose": args.purpose,
        "worker": args.worker,
        "prompt": args.prompt,
        "worker_status": args.status,
        "result": relative(path, workspace),
        "result_sha256": result["result_sha256"],
        "downstream_dispatches": [
            dispatch
            for item in downstream
            for dispatch in item["dispatches"]
        ],
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


def command_collect(args: argparse.Namespace) -> int:
    workspace = Path(args.workspace).resolve()
    config = load_json(Path(args.config).resolve())
    card_path = Path(args.job_card).resolve()
    card = load_json(card_path)
    _, _, processing, _ = validate_job(card, config, workspace)
    selected = selected_prompts(args.prompts, processing)
    pool = pool_config(config, args.stage)
    path = manifest_path(
        pool,
        workspace,
        card["job_id"],
        args.stage,
        args.purpose,
    )
    if not path.is_file():
        raise ValueError(f"pool manifest is missing: {path}")
    manifest = load_json(path)
    manifest_identity = {
        key: value
        for key, value in manifest.items()
        if key not in {"status", "updated_at", "manifest_sha256"}
    }
    if manifest.get("manifest_sha256") != sha256_json(manifest_identity):
        raise ValueError("pool manifest checksum mismatch")
    assignments = manifest.get("assignments")
    if not isinstance(assignments, dict):
        raise ValueError("pool manifest assignments are missing")

    completed: dict[str, dict[str, Any]] = {}
    pending: list[str] = []
    pass_prompts: list[str] = []
    repair_prompts: list[str] = []
    blocked_prompts: list[str] = []
    for prompt in selected:
        row = assignments.get(prompt)
        if not isinstance(row, dict):
            pending.append(prompt)
            continue
        assignment_file = workspace / row["assignment_path"]
        assignment = load_json(assignment_file)
        result = load_current_result(
            result_path(
                pool,
                workspace,
                card["job_id"],
                args.stage,
                args.purpose,
                row["worker"],
                prompt,
            ),
            assignment,
        )
        if result is None:
            pending.append(prompt)
            continue
        completed[prompt] = result
        status = str(result["status"])
        if is_pass_status(args.stage, args.purpose, status):
            pass_prompts.append(prompt)
        elif "BLOCKED" in status or status == "STOP_BRIEF_REQUIRED":
            blocked_prompts.append(prompt)
        else:
            repair_prompts.append(prompt)

    downstream: list[dict[str, Any]] = []
    if pass_prompts:
        if args.stage == "language":
            downstream.append(prepare_assignments(
                card_path=card_path,
                card=card,
                config=config,
                workspace=workspace,
                stage="visual",
                purpose="final",
                prompts=pass_prompts,
            ))
        elif args.purpose == "safe_zone":
            downstream.append(prepare_assignments(
                card_path=card_path,
                card=card,
                config=config,
                workspace=workspace,
                stage="language",
                purpose="final",
                prompts=pass_prompts,
            ))

    repair_rows = [
        result["fact"]["repair_row"]
        for result in completed.values()
        if is_repair_status(
            str(result["stage"]),
            str(result["purpose"]),
            str(result["status"]),
        )
    ]
    result_identity = {
        "schema_version": 1,
        "job_id": card["job_id"],
        "job_type": card["job_type"],
        "workflow_version": card["workflow_version"],
        "stage": args.stage,
        "purpose": args.purpose,
        "selected_prompts": selected,
        "completed": {
            prompt: {
                "worker": result["worker"],
                "status": result["status"],
                "result_sha256": result["result_sha256"],
                "image_sha256": result["image_sha256"],
            }
            for prompt, result in completed.items()
        },
        "pending_prompts": pending,
        "pass_prompts": pass_prompts,
        "repair_prompts": repair_prompts,
        "blocked_prompts": blocked_prompts,
        "repair_rows": repair_rows,
    }
    result_payload = {
        **result_identity,
        "status": "COMPLETE" if not pending else "IN_PROGRESS",
        "collected_at": now_iso(),
        "result_sha256": sha256_json(result_identity),
        "downstream": downstream,
        "actions": {
            "ready_for_export": (
                pass_prompts
                if args.stage == "visual" and args.purpose == "final"
                else []
            ),
            "repair_required": repair_prompts,
            "blocked": blocked_prompts,
        },
    }
    result_template = str(pool["collector_result_path"])
    result_file = format_path(
        result_template,
        workspace,
        job_id=card["job_id"],
        stage=args.stage,
        purpose=args.purpose,
    )
    atomic_json(result_file, result_payload)
    print(json.dumps({
        "status": result_payload["status"],
        "job_id": card["job_id"],
        "stage": args.stage,
        "purpose": args.purpose,
        "completed_prompts": list(completed),
        "pending_prompts": pending,
        "pass_prompts": pass_prompts,
        "repair_prompts": repair_prompts,
        "blocked_prompts": blocked_prompts,
        "ready_for_export": result_payload["actions"]["ready_for_export"],
        "downstream_dispatches": [
            dispatch
            for item in downstream
            for dispatch in item["dispatches"]
        ],
        "result": relative(result_file, workspace),
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


def add_common(
    parser: argparse.ArgumentParser,
    *,
    require_worker: bool = False,
) -> None:
    parser.add_argument("--job-card", required=True)
    parser.add_argument("--stage", choices=("language", "visual"), required=True)
    parser.add_argument(
        "--purpose",
        choices=("final", "safe_zone"),
        default="final",
    )
    if require_worker:
        parser.add_argument("--worker", required=True)
        parser.add_argument("--prompt", required=True)
    parser.add_argument("--workspace", default=str(ROOT))
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    prepare_parser = subparsers.add_parser("prepare")
    add_common(prepare_parser)
    prepare_parser.add_argument("--prompts")

    start_parser = subparsers.add_parser("start")
    add_common(start_parser, require_worker=True)

    record_parser = subparsers.add_parser("record")
    add_common(record_parser, require_worker=True)
    record_parser.add_argument("--status", required=True)
    record_parser.add_argument("--fact-json")
    record_parser.add_argument("--fact-file")
    record_parser.add_argument(
        "--stream-next",
        action="store_true",
        help="Prepare the passed Prompt for its next semantic QC stage.",
    )

    collect_parser = subparsers.add_parser("collect")
    add_common(collect_parser)
    collect_parser.add_argument("--prompts")

    args = parser.parse_args()
    if args.stage == "language" and args.purpose != "final":
        raise ValueError("Language QC supports purpose=final only")
    if args.command == "prepare":
        return command_prepare(args)
    if args.command == "start":
        return command_start(args)
    if args.command == "record":
        return command_record(args)
    return command_collect(args)


if __name__ == "__main__":
    raise SystemExit(main())
