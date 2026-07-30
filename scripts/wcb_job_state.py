#!/usr/bin/env python3
"""Create and advance compact WCB job state without an LLM polling loop."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from wcb_station_queue import station_occupancy


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/wcb_factory.json"
JOB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
PROMPT_RE = re.compile(r"^Prompt([0-9]+)(?:\.png)?$")
VALID_FAMILIES = {"Family A", "Family B"}
NEWS_FAMILY_JOB_TYPES = {"news", "cover", "news_resize"}
REVIEW_FAMILY_JOB_TYPES = {"review", "article_image"}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def load_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"JSON object required: {path}")
    return value


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def atomic_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(value)
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def atomic_bytes(path: Path, value: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(value)
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def normalize_required(raw: str | list[str]) -> list[str]:
    chunks = raw if isinstance(raw, list) else [part.strip() for part in raw.split(",")]
    result: list[str] = []
    for chunk in chunks:
        if not chunk:
            continue
        match = PROMPT_RE.fullmatch(chunk)
        if not match:
            raise ValueError(f"invalid required item: {chunk}")
        item = f"Prompt{int(match.group(1))}"
        if item not in result:
            result.append(item)
    if not result:
        raise ValueError("required_set must not be empty")
    return result


def validate_family_for_job_type(job_type: str, prompt: str, family: str) -> None:
    if family not in VALID_FAMILIES:
        raise ValueError(f"invalid Family for {prompt}: {family}")
    if job_type in NEWS_FAMILY_JOB_TYPES and family != "Family A":
        raise ValueError(f"invalid Family for {prompt}: {family}; {job_type} requires Family A")
    if job_type in REVIEW_FAMILY_JOB_TYPES and family != "Family B":
        raise ValueError(f"invalid Family for {prompt}: {family}; {job_type} requires Family B")


def default_card_path(job_id: str) -> Path:
    return ROOT / "jobs/Project Manager/Report ประจำวัน" / job_id / "job-card.json"


def audit_path_for(card_path: Path) -> Path:
    return card_path.with_name("audit-events.ndjson")


def snapshot_station_result(
    card_path: Path,
    result_path: Path,
    result: dict[str, Any],
) -> tuple[Path, str]:
    digest = sha256_file(result_path)
    snapshot = (
        card_path.parent
        / "station-results"
        / str(result["station"])
        / f"{digest}.json"
    )
    if snapshot.is_file():
        if sha256_file(snapshot) != digest:
            raise ValueError("immutable station-result snapshot checksum mismatch")
    else:
        atomic_bytes(snapshot, result_path.read_bytes())
        if sha256_file(snapshot) != digest:
            raise ValueError("station-result snapshot checksum mismatch")
    return snapshot, digest


def snapshot_result_artifacts(
    card_path: Path,
    result: dict[str, Any],
    result_snapshot: Path,
) -> dict[str, str]:
    workspace = workspace_for_card(card_path)
    snapshots: dict[str, str] = {}
    for field, label in (
        ("manifest_path", "manifest"),
        ("facts_path", "facts"),
    ):
        raw = result.get(field)
        if not isinstance(raw, str) or not raw.strip():
            continue
        source = Path(raw)
        source = (
            source.resolve()
            if source.is_absolute()
            else (workspace / source).resolve()
        )
        try:
            source.relative_to(workspace)
        except ValueError as exc:
            raise ValueError(
                f"{field} is outside workspace: {source}"
            ) from exc
        if not source.is_file():
            continue
        target = result_snapshot.with_suffix(f".{label}.json")
        digest = sha256_file(source)
        if target.is_file():
            if sha256_file(target) != digest:
                raise ValueError(
                    f"immutable {label} snapshot checksum mismatch"
                )
        else:
            atomic_bytes(target, source.read_bytes())
            if sha256_file(target) != digest:
                raise ValueError(f"{label} snapshot checksum mismatch")
        snapshots[f"{label}_snapshot"] = str(target)
        snapshots[f"{label}_sha256"] = digest
    return snapshots


def update_prompt_delivery(
    card: dict[str, Any],
    state: dict[str, Any],
    result: dict[str, Any],
    snapshot_path: Path,
    artifact_snapshots: dict[str, str],
) -> None:
    if (
        card.get("job_type") not in REVIEW_FAMILY_JOB_TYPES
        or result.get("station") != "Agent04"
    ):
        return
    facts = state.setdefault("facts", {})
    delivery = facts.get("prompt_delivery")
    if not isinstance(delivery, dict):
        delivery = {}
    items = delivery.get("items")
    if not isinstance(items, dict):
        items = {}
    status = str(result.get("status") or "")
    stopped = "STOP" in status.upper()
    repair_quota = facts.get("repair_quota_by_prompt", {})
    if not isinstance(repair_quota, dict):
        repair_quota = {}

    def prompt_is_stopped(prompt: str) -> bool:
        entry = repair_quota.get(prompt)
        latest = entry.get("latest_decision") if isinstance(entry, dict) else None
        return bool(
            stopped
            or (
                isinstance(latest, dict)
                and latest.get("status") == "STOP_BRIEF_REQUIRED"
            )
        )

    for prompt in result.get("done", []):
        previous = items.get(prompt, {})
        prompt_status = (
            "EXPORTED"
            if isinstance(previous, dict)
            and previous.get("status") == "EXPORTED"
            else "QC_PASS_READY_FOR_WEBP_EXPORT"
        )
        items[prompt] = {
            **(previous if isinstance(previous, dict) else {}),
            "status": prompt_status,
            "qc_result_snapshot": str(snapshot_path),
            **artifact_snapshots,
        }
    for prompt in result.get("missing", []):
        items[prompt] = {
            **(items.get(prompt, {}) if isinstance(items.get(prompt), dict) else {}),
            "status": (
                "STOP_BRIEF_REQUIRED"
                if prompt_is_stopped(prompt)
                else "REPAIR_REQUIRED"
            ),
            "qc_result_snapshot": str(snapshot_path),
            **artifact_snapshots,
        }
    for prompt in result.get("blocked", []):
        items[prompt] = {
            **(items.get(prompt, {}) if isinstance(items.get(prompt), dict) else {}),
            "status": (
                "STOP_BRIEF_REQUIRED"
                if prompt_is_stopped(prompt)
                else "REPAIR_REQUIRED"
            ),
            "qc_result_snapshot": str(snapshot_path),
            **artifact_snapshots,
        }

    export_ready = sorted(
        prompt
        for prompt, row in items.items()
        if isinstance(row, dict)
        and row.get("status") == "QC_PASS_READY_FOR_WEBP_EXPORT"
    )
    exported = sorted(
        prompt
        for prompt, row in items.items()
        if isinstance(row, dict) and row.get("status") == "EXPORTED"
    )
    repair_pending = sorted(
        prompt
        for prompt, row in items.items()
        if isinstance(row, dict) and row.get("status") == "REPAIR_REQUIRED"
    )
    stopped_prompts = sorted(
        prompt
        for prompt, row in items.items()
        if isinstance(row, dict)
        and row.get("status") == "STOP_BRIEF_REQUIRED"
    )
    delivery.update({
        "status": "ACTIVE" if repair_pending else "QC_TERMINAL",
        "items": items,
        "export_ready_prompts": export_ready,
        "exported_prompts": exported,
        "repair_pending_prompts": repair_pending,
        "stopped_prompts": stopped_prompts,
        "updated_at": now_iso(),
    })
    if result.get("done") and "QC_PASS_READY_FOR_WEBP_EXPORT" in status:
        delivery["latest_export_result_snapshot"] = str(snapshot_path)
        delivery.update({
            key: value
            for key, value in artifact_snapshots.items()
            if key in {
                "manifest_snapshot",
                "manifest_sha256",
                "facts_snapshot",
                "facts_sha256",
            }
        })
    facts["prompt_delivery"] = delivery


def append_event(
    card_path: Path,
    event: str,
    *,
    at: str | None = None,
    **facts: Any,
) -> dict[str, Any]:
    payload = {"at": at or now_iso(), "event": event, **facts}
    audit_path = audit_path_for(card_path)
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    with audit_path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        handle.seek(0, os.SEEK_END)
        handle.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    return payload


def load_audit_events(card_path: Path) -> list[dict[str, Any]]:
    path = audit_path_for(card_path)
    if not path.is_file():
        return []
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
            if isinstance(value, dict):
                events.append(value)
    return events


def validate_job_id(job_id: str) -> None:
    if not JOB_ID_RE.fullmatch(job_id):
        raise ValueError("job_id may contain only letters, numbers, dot, underscore, and hyphen")


def logo_next_station(job_type: str) -> str:
    if job_type in {"review", "article_image"}:
        return "Agent06"
    if job_type == "logo_only":
        return "Agent04"
    return "NONE"


def validate_result(result: dict[str, Any], job_id: str | None = None) -> None:
    # One migration bridge is intentional: station contexts that were already
    # active when Factory v2 was installed may emit the new field set without
    # schema_version. Treat that shape as v1 so an in-flight job is not stranded.
    if result.get("schema_version") is None:
        result["schema_version"] = 1
    required = {
        "schema_version",
        "status",
        "job_id",
        "station",
        "required_set",
        "done",
        "missing",
        "blocked",
        "manifest_path",
        "next_station",
        "next_action",
        "created_at",
    }
    missing = sorted(required - result.keys())
    if missing:
        raise ValueError(f"station result missing fields: {', '.join(missing)}")
    if result["schema_version"] != 1:
        raise ValueError("unsupported station-result schema_version")
    if job_id is not None and result["job_id"] != job_id:
        raise ValueError(f"job_id mismatch: card={job_id} result={result['job_id']}")
    normalize_required(result["required_set"])
    for key in ("done", "missing", "blocked"):
        if not isinstance(result[key], list):
            raise ValueError(f"station result {key} must be an array")


def canonical_result_path(
    config: dict[str, Any],
    workspace: Path,
    station: str,
    job_id: str,
) -> Path:
    template = config.get("station_result_paths", {}).get(station)
    if not template:
        raise ValueError(f"station has no canonical result path: {station}")
    return (workspace / template.format(job_id=job_id)).resolve()


def is_blocking_status(status: str) -> bool:
    upper = status.upper()
    return upper == "STOP" or "BLOCKED" in upper


def validate_token_ledger_for_final_done(card: dict[str, Any], card_path: Path | None = None) -> None:
    config = load_json(DEFAULT_CONFIG)
    policy = config.get("token_ledger", {})
    if not policy.get("required_for_final_done", False):
        return
    facts = card.get("state", {}).get("facts", {})
    status = facts.get("token_ledger_status")
    if status not in {"RECORDED", "LOG_UNAVAILABLE_WITH_REASON"}:
        raise ValueError(
            "FINAL_DONE requires token Markdown report after job pass: "
            "token_ledger_status must be RECORDED or LOG_UNAVAILABLE_WITH_REASON"
        )
    workspace = ROOT.resolve()
    if card_path is not None:
        resolved_card = card_path.resolve()
        try:
            resolved_card.relative_to(workspace)
        except ValueError:
            workspace = resolved_card.parent
    for key in ("token_summary_md_path", "token_report_archive_path"):
        raw = facts.get(key)
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError(f"FINAL_DONE requires {key}")
        path = Path(raw)
        resolved = path.resolve() if path.is_absolute() else (workspace / path).resolve()
        try:
            resolved.relative_to(workspace)
        except ValueError as exc:
            raise ValueError(f"{key} is outside workspace: {resolved}") from exc
        if resolved.suffix.lower() != ".md":
            raise ValueError(f"{key} must point to a Markdown file: {resolved}")
        if not resolved.is_file():
            raise ValueError(f"{key} is missing: {resolved}")
    if policy.get("timing_report_required", False):
        if facts.get("timing_report_status") != "RECORDED":
            raise ValueError(
                "FINAL_DONE requires timing_report_status=RECORDED"
            )
        raw = facts.get("timing_report_json_path")
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError(
                "FINAL_DONE requires timing_report_json_path"
            )
        timing_path = Path(raw)
        resolved = (
            timing_path.resolve()
            if timing_path.is_absolute()
            else (workspace / timing_path).resolve()
        )
        try:
            resolved.relative_to(workspace)
        except ValueError as exc:
            raise ValueError(
                f"timing_report_json_path is outside workspace: {resolved}"
            ) from exc
        if resolved.suffix.lower() != ".json" or not resolved.is_file():
            raise ValueError(
                f"timing_report_json_path is missing or not JSON: {resolved}"
            )
        timing = load_json(resolved)
        if (
            timing.get("status") != "RECORDED"
            or timing.get("job_id") != card.get("job_id")
        ):
            raise ValueError(
                "timing_report_json_path does not contain the canonical "
                "recorded timing report for this job"
            )
        for key in (
            "job_elapsed_seconds",
            "repair_cycle_count",
            "system_error_event_count",
            "timing_bottleneck_seconds",
        ):
            if not isinstance(facts.get(key), (int, float)):
                raise ValueError(f"FINAL_DONE requires timing fact {key}")
    if config.get("run_group_accounting", {}).get("required", False):
        if facts.get("run_group_token_rollup_status") != "PASS":
            raise ValueError("FINAL_DONE requires run_group_token_rollup_status=PASS")
        if not isinstance(facts.get("run_group_known_total_cost_thb"), (int, float)):
            raise ValueError("FINAL_DONE requires run_group_known_total_cost_thb")
        for key, suffix in (
            ("run_group_token_rollup_md_path", ".md"),
            ("run_group_token_rollup_json_path", ".json"),
        ):
            raw = facts.get(key)
            if not isinstance(raw, str) or not raw.strip():
                raise ValueError(f"FINAL_DONE requires {key}")
            path = Path(raw)
            resolved = path.resolve() if path.is_absolute() else (workspace / path).resolve()
            try:
                resolved.relative_to(workspace)
            except ValueError as exc:
                raise ValueError(f"{key} is outside workspace: {resolved}") from exc
            if resolved.suffix.lower() != suffix:
                raise ValueError(f"{key} must point to a {suffix} file: {resolved}")
            if not resolved.is_file():
                raise ValueError(f"{key} is missing: {resolved}")


def workspace_for_card(card_path: Path) -> Path:
    resolved = card_path.resolve()
    for parent in resolved.parents:
        if parent.name == "jobs":
            return parent.parent
    return resolved.parent


def human_final_report_path(
    card: dict[str, Any],
    card_path: Path,
    config: dict[str, Any],
) -> Path:
    policy = config.get("human_final_report", {})
    template = policy.get("path_template")
    if not isinstance(template, str) or not template.strip():
        raise ValueError("config missing human_final_report.path_template")
    date_fact = str(policy.get("date_fact") or "finalization_date_bangkok")
    facts = card.get("state", {}).get("facts", {})
    yyyymmdd = facts.get(date_fact)
    if not isinstance(yyyymmdd, str) or not re.fullmatch(r"[0-9]{8}", yyyymmdd):
        raise ValueError(
            f"FINAL_DONE requires job-card fact {date_fact} in YYYYMMDD format"
        )
    workspace = workspace_for_card(card_path)
    output = (workspace / template.format(
        yyyymmdd=yyyymmdd,
        job_id=card["job_id"],
    )).resolve()
    try:
        output.relative_to(workspace.resolve())
    except ValueError as exc:
        raise ValueError(f"human final report is outside workspace: {output}") from exc
    if output.suffix.lower() != ".md":
        raise ValueError(f"human final report must be Markdown: {output}")
    return output


def render_human_final_report(card: dict[str, Any]) -> str:
    state = card.get("state", {})
    facts = state.get("facts", {})

    def join(values: list[str]) -> str:
        return ", ".join(values) if values else "ไม่มี"

    raw_webps = facts.get("final_webps")
    if isinstance(raw_webps, list):
        final_webps = [str(value) for value in raw_webps if value]
    else:
        final_webps = []
    if not final_webps and facts.get("final_webp"):
        final_webps = [str(facts["final_webp"])]
    final_brief = facts.get("final_brief") or "ไม่ระบุ"
    route = " -> ".join(card.get("route_plan", [])) or "ไม่ระบุ"
    cleanup_status = (
        facts.get("safe_cleanup_status")
        or facts.get("cleanup_status")
        or "ไม่ระบุ"
    )
    token_total = facts.get("token_total_tokens", facts.get("total_tokens"))
    token_calls = facts.get("token_model_calls")
    token_cost = facts.get("token_cost_thb")
    run_group_cost = facts.get("run_group_known_total_cost_thb")
    imagegen_calls = facts.get("imagegen_calls")
    imagegen_cost = facts.get("image_generation_cost_thb")
    requested_prompts = facts.get(
        "requested_prompts",
        len(card.get("required_set", [])),
    )
    exported_images = facts.get("final_images", len(final_webps))

    def per_unit(cost: Any, count: Any) -> str:
        if (
            not isinstance(cost, (int, float))
            or not isinstance(count, int)
            or count <= 0
        ):
            return "คำนวณไม่ได้"
        return f"{float(cost) / count:.2f}"

    full_cost = (
        float(token_cost) + float(imagegen_cost)
        if isinstance(token_cost, (int, float))
        and isinstance(imagegen_cost, (int, float))
        else None
    )
    elapsed_seconds = facts.get("job_elapsed_seconds")
    queue_wait_seconds = facts.get("queue_wait_seconds")
    execution_time_seconds = facts.get("execution_time_seconds")
    production_elapsed_seconds = facts.get("production_elapsed_seconds")
    station_active_seconds = facts.get(
        "station_active_time_seconds_summed"
    )
    repair_cycles = facts.get("repair_cycle_count")
    repair_seconds = facts.get("repair_elapsed_seconds")
    system_errors = facts.get("system_error_event_count")
    system_error_seconds = facts.get(
        "system_error_elapsed_seconds_known"
    )
    bottleneck_station = facts.get("timing_bottleneck_station")
    bottleneck_seconds = facts.get("timing_bottleneck_seconds")
    override = facts.get("user_override") or facts.get("job_override")
    repair = facts.get("route_repair_status") or facts.get("repair_action")

    lines = [
        "# รายงานปิดงาน WCB",
        "",
        f"job_id: `{card['job_id']}`",
        "สถานะ: `FINAL_DONE`",
        f"Workflow version: `{card.get('workflow_version', 'legacy')}`",
        f"วันที่ปิดงาน (กรุงเทพ): `{facts.get('finalization_date_bangkok', 'ไม่ระบุ')}`",
        "",
        "## สรุปงาน",
        "",
        f"- ประเภทงาน: `{card.get('job_type', 'ไม่ระบุ')}`",
        f"- Run mode: `{card.get('run_mode', 'ไม่ระบุ')}`",
        f"- เส้นทาง: {route}",
        f"- งานที่ต้องส่ง: {join(card.get('required_set', []))}",
        f"- เสร็จ: {join(state.get('done', []))}",
        f"- ขาด: {join(state.get('missing', []))}",
        f"- ติดขัด: {join(state.get('blocked', []))}",
        f"- WebP export: `{facts.get('webp_export_status', 'ไม่ระบุ')}`",
        "",
        "## ไฟล์สุดท้าย",
        "",
    ]
    if final_webps:
        lines.extend(f"- `{path}`" for path in final_webps)
    else:
        lines.append("- ไม่พบ path ของ Final WebP ใน Job Card")
    lines.append(f"- Brief: `{final_brief}`")
    lines.extend([
        "",
        "## การย้ายต้นฉบับและ Cleanup",
        "",
        f"- Prompt move: `{facts.get('prompt_move_status', 'ไม่ระบุ')}`",
        f"- ปลายทาง: `{facts.get('prompt_move_destination', 'ไม่ระบุ')}`",
        f"- Cleanup: `{cleanup_status}`",
        "",
        "## Token",
        "",
        f"- สถานะ: `{facts.get('token_ledger_status', 'ไม่ระบุ')}`",
        f"- Model calls: {token_calls if token_calls is not None else 'ไม่ระบุ'}",
        f"- Total tokens: {token_total if token_total is not None else 'ไม่ระบุ'}",
        f"- Prompt ที่สั่ง: {requested_prompts if requested_prompts is not None else 'ไม่ระบุ'}",
        f"- ครั้งที่สร้างภาพจริง: {imagegen_calls if imagegen_calls is not None else 'ไม่ระบุ'}",
        f"- ภาพที่ผ่านและส่งออก: {exported_images if exported_images is not None else 'ไม่ระบุ'}",
        f"- ต้นทุน Token: {token_cost if token_cost is not None else 'ไม่ระบุ'} บาท",
        f"- ต้นทุน ImageGen: {imagegen_cost if imagegen_cost is not None else 'ไม่ทราบ (ไม่เดา)'} บาท",
        f"- ต้นทุนเต็ม: {f'{full_cost:.2f} บาท' if full_cost is not None else 'คำนวณไม่ได้ เพราะไม่มีหลักฐานค่า ImageGen'}",
        f"- Token ต่อ Prompt ที่สั่ง: {per_unit(token_cost, requested_prompts)} บาท",
        f"- ImageGen ต่อ Prompt ที่สั่ง: {per_unit(imagegen_cost, requested_prompts)} บาท",
        f"- ต้นทุนเต็มต่อ Prompt ที่สั่ง: {per_unit(full_cost, requested_prompts)} บาท",
        f"- Token ต่อภาพที่ส่งออก: {per_unit(token_cost, exported_images)} บาท",
        f"- ImageGen ต่อภาพที่ส่งออก: {per_unit(imagegen_cost, exported_images)} บาท",
        f"- ต้นทุนเต็มต่อภาพที่ส่งออก: {per_unit(full_cost, exported_images)} บาท",
        f"- Run group: `{card.get('run_group_id', card['job_id'])}`",
        f"- ยอดต้นทุน Run group ที่ทราบ: {run_group_cost if run_group_cost is not None else 'ไม่ระบุ'} บาท (เป็นขั้นต่ำถ้ามีงานที่ไม่มีค่า ImageGen)",
        "",
        "## เวลาและคอขวด",
        "",
        (
            "- เวลารวมตั้งแต่เข้าคิว: "
            + (
                f"{float(elapsed_seconds) / 60:.1f} นาที"
                if isinstance(elapsed_seconds, (int, float))
                else "ไม่ระบุ"
            )
        ),
        (
            "- เวลารอคิว: "
            + (
                f"{float(queue_wait_seconds) / 60:.1f} นาที"
                if isinstance(queue_wait_seconds, (int, float))
                else "ไม่ระบุสำหรับงานเก่าที่ไม่มี lifecycle events"
            )
        ),
        (
            "- เวลาผลิตจริง: "
            + (
                f"{float(execution_time_seconds) / 60:.1f} นาที"
                if isinstance(execution_time_seconds, (int, float))
                else "ไม่ระบุสำหรับงานเก่าที่ไม่มี lifecycle events"
            )
        ),
        (
            "- เวลาตั้งแต่เริ่มผลิตถึงผลสุดท้าย: "
            + (
                f"{float(production_elapsed_seconds) / 60:.1f} นาที"
                if isinstance(production_elapsed_seconds, (int, float))
                else "ไม่ระบุ"
            )
        ),
        (
            "- เวลาทำงานรวมของสถานี: "
            + (
                f"{float(station_active_seconds) / 60:.1f} นาที "
                "(อาจซ้อนกัน จึงไม่ใช่เวลารอจริง)"
                if isinstance(station_active_seconds, (int, float))
                else "ไม่ระบุ"
            )
        ),
        (
            "- คอขวด critical path: "
            + (
                f"{bottleneck_station} "
                f"{float(bottleneck_seconds) / 60:.1f} นาที"
                if bottleneck_station
                and isinstance(bottleneck_seconds, (int, float))
                else "ไม่ระบุ"
            )
        ),
        (
            f"- วงจรซ่อม: {repair_cycles if repair_cycles is not None else 'ไม่ระบุ'} รอบ"
        ),
        (
            "- เวลาวงจรซ่อม: "
            + (
                f"{float(repair_seconds) / 60:.1f} นาที"
                if isinstance(repair_seconds, (int, float))
                else "ไม่ระบุ"
            )
        ),
        (
            f"- System error: {system_errors if system_errors is not None else 'ไม่ระบุ'} เหตุการณ์"
        ),
        (
            "- เวลา system error ที่ยืนยันได้: "
            + (
                f"{float(system_error_seconds) / 60:.1f} นาที"
                if isinstance(system_error_seconds, (int, float))
                else "ไม่ระบุ"
            )
        ),
    ])
    notes = []
    if override:
        notes.append(f"User override: {override}")
    if repair:
        notes.append(f"Route/incident repair: {repair}")
    if notes:
        lines.extend(["", "## หมายเหตุ", ""])
        lines.extend(f"- {note}" for note in notes)
    lines.append("")
    return "\n".join(lines)


def validate_human_final_report_facts(card: dict[str, Any]) -> None:
    facts = card.get("state", {}).get("facts", {})
    final_webps = facts.get("final_webps")
    has_webp = bool(facts.get("final_webp")) or (
        isinstance(final_webps, list) and any(final_webps)
    )
    if not has_webp:
        raise ValueError("human final report requires final_webp or final_webps")
    if not facts.get("final_brief"):
        raise ValueError("human final report requires final_brief")
    if facts.get("webp_export_status") != "PASS":
        raise ValueError("human final report requires webp_export_status=PASS")
    if card.get("source_folder") and facts.get("prompt_move_status") not in {
        "MOVED",
        "ALREADY_DONE",
    }:
        raise ValueError(
            "human final report requires prompt_move_status=MOVED or ALREADY_DONE"
        )
    if not (facts.get("safe_cleanup_status") or facts.get("cleanup_status")):
        raise ValueError("human final report requires cleanup status")
    if facts.get("final_brief_lint_status") != "PASS":
        raise ValueError("human final report requires final_brief_lint_status=PASS")
    if card.get("test_run") and facts.get("user_test_acceptance") is not True:
        raise ValueError("test job requires user_test_acceptance=true before FINAL_DONE")


def write_human_final_report(
    card: dict[str, Any],
    card_path: Path,
    config: dict[str, Any],
) -> Path | None:
    policy = config.get("human_final_report", {})
    if not policy.get("required_for_final_done", False):
        return None
    output = human_final_report_path(card, card_path, config)
    validate_human_final_report_facts(card)
    atomic_text(output, render_human_final_report(card))
    if not output.is_file() or output.stat().st_size == 0:
        raise ValueError(f"human final report was not created: {output}")
    return output


def is_delta_reroute_status(status: str) -> bool:
    upper = status.upper()
    return (
        "REGENERATE" in upper
        or upper == "FIX_TEXT"
        or upper
        in {
            "SAFE_ZONE_REVIEW_REQUIRED",
            "SAFE_ZONE_CLEAR",
        }
    )


def waiting_status(next_station: str) -> str:
    label = re.sub(r"^Agent([0-9]+)$", r"AGENT_\1", next_station, flags=re.IGNORECASE)
    return f"WAITING_{label.upper()}_OUTPUT"


def projected_state_for_result(route: list[str], result: dict[str, Any]) -> tuple[str, str]:
    next_station = result.get("next_station")
    if is_blocking_status(result["status"]):
        return result["status"], result["station"]
    if next_station in {None, "MCP_WEBP_EXPORT", "PM_FINAL"}:
        return result["status"], next_station or "PM_FINAL"
    return waiting_status(next_station), next_station


def state_matches_result(state: dict[str, Any], route: list[str], result: dict[str, Any]) -> bool:
    state_status, state_station = projected_state_for_result(route, result)
    return (
        state.get("status") == state_status
        and state.get("current_station") == state_station
        and state.get("processed", state.get("done")) == result["done"]
        and state.get("missing") == result["missing"]
        and state.get("blocked") == result["blocked"]
    )


def validate_staged_next_input(
    config: dict[str, Any],
    workspace: Path,
    card: dict[str, Any],
    result: dict[str, Any],
) -> None:
    next_station = result.get("next_station")
    if not next_station or is_blocking_status(result["status"]):
        return
    root_template = config.get("station_input_roots", {}).get(next_station)
    if not root_template:
        return
    input_dir = workspace / root_template / card["job_id"]
    if not input_dir.is_dir() or not any(input_dir.iterdir()):
        raise ValueError(f"next-station input is not staged: {input_dir}")
    if next_station in set(config.get("png_input_stations", [])):
        required_set = normalize_required(card["required_set"])
        expected_prompts = required_set
        partial_enabled = bool(config.get("partial_stop_delivery", {}).get("enabled"))
        result_done = normalize_required(result.get("done", [])) if result.get("done") else []
        prompt_level_blocked = [
            f"Prompt{int(match.group(1))}"
            for item in result.get("blocked", [])
            for match in [PROMPT_RE.fullmatch(str(item))]
            if match
        ]
        if (
            partial_enabled
            and result_done
            and set(result_done).issubset(set(required_set))
            and not (set(result_done) & set(prompt_level_blocked))
            and set(prompt_level_blocked).issubset(set(required_set))
        ):
            expected_prompts = result_done
        missing = [
            prompt
            for prompt in expected_prompts
            if not (input_dir / f"{prompt}.png").is_file()
        ]
        if missing:
            raise ValueError(
                f"next-station PNG input incomplete at {input_dir}: {','.join(missing)}"
            )
        if expected_prompts != required_set:
            actual_prompts = {
                f"Prompt{int(match.group(1))}"
                for path in input_dir.glob("*.png")
                for match in [PROMPT_RE.fullmatch(path.name)]
                if path.is_file() and match
            }
            extra = sorted(actual_prompts - set(expected_prompts))
            if extra:
                raise ValueError(
                    f"next-station PNG input has extra prompts outside partial subset at {input_dir}: {','.join(extra)}"
                )


def command_init(args: argparse.Namespace) -> int:
    config = load_json(Path(args.config))
    activation = config.get("workflow_activation", {})
    if (
        str(activation.get("status") or "ACTIVE") != "ACTIVE"
        or activation.get("new_job_dispatch_allowed", True) is not True
    ):
        raise ValueError(
            "WORKFLOW_ACTIVATION_BLOCKED: affected station rule sync/rotation "
            "and activation are required before a new job may be initialized"
        )
    validate_job_id(args.job_id)
    if args.job_type not in config["routes"]:
        raise ValueError(f"unknown job_type: {args.job_type}")
    required_set = normalize_required(args.required_set)
    if args.job_type in {"review", "article_image"}:
        maximum = int(
            config.get("review_efficiency", {}).get(
                "max_prompts_per_job",
                8,
            )
        )
        if len(required_set) > maximum:
            raise ValueError(
                "REVIEW_PROMPT_LIMIT_BLOCKED: "
                f"maximum={maximum} actual={len(required_set)}"
            )
    route = config["routes"][args.job_type]
    language_required = args.job_type in {
        "review",
        "article_image",
        "news",
        "cover",
        "news_resize",
        "language_only",
    }
    if language_required and (
        not str(args.target_country or "").strip()
        or not str(args.resolved_on_image_language or "").strip()
    ):
        raise ValueError(
            "TARGET_LANGUAGE_BLOCKED: --target-country and "
            "--resolved-on-image-language are required"
        )
    card_path = Path(args.output) if args.output else default_card_path(args.job_id)
    if card_path.exists() and not args.replace:
        raise FileExistsError(f"job card already exists: {card_path}")

    family_map: dict[str, str] = {}
    if args.family_map:
        family_map = load_json(Path(args.family_map))
        for prompt, family in family_map.items():
            if normalize_required([prompt])[0] not in required_set:
                raise ValueError(f"family map key is not in required_set: {prompt}")
            validate_family_for_job_type(args.job_type, prompt, family)
    if args.family:
        family_map = {item: args.family for item in required_set}
        for prompt, family in family_map.items():
            validate_family_for_job_type(args.job_type, prompt, family)

    context_qc_policy = config.get("context_qc_policy", {})
    token_ledger_policy = config.get("token_ledger", {})
    initial_facts = {
        "context_qc_raw_data_required": bool(context_qc_policy.get("raw_data_required", False)),
        "raw_data_absence_is_blocker": bool(context_qc_policy.get("raw_data_absence_is_blocker", False)),
        "token_ledger_status": token_ledger_policy.get("missing_status", "PENDING_LOG_READ"),
        "token_ledger_mode": token_ledger_policy.get("mode", "experimental_cost_improvement"),
        "token_ledger_note": "Token usage is recorded as token-summary.md after the job passes and is required before FINAL_DONE.",
        "human_final_report_status": "PENDING",
        "target_country": args.target_country,
        "resolved_on_image_language": args.resolved_on_image_language,
        "run_group_token_rollup_status": "PENDING",
        "final_brief_lint_status": "PENDING",
        "timing_report_status": "PENDING",
    }

    card = {
        "schema_version": 1,
        "workflow_version": config.get("workflow_version"),
        "job_id": args.job_id,
        "job_type": args.job_type,
        "run_mode": args.run_mode,
        "run_group_id": args.run_group_id or args.job_id,
        "test_run": bool(args.test_run),
        "target_country": args.target_country,
        "resolved_on_image_language": args.resolved_on_image_language,
        "created_at": now_iso(),
        "source_folder": args.source_folder[0],
        "source_folders": list(dict.fromkeys(args.source_folder)),
        "source_prompt_paths": list(dict.fromkeys(args.source_prompt)),
        "route_plan": route,
        "required_set": required_set,
        "family_by_prompt": family_map,
        "logo_next_station": logo_next_station(args.job_type),
        "translation_test": bool(args.translation_test),
        "state": {
            "status": "READY",
            "current_station": route[0],
            "done": [],
            "missing": [],
            "blocked": [],
            "latest_result": None,
            "next_action": f"dispatch {route[0]}",
            "facts": initial_facts,
        },
    }
    atomic_json(card_path, card)
    append_event(
        card_path,
        "JOB_QUEUED",
        status="QUEUED",
        station=route[0],
    )
    append_event(card_path, "JOB_INITIALIZED", status="READY", current_station=route[0])
    append_event(
        card_path,
        "STATION_DISPATCHED",
        station=route[0],
        source_station="PM_INIT",
        status="DISPATCHED",
    )
    print(json.dumps({"status": "PASS", "job_id": args.job_id, "job_card": str(card_path)}, ensure_ascii=False))
    return 0


def command_advance_unlocked(args: argparse.Namespace) -> int:
    card_path = Path(args.job_card).resolve()
    result_path = Path(args.result).resolve()
    card = load_json(card_path)
    result = load_json(result_path)
    validate_result(result, card.get("job_id"))

    expected_version = card.get("workflow_version")
    result_version = result.get("workflow_version")
    if expected_version and result_version != expected_version:
        raise ValueError(
            "RULE_VERSION_MISMATCH: "
            f"card={expected_version!r} result={result_version!r}"
        )

    config = load_json(Path(args.config))
    workspace = Path(args.workspace).resolve()
    expected_result = canonical_result_path(
        config,
        workspace,
        result["station"],
        card["job_id"],
    )
    if result_path.resolve() != expected_result:
        raise ValueError(
            f"non-canonical station result: expected={expected_result} actual={result_path.resolve()}"
        )

    state = card.setdefault("state", {})
    route = card.get("route_plan", [])
    result_snapshot, result_sha256 = snapshot_station_result(
        card_path,
        result_path,
        result,
    )
    result_artifact_snapshots = snapshot_result_artifacts(
        card_path,
        result,
        result_snapshot,
    )
    latest_result_sha256 = state.get("latest_result_sha256")
    if (
        latest_result_sha256 == result_sha256
        and state_matches_result(state, route, result)
    ):
        print(json.dumps({
            "status": "ALREADY_ADVANCED",
            "job_id": card["job_id"],
            "current_station": state.get("current_station"),
            "next_action": state.get("next_action"),
            "committed_result_path": str(result_snapshot),
        }, ensure_ascii=False))
        return 0
    if result["station"] not in route:
        raise ValueError(f"result station is outside route: {result['station']}")
    next_station = result.get("next_station")
    if next_station and next_station not in route:
        raise ValueError(f"next_station is outside route: {next_station}")
    current_station = state.get("current_station")
    parallel_agent04_branch = bool(
        card.get("job_type") in REVIEW_FAMILY_JOB_TYPES
        and result["station"] == "Agent04"
        and current_station in {"MCP_WEBP_EXPORT", "PM_FINAL"}
        and isinstance(state.get("active_prompt_subset"), dict)
    )
    parallel_export_branch = bool(
        card.get("job_type") in REVIEW_FAMILY_JOB_TYPES
        and result["station"] == "MCP_WEBP_EXPORT"
        and current_station == "PM_FINAL"
    )
    if (
        current_station
        and current_station != result["station"]
        and not parallel_agent04_branch
        and not parallel_export_branch
    ):
        raise ValueError(
            f"out-of-order result: current={current_station} result={result['station']}"
        )
    if not is_blocking_status(result["status"]) and not is_delta_reroute_status(result["status"]):
        station_index = route.index(result["station"])
        expected_next = route[station_index + 1] if station_index + 1 < len(route) else None
        if next_station != expected_next:
            raise ValueError(
                f"route step mismatch: station={result['station']} "
                f"expected_next={expected_next} actual_next={next_station}"
            )
    validate_staged_next_input(config, workspace, card, result)

    state_status, state_station = projected_state_for_result(route, result)
    if parallel_agent04_branch or parallel_export_branch:
        state_station = str(current_station)
    active_subset = state.get("active_prompt_subset")
    state_done = list(state.get("done", []))
    if isinstance(active_subset, dict) and active_subset.get("status") == "ACTIVE":
        if result["station"] in {"Agent04", "MCP_WEBP_EXPORT", "PM_FINAL"}:
            state_done = list(dict.fromkeys(state_done + result["done"]))
    else:
        state_done = result["done"]
    state.update({
        "status": state_status,
        "current_station": state_station,
        "done": state_done,
        "processed": result["done"],
        "missing": result["missing"],
        "blocked": result["blocked"],
        "latest_result": str(result_snapshot),
        "latest_canonical_result": str(result_path),
        "latest_result_sha256": result_sha256,
        "next_action": result["next_action"],
    })
    update_prompt_delivery(
        card,
        state,
        result,
        result_snapshot,
        result_artifact_snapshots,
    )
    if (
        isinstance(active_subset, dict)
        and active_subset.get("status") == "ACTIVE"
        and result["station"] == "Agent04"
        and not is_delta_reroute_status(result["status"])
    ):
        active_prompts = set(active_subset.get("prompts", []))
        terminal_prompts = set(result["done"]) | set(result["missing"])
        terminal_prompts.update(
            prompt
            for prompt in result["blocked"]
            if isinstance(prompt, str) and PROMPT_RE.fullmatch(prompt)
        )
        if active_prompts.issubset(terminal_prompts):
            state.setdefault("facts", {})["last_repair_subset"] = {
                **active_subset,
                "status": "COMPLETED",
                "completed_by_result": str(result_path),
            }
            state["facts"]["repair_transaction_status"] = "QC_TERMINAL"
            state.pop("active_prompt_subset", None)
    if args.facts_json:
        facts = json.loads(args.facts_json)
        if not isinstance(facts, dict):
            raise ValueError("--facts-json must contain a JSON object")
        state.setdefault("facts", {}).update(facts)

    atomic_json(card_path, card)
    append_event(
        card_path,
        "STATION_RESULT",
        station=result["station"],
        status=result["status"],
        next_station=result.get("next_station"),
        result_path=str(result_snapshot),
        canonical_result_path=str(result_path),
        result_sha256=result_sha256,
        result_artifacts=result_artifact_snapshots,
        branch=(
            "PROMPT_REPAIR_BRANCH"
            if parallel_agent04_branch
            else (
                "PROMPT_EXPORT_BRANCH"
                if parallel_export_branch
                else "MAIN_ROUTE"
            )
        ),
    )
    if result.get("next_station"):
        append_event(
            card_path,
            "STATION_DISPATCHED",
            station=result["next_station"],
            source_station=result["station"],
            status="DISPATCHED",
            source_result_path=str(result_path),
        )
    print(json.dumps({
        "status": state_status,
        "result_status": result["status"],
        "job_id": card["job_id"],
        "current_station": state["current_station"],
        "next_action": state["next_action"],
        "committed_result_path": str(result_snapshot),
    }, ensure_ascii=False))
    return 0 if not is_blocking_status(result["status"]) else 1


def command_advance(args: argparse.Namespace) -> int:
    card_path = Path(args.job_card).resolve()
    lock_path = card_path.with_suffix(".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        result = command_advance_unlocked(args)
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    return result


def command_station_start(args: argparse.Namespace) -> int:
    card_path = Path(args.job_card).resolve()
    card = load_json(card_path)
    station = str(args.station)
    route = card.get("route_plan", [])
    if station not in route:
        raise ValueError(f"station is outside route: {station}")
    current_station = card.get("state", {}).get("current_station")
    if current_station and current_station != station:
        raise ValueError(
            f"out-of-order station start: current={current_station} start={station}"
        )
    if args.at:
        try:
            parsed_at = datetime.fromisoformat(
                str(args.at).replace("Z", "+00:00")
            )
        except ValueError as exc:
            raise ValueError(
                "STATION_START_BLOCKED: --at must be an ISO-8601 timestamp"
            ) from exc
        if parsed_at.tzinfo is None:
            raise ValueError(
                "STATION_START_BLOCKED: --at must include a timezone"
            )

    events = load_audit_events(card_path)
    latest_dispatch_index: int | None = None
    latest_wake_index: int | None = None
    latest_timeout_index: int | None = None
    latest_start_index: int | None = None
    latest_result_index: int | None = None
    for index, event in enumerate(events):
        if event.get("station") != station:
            continue
        name = event.get("event")
        if name == "STATION_DISPATCHED":
            latest_dispatch_index = index
        elif name == "STATION_WAKE_ISSUED":
            latest_wake_index = index
        elif name == "STATION_WAKE_TIMEOUT":
            latest_timeout_index = index
        elif name == "STATION_STARTED":
            latest_start_index = index
        elif name == "STATION_RESULT":
            latest_result_index = index
    if latest_dispatch_index is None:
        raise ValueError(f"STATION_START_BLOCKED: no dispatch event for {station}")
    if (
        latest_wake_index is not None
        and latest_wake_index > latest_dispatch_index
    ):
        active_wake = events[latest_wake_index]
        expected_wake_id = str(active_wake.get("wake_id") or "")
        if (
            latest_timeout_index is not None
            and latest_timeout_index > latest_wake_index
        ):
            raise ValueError(
                "STATION_START_BLOCKED: wake reservation expired; use the "
                "new requeue dispatch"
            )
        if expected_wake_id and args.wake_id != expected_wake_id:
            raise ValueError(
                "STATION_START_BLOCKED: --wake-id must match the active "
                "queue reservation"
            )
    if (
        latest_start_index is not None
        and latest_start_index > latest_dispatch_index
        and (
            latest_result_index is None
            or latest_result_index < latest_start_index
        )
    ):
        print(json.dumps({
            "status": "ALREADY_STARTED",
            "job_id": card["job_id"],
            "station": station,
            "event": events[latest_start_index],
        }, ensure_ascii=False))
        return 0
    workspace = workspace_for_card(card_path)
    station_lock = (
        workspace
        / "jobs/Project Manager/Station Queue"
        / f"{station}.lock"
    )
    station_lock.parent.mkdir(parents=True, exist_ok=True)
    with station_lock.open("a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        busy = station_occupancy(workspace, station)
        if busy is not None and busy.get("job_id") != card.get("job_id"):
            raise ValueError(
                "STATION_START_BLOCKED: station already has an active or "
                f"reserved job: {busy['job_id']}"
            )
        event = append_event(
            card_path,
            "STATION_STARTED",
            at=args.at,
            station=station,
            status="EXECUTING",
        )
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    print(json.dumps({
        "status": "PASS",
        "job_id": card["job_id"],
        "station": station,
        "event": event,
    }, ensure_ascii=False))
    return 0


def command_set(args: argparse.Namespace) -> int:
    card_path = Path(args.job_card)
    card = load_json(card_path)
    state = card.setdefault("state", {})
    if args.status:
        state["status"] = args.status
    if args.current_station:
        state["current_station"] = args.current_station
    if args.next_action:
        state["next_action"] = args.next_action
    if args.facts_json:
        facts = json.loads(args.facts_json)
        if not isinstance(facts, dict):
            raise ValueError("--facts-json must contain a JSON object")
        state.setdefault("facts", {}).update(facts)
    if args.family_map_json:
        raw_map = json.loads(args.family_map_json)
        if not isinstance(raw_map, dict):
            raise ValueError("--family-map-json must contain a JSON object")
        family_map: dict[str, str] = {}
        for key, value in raw_map.items():
            prompt = normalize_required([key])[0]
            validate_family_for_job_type(card.get("job_type", ""), prompt, value)
            family_map[prompt] = value
        required = set(card.get("required_set", []))
        if set(family_map) != required:
            raise ValueError("family map keys must exactly match job-card required_set")
        card["family_by_prompt"] = family_map
    human_report: Path | None = None
    if state.get("status") == "FINAL_DONE":
        validate_token_ledger_for_final_done(card, card_path)
        config = load_json(DEFAULT_CONFIG)
        human_report = write_human_final_report(card, card_path, config)
        if human_report is not None:
            state.setdefault("facts", {}).update({
                "human_final_report_status": "RECORDED",
                "human_final_report_path": str(human_report),
            })
    atomic_json(card_path, card)
    append_event(
        card_path,
        "STATE_UPDATED",
        status=state.get("status"),
        current_station=state.get("current_station"),
    )
    print(json.dumps({
        "status": "PASS",
        "job_id": card["job_id"],
        "state": state,
        "human_final_report": str(human_report) if human_report else None,
    }, ensure_ascii=False))
    return 0


def render_markdown(card: dict[str, Any], language: str) -> str:
    state = card.get("state", {})
    facts = state.get("facts", {})
    token_ledger_status = facts.get("token_ledger_status", "PENDING_LOG_READ")
    token_summary_md_path = facts.get("token_summary_md_path", "none")
    token_cost = facts.get("token_cost_thb")
    token_note = facts.get("token_ledger_note")
    if language == "th":
        labels = {
            "title": "รายงานสรุปงาน",
            "status": "สถานะ",
            "type": "ประเภทงาน",
            "required": "ชุดที่ต้องส่ง",
            "done": "เสร็จ",
            "missing": "ขาด",
            "blocked": "ติดขัด",
            "output": "ผลลัพธ์สุดท้าย",
            "next": "ขั้นตอนถัดไป",
            "token_title": "รายงาน Token จาก log",
            "token_status": "สถานะรายงาน token",
            "token_summary": "ไฟล์ Markdown",
            "token_cost": "ต้นทุน token โดยประมาณ",
            "token_note": "หมายเหตุ",
        }
    else:
        labels = {
            "title": "Final Continuation Report",
            "status": "Status",
            "type": "job_type",
            "required": "required_set",
            "done": "done",
            "missing": "missing",
            "blocked": "blocked",
            "output": "final_output",
            "next": "next_action",
            "token_title": "Token Report From Logs",
            "token_status": "token_ledger_status",
            "token_summary": "token_summary_md_path",
            "token_cost": "estimated_token_cost_thb",
            "token_note": "note",
        }
    def join(values: list[str]) -> str:
        return ", ".join(values) if values else "none"
    return "\n".join([
        f"# {labels['title']} - {card['job_id']}",
        "",
        f"- {labels['status']}: {state.get('status', 'UNKNOWN')}",
        f"- job_id: {card['job_id']}",
        f"- {labels['type']}: {card['job_type']}",
        f"- run_mode: {card['run_mode']}",
        f"- {labels['required']}: {join(card.get('required_set', []))}",
        f"- {labels['done']}: {join(state.get('done', []))}",
        f"- {labels['missing']}: {join(state.get('missing', []))}",
        f"- {labels['blocked']}: {join(state.get('blocked', []))}",
        f"- {labels['output']}: {facts.get('final_output', 'none')}",
        f"- {labels['next']}: {state.get('next_action', 'none')}",
        "",
        f"## {labels['token_title']}",
        "",
        f"- {labels['token_status']}: {token_ledger_status}",
        f"- {labels['token_summary']}: {token_summary_md_path}",
        f"- {labels['token_cost']}: {token_cost if token_cost is not None else 'none'}",
        f"- {labels['token_note']}: {token_note or 'recorded as Markdown from logs after the job passes; required before FINAL_DONE'}",
        "",
    ])


def command_render(args: argparse.Namespace) -> int:
    card = load_json(Path(args.job_card))
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render_markdown(card, args.language), encoding="utf-8")
    print(json.dumps({"status": "PASS", "job_id": card["job_id"], "report": str(output)}, ensure_ascii=False))
    return 0


def command_render_human(args: argparse.Namespace) -> int:
    card_path = Path(args.job_card)
    card = load_json(card_path)
    config = load_json(Path(args.config))
    validate_human_final_report_facts(card)
    canonical = human_final_report_path(card, card_path, config)
    if args.output:
        requested = Path(args.output).resolve()
        if requested != canonical:
            raise ValueError(
                f"human final report path mismatch: expected={canonical} actual={requested}"
            )
    atomic_text(canonical, render_human_final_report(card))
    card.setdefault("state", {}).setdefault("facts", {}).update({
        "human_final_report_status": "RECORDED",
        "human_final_report_path": str(canonical),
    })
    atomic_json(card_path, card)
    append_event(
        card_path,
        "HUMAN_FINAL_REPORT_RECORDED",
        report_path=str(canonical),
    )
    print(json.dumps({
        "status": "PASS",
        "job_id": card["job_id"],
        "human_final_report": str(canonical),
    }, ensure_ascii=False))
    return 0


def command_summary(args: argparse.Namespace) -> int:
    card = load_json(Path(args.job_card))
    state = card.get("state", {})
    print(json.dumps({
        "job_id": card.get("job_id"),
        "job_type": card.get("job_type"),
        "run_mode": card.get("run_mode"),
        "status": state.get("status"),
        "current_station": state.get("current_station"),
        "required_set": card.get("required_set", []),
        "done": state.get("done", []),
        "missing": state.get("missing", []),
        "blocked": state.get("blocked", []),
        "latest_result": state.get("latest_result"),
        "next_action": state.get("next_action"),
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init")
    init.add_argument("--job-id", required=True)
    init.add_argument("--job-type", required=True)
    init.add_argument("--run-mode", choices=["NORMAL_RUN", "DELTA_RUN", "INCIDENT_RUN"], default="NORMAL_RUN")
    init.add_argument("--run-group-id")
    init.add_argument("--test-run", action="store_true")
    init.add_argument("--target-country")
    init.add_argument("--resolved-on-image-language")
    init.add_argument("--required-set", required=True, help="Comma-separated Prompt IDs, for example Prompt1,Prompt2")
    init.add_argument(
        "--source-folder",
        action="append",
        required=True,
        help="Exact root source-package folder; repeat only for a compatible batch",
    )
    init.add_argument(
        "--source-prompt",
        action="append",
        default=[],
        help="Exact root Prompt path; repeat once per Prompt file",
    )
    init.add_argument("--family", choices=sorted(VALID_FAMILIES))
    init.add_argument("--family-map", help="JSON object mapping Prompt IDs to Family A or Family B")
    init.add_argument("--translation-test", action="store_true")
    init.add_argument("--config", default=str(DEFAULT_CONFIG))
    init.add_argument("--output")
    init.add_argument("--replace", action="store_true")
    init.set_defaults(func=command_init)

    advance = sub.add_parser("advance")
    advance.add_argument("--job-card", required=True)
    advance.add_argument("--result", required=True)
    advance.add_argument("--facts-json")
    advance.add_argument("--config", default=str(DEFAULT_CONFIG))
    advance.add_argument("--workspace", default=str(ROOT))
    advance.set_defaults(func=command_advance)

    station_start = sub.add_parser("station-start")
    station_start.add_argument("--job-card", required=True)
    station_start.add_argument("--station", required=True)
    station_start.add_argument("--wake-id")
    station_start.add_argument("--at")
    station_start.set_defaults(func=command_station_start)

    set_state = sub.add_parser("set")
    set_state.add_argument("--job-card", required=True)
    set_state.add_argument("--status")
    set_state.add_argument("--current-station")
    set_state.add_argument("--next-action")
    set_state.add_argument("--facts-json")
    set_state.add_argument("--family-map-json")
    set_state.set_defaults(func=command_set)

    render = sub.add_parser("render-report")
    render.add_argument("--job-card", required=True)
    render.add_argument("--language", choices=["th", "en"], required=True)
    render.add_argument("--output", required=True)
    render.set_defaults(func=command_render)

    render_human = sub.add_parser("render-human-report")
    render_human.add_argument("--job-card", required=True)
    render_human.add_argument("--output")
    render_human.add_argument("--config", default=str(DEFAULT_CONFIG))
    render_human.set_defaults(func=command_render_human)

    summary = sub.add_parser("summary")
    summary.add_argument("--job-card", required=True)
    summary.set_defaults(func=command_summary)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
