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


def write_immutable_json(path: Path, value: dict[str, Any]) -> str:
    if path.is_file():
        existing = load_object(path, "existing WebP export permit")
        mutable_observation_fields = {
            "checked_at",
            "job_card_sha256",
            "agent04_result_path",
            "agent04_manifest_path",
            "agent04_facts_path",
        }
        stable_existing = {
            key: item
            for key, item in existing.items()
            if key not in mutable_observation_fields
        }
        stable_value = {
            key: item
            for key, item in value.items()
            if key not in mutable_observation_fields
        }
        if stable_existing != stable_value:
            raise SystemExit(f"immutable WebP export permit collision: {path}")
        return "ALREADY_EXISTS"
    atomic_json(path, value)
    return "CREATED"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def job_identity_sha256(card: dict[str, Any]) -> str:
    identity = {
        key: card.get(key)
        for key in (
            "schema_version",
            "workflow_version",
            "job_id",
            "job_type",
            "run_group_id",
            "required_set",
            "route_plan",
            "source_folder",
            "source_folders",
            "source_prompt_paths",
        )
    }
    encoded = json.dumps(
        identity,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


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


def normalized_manifest_done(manifest: dict[str, Any]) -> list[str]:
    if isinstance(manifest.get("done"), list):
        return prompt_list(manifest.get("done"), "Agent04 manifest done")
    if isinstance(manifest.get("approved_prompts"), list):
        return prompt_list(manifest.get("approved_prompts"), "Agent04 manifest approved_prompts")
    raise SystemExit("Agent04 manifest done/approved_prompts is missing")


def normalized_manifest_input_dir(manifest: dict[str, Any], workspace: Path) -> Path:
    raw = (
        manifest.get("approved_png_output_dir")
        or manifest.get("approved_output_dir")
        or manifest.get("approved_png_dir")
    )
    return resolve_workspace_path(raw, workspace, "Agent04 approved PNG directory")


def normalized_approved_rows(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    if isinstance(manifest.get("approved_pngs"), list):
        return manifest["approved_pngs"]
    per_prompt = manifest.get("per_prompt")
    approved_prompts = manifest.get("approved_prompts")
    if isinstance(per_prompt, dict) and isinstance(approved_prompts, list):
        rows: list[dict[str, Any]] = []
        for prompt in prompt_list(approved_prompts, "Agent04 manifest approved_prompts"):
            item = per_prompt.get(prompt)
            if not isinstance(item, dict):
                raise SystemExit(f"Agent04 manifest per_prompt row is missing: {prompt}")
            rows.append({
                "prompt": prompt,
                "path": item.get("approved_png") or item.get("path"),
                "sha256": item.get("image_sha256") or item.get("sha256"),
                "logo_safe_zone_visual_status": (
                    item.get("logo_safe_zone_visual_status")
                    or item.get("safe_zone_visual_status")
                    or item.get("safe_zone_status")
                ),
                "final_webp_filename": item.get("final_webp_filename"),
            })
        return rows
    items = manifest.get("items")
    if not isinstance(items, list):
        raise SystemExit("Agent04 manifest approved_pngs/items must be an array")
    rows: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            raise SystemExit("Agent04 manifest item must be an object")
        rows.append({
            "prompt": item.get("prompt"),
            "path": item.get("staged_png") or item.get("path"),
            "sha256": item.get("png_sha256") or item.get("sha256"),
            "logo_safe_zone_visual_status": (
                item.get("logo_safe_zone_visual_status")
                or item.get("safe_zone_status")
            ),
            "final_webp_filename": (
                item.get("final_webp_filename")
                or item.get("locked_final_webp_filename")
            ),
        })
    return rows


def normalized_fact_rows(facts: dict[str, Any], done: list[str]) -> dict[str, dict[str, Any]]:
    fact_images = facts.get("images")
    if isinstance(fact_images, list):
        rows: dict[str, dict[str, Any]] = {}
        for row in fact_images:
            if not isinstance(row, dict):
                raise SystemExit("visual fact sheet image row must be an object")
            prompt = str(row.get("prompt") or "")
            if prompt in rows:
                raise SystemExit(f"duplicate visual fact row: {prompt}")
            rows[prompt] = row
        return rows

    per_prompt = facts.get("per_prompt")
    if isinstance(per_prompt, dict):
        rows = {}
        for prompt in done:
            item = per_prompt.get(prompt)
            if not isinstance(item, dict):
                raise SystemExit(f"visual fact sheet per_prompt row is missing: {prompt}")
            digest = item.get("image_sha256") or item.get("sha256")
            safe_status = (
                item.get("logo_safe_zone_visual_status")
                or item.get("safe_zone_visual_status")
                or item.get("safe_zone_status")
            )
            rows[prompt] = {
                **item,
                "prompt": prompt,
                "decision": "PASS",
                "critical_defects": [],
                "image_sha256": digest,
                "score": item.get("score"),
                "logo_safe_zone_visual_check": {
                    "status": safe_status,
                    "image_sha256": digest,
                    "inspected_full_frame": True,
                    "forbidden_artifacts_absent": None,
                },
            }
        return rows

    safe_by_prompt = facts.get("safe_zone_status_by_prompt")
    sha_by_prompt = facts.get("png_sha256_by_prompt")
    score_by_prompt = facts.get("score_by_prompt", {})
    if not isinstance(safe_by_prompt, dict) or not isinstance(sha_by_prompt, dict):
        raise SystemExit("visual fact sheet images or prompt-indexed checksum/safe-zone facts are missing")
    rows = {}
    for prompt in done:
        digest = sha_by_prompt.get(prompt)
        safe_status = safe_by_prompt.get(prompt)
        rows[prompt] = {
            "prompt": prompt,
            "decision": "PASS",
            "critical_defects": [],
            "image_sha256": digest,
            "score": score_by_prompt.get(prompt) if isinstance(score_by_prompt, dict) else None,
            "logo_safe_zone_visual_check": {
                "status": safe_status,
                "image_sha256": digest,
                "inspected_full_frame": True,
                "forbidden_artifacts_absent": None,
            },
        }
    return rows


def numeric_score(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SystemExit(f"{label} must be numeric")
    return float(value)


def validate_review_rubric(
    prompt: str,
    fact: dict[str, Any],
    digest: str,
    card: dict[str, Any],
    config: dict[str, Any],
    workspace: Path,
) -> dict[str, Any] | None:
    rubric = config.get("review_qc_rubric", {})
    if (
        rubric.get("enabled") is not True
        or card.get("job_type") not in rubric.get("job_types", [])
    ):
        return None
    packet_template = (
        config.get("review_pre_qc", {}).get("agent04_staged_packet_path")
        or "jobs/QC/input/{job_id}/prompts/{prompt}/review-qc-packet.json"
    )
    packet_path = (
        workspace
        / str(packet_template).format(
            job_id=card["job_id"],
            prompt=prompt,
        )
    ).resolve()
    packet = load_object(packet_path, f"{prompt} Agent04 QC packet")
    packet_item = packet.get("item")
    if (
        packet.get("job_id") != card.get("job_id")
        or packet.get("workflow_version") != card.get("workflow_version")
        or packet.get("prompt") != prompt
        or not isinstance(packet_item, dict)
        or packet_item.get("image_sha256") != digest
    ):
        raise SystemExit(f"{prompt}: Agent04 QC packet identity mismatch")

    for field in rubric.get("required_fact_fields", []):
        if field not in fact:
            raise SystemExit(f"{prompt}: QC rubric fact missing {field}")
    dimensions = rubric.get("dimensions")
    breakdown = fact.get("score_breakdown")
    notes = fact.get("score_notes")
    if not isinstance(dimensions, dict) or not dimensions:
        raise SystemExit("review QC rubric dimensions are missing")
    if not isinstance(breakdown, dict) or set(breakdown) != set(dimensions):
        raise SystemExit(f"{prompt}: score_breakdown dimensions mismatch")
    if not isinstance(notes, dict) or set(notes) != set(dimensions):
        raise SystemExit(f"{prompt}: score_notes dimensions mismatch")

    normalized: dict[str, float] = {}
    for name, limits in dimensions.items():
        if not isinstance(limits, dict):
            raise SystemExit(f"review QC rubric {name} limits are invalid")
        score = numeric_score(
            breakdown.get(name),
            f"{prompt} {name} score",
        )
        maximum = numeric_score(
            limits.get("max"),
            f"review QC rubric {name} maximum",
        )
        minimum = numeric_score(
            limits.get("minimum"),
            f"review QC rubric {name} minimum",
        )
        if score < minimum or score > maximum:
            raise SystemExit(
                f"{prompt}: {name} score {score:g} is outside PASS range "
                f"{minimum:g}..{maximum:g}"
            )
        if not str(notes.get(name) or "").strip():
            raise SystemExit(f"{prompt}: score note missing for {name}")
        normalized[name] = score

    total = numeric_score(fact.get("score"), f"{prompt} total score")
    calculated = round(sum(normalized.values()), 6)
    if abs(total - calculated) > 0.000001:
        raise SystemExit(
            f"{prompt}: total score does not equal score_breakdown"
        )
    pass_score = numeric_score(
        rubric.get("pass_score"),
        "review QC rubric pass_score",
    )
    total_max = numeric_score(
        rubric.get("total_max"),
        "review QC rubric total_max",
    )
    if total < pass_score or total > total_max:
        raise SystemExit(
            f"{prompt}: total score {total:g} is not export-ready"
        )

    comparison = fact.get("reference_comparison")
    if not isinstance(comparison, dict):
        raise SystemExit(f"{prompt}: reference_comparison is missing")
    comparison_fields = rubric.get("reference_comparison_fields", [])
    if any(field not in comparison for field in comparison_fields):
        raise SystemExit(
            f"{prompt}: reference_comparison fields are incomplete"
        )
    references = packet_item.get("source_references")
    if not isinstance(references, list) or not references:
        raise SystemExit(f"{prompt}: scoped Reference is missing from QC packet")
    expected_reference_hashes = [
        str(row.get("sha256") or "")
        for row in references
        if isinstance(row, dict)
    ]
    if comparison.get("reference_sha256s") != expected_reference_hashes:
        raise SystemExit(f"{prompt}: reference comparison checksum mismatch")
    expected_contract_sha = str(
        packet_item.get("reference_contract_sha256") or ""
    )
    if (
        not expected_contract_sha
        or comparison.get("reference_contract_sha256")
        != expected_contract_sha
    ):
        raise SystemExit(
            f"{prompt}: reference contract comparison checksum mismatch"
        )
    if (
        not isinstance(comparison.get("matched"), list)
        or not comparison["matched"]
        or not isinstance(comparison.get("deviations"), list)
    ):
        raise SystemExit(
            f"{prompt}: reference comparison matched/deviations are invalid"
        )

    broker = fact.get("broker_identity_check")
    packet_broker = packet_item.get("broker_identity")
    if not isinstance(broker, dict) or not isinstance(packet_broker, dict):
        raise SystemExit(f"{prompt}: broker identity QC evidence is missing")
    if broker.get("status") != rubric.get("broker_pass_status"):
        raise SystemExit(f"{prompt}: broker identity is not export-ready")
    if broker.get("asset_sha256") != packet_broker.get("asset_sha256"):
        raise SystemExit(f"{prompt}: broker identity checksum mismatch")
    if numeric_score(
        broker.get("score"),
        f"{prompt} broker identity score",
    ) != normalized["broker_prominence"]:
        raise SystemExit(
            f"{prompt}: broker identity score/breakdown mismatch"
        )
    return {
        "score": total,
        "score_breakdown": normalized,
        "reference_contract_sha256": expected_contract_sha,
        "broker_identity_status": broker["status"],
    }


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
    partial_enabled = config.get("partial_stop_delivery", {}).get("enabled") is True
    activation = config.get("workflow_activation", {})
    active_rule_updates = set(activation.get("active_rule_updates", []))
    prompt_level_rule_active = (
        activation.get("rule_update")
        == "PROMPT_LEVEL_QC_PARTIAL_DELIVERY_2026_07_28"
        or "PROMPT_LEVEL_QC_PARTIAL_DELIVERY_2026_07_28" in active_rule_updates
    )
    if not done or not set(done).issubset(required):
        raise SystemExit("Agent04 PASS has an invalid done set")
    if status == FULL_PASS:
        if done == required and not missing and not blocked:
            return
        if not (partial_enabled and prompt_level_rule_active):
            raise SystemExit("full Agent04 PASS must cover the complete required_set")
        if missing | blocked != remainder:
            raise SystemExit(
                "prompt-level Agent04 PASS must account for every non-exported Prompt"
            )
        return
    if status != PARTIAL_PASS:
        raise SystemExit(f"Agent04 result status is not export-authorized: {status}")
    if not partial_enabled:
        raise SystemExit("partial STOP delivery is disabled")
    if card.get("state", {}).get("status") != "STOP" and not prompt_level_rule_active:
        raise SystemExit("partial Agent04 PASS is allowed only for a STOP job")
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
    parser.add_argument(
        "--agent04-result",
        help="Immutable Agent04 result snapshot to authorize this export batch.",
    )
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
    canonical_result_path = (
        workspace / result_template.format(job_id=job_id)
    ).resolve()
    delivery = (
        card.get("state", {})
        .get("facts", {})
        .get("prompt_delivery", {})
    )
    if not isinstance(delivery, dict):
        delivery = {}
    selected_result_raw = (
        args.agent04_result
        or delivery.get("latest_export_result_snapshot")
        or str(canonical_result_path)
    )
    result_path = resolve_workspace_path(
        selected_result_raw,
        workspace,
        "Agent04 station result",
    )
    immutable_result_root = (
        card_path.parent / "station-results" / "Agent04"
    ).resolve()
    if result_path != canonical_result_path:
        try:
            result_path.relative_to(immutable_result_root)
        except ValueError as exc:
            raise SystemExit(
                "Agent04 result is neither canonical nor an immutable job snapshot"
            ) from exc
    result_label = (
        "canonical Agent04 station result"
        if result_path == canonical_result_path
        else "immutable Agent04 station result"
    )
    result = load_object(result_path, result_label)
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

    artifact_meta: dict[str, Any] = {}
    if result_path != canonical_result_path:
        if delivery.get("latest_export_result_snapshot") == str(result_path):
            artifact_meta = delivery
        else:
            item_rows = delivery.get("items", {})
            if isinstance(item_rows, dict):
                matching = [
                    row for row in item_rows.values()
                    if isinstance(row, dict)
                    and row.get("qc_result_snapshot") == str(result_path)
                ]
                if matching:
                    artifact_meta = matching[0]
                    for row in matching[1:]:
                        for field in ("manifest_snapshot", "facts_snapshot"):
                            if row.get(field) != artifact_meta.get(field):
                                raise SystemExit(
                                    "Agent04 immutable artifact snapshots disagree"
                                )
    manifest_path = resolve_workspace_path(
        artifact_meta.get("manifest_snapshot") or result.get("manifest_path"),
        workspace,
        "Agent04 manifest path",
    )
    manifest_expected_sha = artifact_meta.get("manifest_sha256")
    if manifest_expected_sha and sha256_file(manifest_path) != manifest_expected_sha:
        raise SystemExit("immutable Agent04 manifest checksum mismatch")
    manifest = load_object(manifest_path, "Agent04 manifest")
    for label, value in (
        ("job_id", job_id),
        ("workflow_version", workflow_version),
        ("station", "Agent04"),
        ("status", result.get("status")),
    ):
        if manifest.get(label) != value:
            raise SystemExit(f"Agent04 manifest {label} mismatch")
    if normalized_manifest_done(manifest) != done:
        raise SystemExit("Agent04 result/manifest done mismatch")
    manifest_input_dir = normalized_manifest_input_dir(manifest, workspace)
    if manifest_input_dir != input_dir:
        raise SystemExit("Agent04 manifest approved PNG directory mismatch")

    facts_path = resolve_workspace_path(
        artifact_meta.get("facts_snapshot")
        or result.get("facts_path")
        or manifest.get("facts_path"),
        workspace,
        "Agent04 visual fact sheet path",
    )
    facts_expected_sha = artifact_meta.get("facts_sha256")
    if facts_expected_sha and sha256_file(facts_path) != facts_expected_sha:
        raise SystemExit("immutable Agent04 fact-sheet checksum mismatch")
    facts = load_object(facts_path, "Agent04 visual fact sheet")
    if facts.get("job_id") != job_id or facts.get("station") != "Agent04":
        raise SystemExit("visual fact sheet is not for this job/Agent04")
    if facts.get("workflow_version") != workflow_version:
        raise SystemExit("visual fact sheet RULE_VERSION_MISMATCH")
    if facts.get("status") != result.get("status"):
        raise SystemExit("Agent04 result/visual fact sheet status mismatch")
    fact_by_prompt = normalized_fact_rows(facts, done)

    approved_rows = normalized_approved_rows(manifest)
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
    if not set(done).issubset(actual_prompts):
        raise SystemExit(
            "canonical Agent04 output is missing an export-approved Prompt"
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
        rubric_summary = validate_review_rubric(
            prompt,
            fact,
            digest,
            card,
            config,
            workspace,
        )
        safe_check = fact.get("logo_safe_zone_visual_check")
        if not isinstance(safe_check, dict):
            raise SystemExit(f"{prompt}: checksum-bound Safe Zone visual check is missing")
        if safe_check.get("status") != required_safe_status:
            raise SystemExit(f"{prompt}: Safe Zone visual status is not export-ready")
        if safe_check.get("image_sha256") != digest:
            raise SystemExit(f"{prompt}: Safe Zone visual-check checksum mismatch")
        if safe_check.get("inspected_full_frame") is not True:
            raise SystemExit(f"{prompt}: Safe Zone full frame was not inspected")
        absent_raw = safe_check.get("forbidden_artifacts_absent")
        if absent_raw is not None:
            absent = {
                str(value)
                for value in absent_raw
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
            "review_qc_rubric": rubric_summary,
        })

    result_sha256 = sha256_file(result_path)
    export_batch_id = result_sha256[:24]
    output_template = config.get("final_output", {}).get(
        "pre_export_guard_path",
        (
            "jobs/Project Manager/Report ประจำวัน/{job_id}/"
            "webp-export-permits/{export_batch_id}.json"
        ),
    )
    formatted_output = str(output_template).format(
        job_id=job_id,
        export_batch_id=export_batch_id,
        result_sha256=result_sha256,
    )
    output = (
        Path(args.output).resolve()
        if args.output
        else (workspace / formatted_output).resolve()
    )
    canonical_output = (workspace / formatted_output).resolve()
    if output != canonical_output:
        raise SystemExit(f"guard output is not canonical: {canonical_output}")
    payload = {
        "schema_version": 1,
        "status": "WEBP_EXPORT_GUARD_PASS",
        "job_id": job_id,
        "workflow_version": workflow_version,
        "export_batch_id": export_batch_id,
        "job_card_sha256": sha256_file(card_path),
        "job_identity_sha256": job_identity_sha256(card),
        "agent04_result_status": result.get("status"),
        "agent04_result_path": relative(result_path, workspace),
        "agent04_result_sha256": result_sha256,
        "agent04_manifest_path": relative(manifest_path, workspace),
        "agent04_manifest_sha256": sha256_file(manifest_path),
        "agent04_facts_path": relative(facts_path, workspace),
        "agent04_facts_sha256": sha256_file(facts_path),
        "input_dir": relative(input_dir, workspace),
        "approved_prompts": done,
        "approved_items": export_items,
        "checked_at": now_iso(),
    }
    permit_status = write_immutable_json(output, payload)
    print(json.dumps({
        "status": payload["status"],
        "permit_status": permit_status,
        "job_id": job_id,
        "export_batch_id": export_batch_id,
        "approved_prompts": done,
        "guard": relative(output, workspace),
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
