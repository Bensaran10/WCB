#!/usr/bin/env python3
"""Block WCB WebP export without checksum-bound canonical Agent04 approval."""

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


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/wcb_factory.json"
WEBP_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.webp$")
FULL_PASS = "QC_PASS_READY_FOR_WEBP_EXPORT"
PARTIAL_PASS = "PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT"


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


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_workspace_path(raw: Any, workspace: Path, label: str) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise SystemExit(f"{label} is missing")
    path = Path(raw)
    resolved = path.resolve() if path.is_absolute() else (workspace / path).resolve()
    try:
        resolved.relative_to(workspace)
    except ValueError as exc:
        raise SystemExit(f"{label} is outside workspace: {resolved}") from exc
    return resolved


def relative(path: Path, workspace: Path) -> str:
    return str(path.resolve().relative_to(workspace))


def prompt_list(value: Any, label: str) -> list[str]:
    if not isinstance(value, list):
        raise SystemExit(f"{label} must be an array")
    result: list[str] = []
    for raw in value:
        prompt = str(raw)
        if not re.fullmatch(r"Prompt[1-9][0-9]*", prompt):
            raise SystemExit(f"{label} contains invalid Prompt: {prompt}")
        if prompt in result:
            raise SystemExit(f"{label} contains duplicate Prompt: {prompt}")
        result.append(prompt)
    return result


def validate_partial_scope(
    card: dict[str, Any],
    result: dict[str, Any],
    required: list[str],
    done: list[str],
    config: dict[str, Any],
) -> None:
    status = str(result.get("status") or "")
    remainder = set(required) - set(done)
    missing = set(prompt_list(result.get("missing", []), "Agent04 result missing"))
    blocked = set(prompt_list(result.get("blocked", []), "Agent04 result blocked"))
    if set(done) & (missing | blocked):
        raise SystemExit("Agent04 result Prompt sets overlap")
    if status == FULL_PASS:
        if done != required or missing or blocked:
            raise SystemExit("full Agent04 PASS must cover the complete required_set")
        return
    if status != PARTIAL_PASS:
        raise SystemExit(f"Agent04 result status is not export-authorized: {status}")
    if config.get("partial_stop_delivery", {}).get("enabled") is not True:
        raise SystemExit("partial STOP delivery is disabled")
    if card.get("state", {}).get("status") != "STOP":
        raise SystemExit("partial Agent04 PASS is allowed only for a STOP job")
    if not done or not set(done).issubset(required):
        raise SystemExit("partial Agent04 PASS has an invalid done set")
    if missing | blocked != remainder:
        raise SystemExit(
            "partial Agent04 PASS must account for every non-exported Prompt"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-card", required=True)
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--workspace", default=str(ROOT))
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--output")
    args = parser.parse_args()

    workspace = Path(args.workspace).resolve()
    config = load_object(Path(args.config).resolve(), "config")
    card_path = Path(args.job_card).resolve()
    card = load_object(card_path, "job card")
    job_id = str(card.get("job_id") or "")
    workflow_version = str(card.get("workflow_version") or "")
    if not job_id or not workflow_version:
        raise SystemExit("job card is missing job_id/workflow_version")
    if config.get("workflow_version") != workflow_version:
        raise SystemExit("job/config RULE_VERSION_MISMATCH")
    expected_card_path = (
        workspace
        / "jobs/Project Manager/Report ประจำวัน"
        / job_id
        / "job-card.json"
    ).resolve()
    if card_path != expected_card_path:
        raise SystemExit(f"job card is not canonical: {expected_card_path}")
    required = prompt_list(card.get("required_set"), "job required_set")

    gate = config.get("final_output", {}).get("agent04_export_gate", {})
    allowed_statuses = set(gate.get(
        "allowed_result_statuses",
        [FULL_PASS, PARTIAL_PASS],
    ))
    result_template = config.get("station_result_paths", {}).get("Agent04")
    if not isinstance(result_template, str) or not result_template:
        raise SystemExit("config missing canonical Agent04 station-result path")
    result_path = (workspace / result_template.format(job_id=job_id)).resolve()
    result = load_object(result_path, "canonical Agent04 station result")
    if result.get("job_id") != job_id or result.get("station") != "Agent04":
        raise SystemExit("canonical result is not for this job/Agent04")
    if result.get("workflow_version") != workflow_version:
        raise SystemExit("Agent04 result RULE_VERSION_MISMATCH")
    if result.get("status") not in allowed_statuses:
        raise SystemExit("Agent04 result status is not allowed by export gate")
    if result.get("next_station") != gate.get(
        "required_next_station",
        "MCP_WEBP_EXPORT",
    ):
        raise SystemExit("Agent04 result does not hand off to MCP_WEBP_EXPORT")
    if prompt_list(result.get("required_set"), "Agent04 required_set") != required:
        raise SystemExit("Agent04 result required_set mismatch")
    done = prompt_list(result.get("done"), "Agent04 done")
    validate_partial_scope(card, result, required, done, config)

    expected_input_dir = (
        workspace
        / str(gate.get("approved_png_dir", "jobs/QC/output/{job_id}")).format(
            job_id=job_id
        )
    ).resolve()
    input_dir = resolve_workspace_path(args.input_dir, workspace, "input directory")
    if input_dir != expected_input_dir or not input_dir.is_dir():
        raise SystemExit(
            f"WebP input must be canonical Agent04 output: {expected_input_dir}"
        )

    manifest_path = resolve_workspace_path(
        result.get("manifest_path"),
        workspace,
        "Agent04 manifest path",
    )
    manifest = load_object(manifest_path, "Agent04 manifest")
    for label, value in (
        ("job_id", job_id),
        ("workflow_version", workflow_version),
        ("station", "Agent04"),
        ("status", result.get("status")),
    ):
        if manifest.get(label) != value:
            raise SystemExit(f"Agent04 manifest {label} mismatch")
    if prompt_list(manifest.get("done"), "Agent04 manifest done") != done:
        raise SystemExit("Agent04 result/manifest done mismatch")
    manifest_input_dir = resolve_workspace_path(
        manifest.get("approved_png_output_dir"),
        workspace,
        "Agent04 approved PNG directory",
    )
    if manifest_input_dir != input_dir:
        raise SystemExit("Agent04 manifest approved PNG directory mismatch")

    facts_path = resolve_workspace_path(
        result.get("facts_path") or manifest.get("facts_path"),
        workspace,
        "Agent04 visual fact sheet path",
    )
    facts = load_object(facts_path, "Agent04 visual fact sheet")
    if facts.get("job_id") != job_id or facts.get("station") != "Agent04":
        raise SystemExit("visual fact sheet is not for this job/Agent04")
    if facts.get("workflow_version") != workflow_version:
        raise SystemExit("visual fact sheet RULE_VERSION_MISMATCH")
    if facts.get("status") != result.get("status"):
        raise SystemExit("Agent04 result/visual fact sheet status mismatch")
    fact_images = facts.get("images")
    if not isinstance(fact_images, list):
        raise SystemExit("visual fact sheet images must be an array")
    fact_by_prompt: dict[str, dict[str, Any]] = {}
    for row in fact_images:
        if not isinstance(row, dict):
            raise SystemExit("visual fact sheet image row must be an object")
        prompt = str(row.get("prompt") or "")
        if prompt in fact_by_prompt:
            raise SystemExit(f"duplicate visual fact row: {prompt}")
        fact_by_prompt[prompt] = row

    approved_rows = manifest.get("approved_pngs")
    if not isinstance(approved_rows, list):
        raise SystemExit("Agent04 manifest approved_pngs must be an array")
    approved_by_prompt: dict[str, dict[str, Any]] = {}
    for row in approved_rows:
        if not isinstance(row, dict):
            raise SystemExit("approved_pngs row must be an object")
        prompt = str(row.get("prompt") or "")
        if prompt in approved_by_prompt:
            raise SystemExit(f"duplicate approved PNG row: {prompt}")
        approved_by_prompt[prompt] = row
    if set(approved_by_prompt) != set(done):
        raise SystemExit("approved PNG set must exactly match Agent04 done set")

    actual_pngs = sorted(input_dir.glob("*.png"))
    actual_prompts = {path.stem for path in actual_pngs}
    if actual_prompts != set(done):
        raise SystemExit(
            "canonical Agent04 output PNG set must exactly match export-approved Prompts"
        )

    safe_policy = config.get("logo_safe_zone_policy", {})
    required_safe_status = str(
        gate.get("required_safe_zone_visual_status")
        or safe_policy.get("required_visual_status")
        or "PASS_NO_VISIBLE_SAFE_ZONE_PLACEHOLDER"
    )
    forbidden = {
        str(value)
        for value in safe_policy.get("forbidden_visible_artifacts", [])
    }
    if not forbidden:
        raise SystemExit("config logo Safe Zone forbidden-artifact list is empty")

    export_items: list[dict[str, Any]] = []
    final_names: set[str] = set()
    for prompt in done:
        approved = approved_by_prompt[prompt]
        source = resolve_workspace_path(
            approved.get("path"),
            workspace,
            f"{prompt} approved PNG",
        )
        expected_source = (input_dir / f"{prompt}.png").resolve()
        if source != expected_source or not source.is_file():
            raise SystemExit(f"{prompt}: approved PNG path is not canonical")
        digest = sha256_file(source)
        if approved.get("sha256") != digest:
            raise SystemExit(f"{prompt}: approved PNG checksum mismatch")
        if approved.get("logo_safe_zone_visual_status") != required_safe_status:
            raise SystemExit(
                f"{prompt}: approved manifest lacks required Safe Zone visual PASS"
            )

        fact = fact_by_prompt.get(prompt)
        if not isinstance(fact, dict):
            raise SystemExit(f"{prompt}: visual fact row is missing")
        if fact.get("decision") != "PASS" or fact.get("critical_defects") not in ([], None):
            raise SystemExit(f"{prompt}: visual fact is not a clean PASS")
        fact_digest = str(fact.get("image_sha256") or fact.get("sha256") or "")
        if fact_digest != digest:
            raise SystemExit(f"{prompt}: visual fact checksum mismatch")
        safe_check = fact.get("logo_safe_zone_visual_check")
        if not isinstance(safe_check, dict):
            raise SystemExit(f"{prompt}: checksum-bound Safe Zone visual check is missing")
        if safe_check.get("status") != required_safe_status:
            raise SystemExit(f"{prompt}: Safe Zone visual status is not export-ready")
        if safe_check.get("image_sha256") != digest:
            raise SystemExit(f"{prompt}: Safe Zone visual-check checksum mismatch")
        if safe_check.get("inspected_full_frame") is not True:
            raise SystemExit(f"{prompt}: Safe Zone full frame was not inspected")
        absent = {
            str(value)
            for value in safe_check.get("forbidden_artifacts_absent", [])
        }
        missing_absence = sorted(forbidden - absent)
        if missing_absence:
            raise SystemExit(
                f"{prompt}: Safe Zone inspection omitted forbidden artifacts: "
                + ",".join(missing_absence)
            )

        final_name = str(approved.get("final_webp_filename") or "")
        if not WEBP_RE.fullmatch(final_name) or Path(final_name).name != final_name:
            raise SystemExit(f"{prompt}: invalid final WebP filename")
        if final_name in final_names:
            raise SystemExit(f"duplicate final WebP filename: {final_name}")
        final_names.add(final_name)
        export_items.append({
            "prompt": prompt,
            "source": relative(source, workspace),
            "sha256": digest,
            "final_webp_filename": final_name,
            "logo_safe_zone_visual_status": required_safe_status,
        })

    output_template = config.get("final_output", {}).get(
        "pre_export_guard_path",
        "jobs/Project Manager/Report ประจำวัน/{job_id}/webp-export-guard.json",
    )
    output = (
        Path(args.output).resolve()
        if args.output
        else (workspace / str(output_template).format(job_id=job_id)).resolve()
    )
    canonical_output = (
        workspace / str(output_template).format(job_id=job_id)
    ).resolve()
    if output != canonical_output:
        raise SystemExit(f"guard output is not canonical: {canonical_output}")
    payload = {
        "schema_version": 1,
        "status": "WEBP_EXPORT_GUARD_PASS",
        "job_id": job_id,
        "workflow_version": workflow_version,
        "job_card_sha256": sha256_file(card_path),
        "agent04_result_status": result.get("status"),
        "agent04_result_path": relative(result_path, workspace),
        "agent04_manifest_path": relative(manifest_path, workspace),
        "agent04_facts_path": relative(facts_path, workspace),
        "input_dir": relative(input_dir, workspace),
        "approved_prompts": done,
        "approved_items": export_items,
        "checked_at": now_iso(),
    }
    atomic_json(output, payload)
    print(json.dumps({
        "status": payload["status"],
        "job_id": job_id,
        "approved_prompts": done,
        "guard": relative(output, workspace),
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
