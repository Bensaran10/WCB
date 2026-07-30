#!/usr/bin/env python3
"""Build a checksum-bound deterministic generation contract for WCB review jobs."""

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

from PIL import Image

from wcb_brief_lint import lint as lint_brief


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/wcb_factory.json"
PROMPT_RE = re.compile(r"^Prompt([0-9]+)(?:\.png)?$")
REVIEW_JOB_TYPES = {"review", "article_image"}
WEBP_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.webp$")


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
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def raster_metadata(path: Path) -> dict[str, Any]:
    try:
        with Image.open(path) as image:
            width, height = image.size
    except Exception as exc:
        raise ValueError(f"unreadable raster asset: {path}") from exc
    if width <= 0 or height <= 0:
        raise ValueError(f"invalid raster dimensions: {path}")
    return {
        "width": int(width),
        "height": int(height),
        "aspect_ratio": round(width / height, 6),
    }


def sha256_json(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def normalize_prompt(value: str) -> str:
    match = PROMPT_RE.fullmatch(str(value))
    if not match:
        raise ValueError(f"invalid Prompt identifier: {value}")
    return f"Prompt{int(match.group(1))}"


def normalize_required(values: Any) -> list[str]:
    if not isinstance(values, list):
        raise ValueError("job-card required_set must be an array")
    result: list[str] = []
    for value in values:
        prompt = normalize_prompt(str(value))
        if prompt not in result:
            result.append(prompt)
    if not result:
        raise ValueError("job-card required_set must not be empty")
    return sorted(result, key=lambda item: int(item[6:]))


def resolve_file(raw: Any, workspace: Path, label: str) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"{label} is missing")
    path = Path(raw)
    resolved = path.resolve() if path.is_absolute() else (workspace / path).resolve()
    try:
        resolved.relative_to(workspace)
    except ValueError as exc:
        raise ValueError(f"{label} is outside workspace: {resolved}") from exc
    if not resolved.is_file():
        raise ValueError(f"{label} is not a file: {resolved}")
    return resolved


def relative(path: Path, workspace: Path) -> str:
    return str(path.resolve().relative_to(workspace))


def required_map(manifest: dict[str, Any], key: str, prompts: list[str]) -> dict[str, Any]:
    raw = manifest.get(key)
    if not isinstance(raw, dict):
        raise ValueError(f"manifest missing object: {key}")
    normalized = {normalize_prompt(str(k)): value for k, value in raw.items()}
    missing = [prompt for prompt in prompts if prompt not in normalized]
    extra = [prompt for prompt in normalized if prompt not in prompts]
    if missing or extra:
        raise ValueError(f"{key} coverage mismatch: missing={missing}, extra={extra}")
    return normalized


def stable_owner_map(prompts: list[str], lanes: list[str]) -> dict[str, str]:
    if not lanes:
        raise ValueError("review_efficiency.registered_lanes must not be empty")
    base, remainder = divmod(len(prompts), len(lanes))
    owners: dict[str, str] = {}
    cursor = 0
    for index, lane in enumerate(lanes):
        count = base + (1 if index < remainder else 0)
        for prompt in prompts[cursor : cursor + count]:
            owners[prompt] = lane
        cursor += count
    return owners


def optional_map(manifest: dict[str, Any], key: str, prompts: list[str]) -> dict[str, Any]:
    raw = manifest.get(key)
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"manifest {key} must be an object when present")
    normalized = {normalize_prompt(str(k)): value for k, value in raw.items()}
    missing = [prompt for prompt in prompts if prompt not in normalized]
    extra = [prompt for prompt in normalized if prompt not in prompts]
    if missing or extra:
        raise ValueError(f"{key} coverage mismatch: missing={missing}, extra={extra}")
    return normalized


def validate_final_webp_filename(value: Any, prompt: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{prompt}: final WebP filename is missing")
    filename = Path(value.strip()).name
    if filename != value.strip() or not WEBP_RE.fullmatch(filename):
        raise ValueError(f"{prompt}: invalid final WebP filename: {value!r}")
    if filename == f"{prompt}.webp":
        raise ValueError(f"{prompt}: final WebP filename must come from Brief/source, not Prompt-number fallback")
    return filename


def normalize_space(value: str) -> str:
    return " ".join(value.split())


def resolved_language(card: dict[str, Any]) -> str:
    facts = card.get("state", {}).get("facts", {})
    return str(
        card.get("resolved_on_image_language")
        or facts.get("resolved_on_image_language")
        or ""
    ).strip()


def reference_capacity_for_path(
    path: Path,
    workspace: Path,
    config: dict[str, Any],
) -> int | None:
    policy = config.get("review_reference_policy", {})
    library_root = (workspace / str(policy.get("library_root") or "")).resolve()
    try:
        relative_parts = path.resolve().relative_to(library_root).parts
    except ValueError:
        return None
    patterns = policy.get("capacity_folder_patterns", {})
    if not isinstance(patterns, dict):
        return None
    for folder, capacity in patterns.items():
        if str(folder) in relative_parts and isinstance(capacity, int):
            return int(capacity)
    return None


def validated_reference_contract(
    raw: Any,
    prompt: str,
    reference_capacity: int,
    config: dict[str, Any],
    reference_rows: list[dict[str, Any]] | None = None,
    asset_rows: list[dict[str, Any]] | None = None,
    excluded_evidence_sha256s: set[str] | None = None,
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"{prompt}: reference_contract must be an object")
    policy = config.get("review_reference_policy", {})
    required_fields = policy.get("reference_contract_fields", [])
    if not isinstance(required_fields, list) or not required_fields:
        raise ValueError("config review reference contract fields are missing")
    missing = [
        str(field)
        for field in required_fields
        if field not in raw
    ]
    if missing:
        raise ValueError(
            f"{prompt}: reference_contract missing fields: {missing}"
        )
    image_count = raw.get("image_count")
    if (
        isinstance(image_count, bool)
        or not isinstance(image_count, int)
        or image_count != reference_capacity
    ):
        raise ValueError(
            f"{prompt}: reference_contract image_count must equal "
            f"reference capacity {reference_capacity}"
        )
    normalized_regions: list[dict[str, Any]] = []
    regions = raw.get("layout_regions")
    layout_required = (
        "layout_regions" in required_fields
        or policy.get("layout_regions_required") is True
    )
    if layout_required or regions is not None:
        if not isinstance(regions, list) or (
            layout_required and len(regions) < image_count
        ):
            raise ValueError(
                f"{prompt}: reference_contract layout_regions are incomplete"
            )
        region_fields = policy.get("normalized_layout_region_fields") or [
            "role",
            "x",
            "y",
            "width",
            "height",
        ]
        if not isinstance(region_fields, list) or not region_fields:
            raise ValueError("config normalized layout region fields are missing")
        for index, region in enumerate(regions, 1):
            if not isinstance(region, dict):
                raise ValueError(
                    f"{prompt}: layout region {index} must be an object"
                )
            if any(field not in region for field in region_fields):
                raise ValueError(
                    f"{prompt}: layout region {index} fields are incomplete"
                )
            role = str(region.get("role") or "").strip()
            if not role:
                raise ValueError(
                    f"{prompt}: layout region {index} role is missing"
                )
            coordinates: dict[str, float] = {}
            for field in ("x", "y", "width", "height"):
                value = region.get(field)
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError(
                        f"{prompt}: layout region {index} {field} must be numeric"
                    )
                coordinates[field] = float(value)
            if (
                coordinates["x"] < 0
                or coordinates["y"] < 0
                or coordinates["width"] <= 0
                or coordinates["height"] <= 0
                or coordinates["x"] + coordinates["width"] > 1.000001
                or coordinates["y"] + coordinates["height"] > 1.000001
            ):
                raise ValueError(
                    f"{prompt}: layout region {index} must fit normalized canvas"
                )
            normalized_regions.append({"role": role, **coordinates})
    for field in (
        "palette",
        "background",
        "spacing_density",
        "text_zones",
        "broker_identity_region",
        "safe_zone_adaptation",
    ):
        if not str(raw.get(field) or "").strip():
            raise ValueError(
                f"{prompt}: reference_contract {field} is blank"
            )
    for field in (
        "visual_hierarchy",
        "must_match",
        "forbidden_style_drift",
        "reference_nontransferable_content",
        "allowed_adaptations",
    ):
        if field not in required_fields and field not in raw:
            continue
        values = raw.get(field)
        if not isinstance(values, list):
            raise ValueError(
                f"{prompt}: reference_contract {field} must be an array"
            )
        if field != "allowed_adaptations" and not values:
            raise ValueError(
                f"{prompt}: reference_contract {field} must not be empty"
            )
        if any(not str(value).strip() for value in values):
            raise ValueError(
                f"{prompt}: reference_contract {field} contains a blank item"
            )
    required_nontransferable = policy.get(
        "reference_nontransferable_content_required",
        [],
    )
    if required_nontransferable:
        declared_nontransferable = {
            normalize_space(str(value)).casefold()
            for value in raw.get("reference_nontransferable_content", [])
        }
        missing_nontransferable = [
            value
            for value in required_nontransferable
            if normalize_space(str(value)).casefold() not in declared_nontransferable
        ]
        if missing_nontransferable:
            raise ValueError(
                f"{prompt}: reference_nontransferable_content missing required "
                f"items: {missing_nontransferable}"
            )
    if "reference_visual_audit" in required_fields or "reference_visual_audit" in raw:
        audit = raw.get("reference_visual_audit")
        if not isinstance(audit, dict):
            raise ValueError(
                f"{prompt}: reference_contract reference_visual_audit must be an object"
            )
        if str(audit.get("inspected_by") or "").strip() != "Agent01":
            raise ValueError(
                f"{prompt}: reference_visual_audit.inspected_by must be Agent01"
            )
        audit_sha256s = audit.get("reference_sha256s")
        expected_sha256s = [
            str(row.get("sha256") or "")
            for row in (reference_rows or [])
            if isinstance(row, dict)
        ]
        if not isinstance(audit_sha256s, list) or audit_sha256s != expected_sha256s:
            raise ValueError(
                f"{prompt}: reference_visual_audit reference_sha256s must match selected References"
            )
        for field in (
            "layout_summary",
            "card_treatment",
            "typography_hierarchy",
            "palette_background",
            "template_fidelity_decision",
        ):
            if not str(audit.get(field) or "").strip():
                raise ValueError(
                    f"{prompt}: reference_visual_audit {field} is blank"
                )

    page_system = raw.get("reference_page_system")
    if "reference_page_system" in required_fields or page_system is not None:
        if not isinstance(page_system, dict):
            raise ValueError(
                f"{prompt}: reference_contract reference_page_system must be an object"
            )
        if str(page_system.get("inspected_by") or "").strip() != "Agent01":
            raise ValueError(
                f"{prompt}: reference_page_system.inspected_by must be Agent01"
            )
        if page_system.get("controls_page_visuals_only") is not True:
            raise ValueError(
                f"{prompt}: reference_page_system.controls_page_visuals_only must be true"
            )
        page_system_fields = policy.get("reference_page_system_fields") or (
            "style_summary",
            "mood_tone",
            "top_band",
            "bottom_band",
            "background",
            "palette",
            "border_card_treatment",
            "typography_hierarchy",
            "spacing_composition",
            "evidence_image_count",
        )
        if not isinstance(page_system_fields, (list, tuple)) or not page_system_fields:
            raise ValueError("config reference page system fields are missing")
        for field in page_system_fields:
            if not str(page_system.get(field) or "").strip():
                raise ValueError(
                    f"{prompt}: reference_page_system {field} is blank"
                )

    evidence_frame_fit = raw.get("evidence_frame_fit")
    normalized_evidence_frame_fit = evidence_frame_fit
    if "evidence_frame_fit" in required_fields or evidence_frame_fit is not None:
        if not isinstance(evidence_frame_fit, dict):
            raise ValueError(
                f"{prompt}: reference_contract evidence_frame_fit must be an object"
            )
        if str(evidence_frame_fit.get("inspected_by") or "").strip() != "Agent01":
            raise ValueError(
                f"{prompt}: evidence_frame_fit.inspected_by must be Agent01"
            )
        evidence_present = evidence_frame_fit.get("evidence_present")
        if not isinstance(evidence_present, bool):
            raise ValueError(
                f"{prompt}: evidence_frame_fit.evidence_present must be boolean"
            )
        source_sha256s = evidence_frame_fit.get("source_asset_sha256s")
        if not isinstance(source_sha256s, list):
            raise ValueError(
                f"{prompt}: evidence_frame_fit.source_asset_sha256s must be an array"
            )
        if any(
            not isinstance(value, str)
            or not re.fullmatch(r"[0-9a-f]{64}", value)
            for value in source_sha256s
        ):
            raise ValueError(
                f"{prompt}: evidence_frame_fit.source_asset_sha256s contains "
                "an invalid sha256"
            )
        if len(source_sha256s) != len(set(source_sha256s)):
            raise ValueError(
                f"{prompt}: evidence_frame_fit.source_asset_sha256s contains duplicates"
            )
        if evidence_frame_fit.get("reference_placeholder_reuse_forbidden") is not True:
            raise ValueError(
                f"{prompt}: evidence_frame_fit must forbid Reference placeholder reuse"
            )
        if (
            evidence_frame_fit.get("synthetic_fill_inside_evidence_frame_forbidden")
            is not True
        ):
            raise ValueError(
                f"{prompt}: evidence_frame_fit must forbid synthetic evidence-frame fill"
            )
        if not str(
            evidence_frame_fit.get("frame_adaptation_instruction") or ""
        ).strip():
            raise ValueError(
                f"{prompt}: evidence_frame_fit.frame_adaptation_instruction is blank"
            )

        canonical_evidence_assets: list[dict[str, Any]] = []
        if evidence_present:
            if not source_sha256s:
                raise ValueError(
                    f"{prompt}: evidence_frame_fit requires source evidence sha256s"
                )
            if evidence_frame_fit.get("fit_authority") != "SOURCE_EVIDENCE_ASPECT_RATIO":
                raise ValueError(
                    f"{prompt}: evidence_frame_fit.fit_authority must be "
                    "SOURCE_EVIDENCE_ASPECT_RATIO"
                )
            if (
                evidence_frame_fit.get("fit_mode")
                != "FRAME_HUGS_SOURCE_ASPECT_RATIO_NO_CROP_NO_DISTORTION"
            ):
                raise ValueError(
                    f"{prompt}: evidence_frame_fit.fit_mode must require a "
                    "source-fitted uncropped frame"
                )
            asset_by_sha256 = {
                str(row.get("sha256") or ""): row
                for row in (asset_rows or [])
                if isinstance(row, dict)
            }
            excluded = excluded_evidence_sha256s or set()
            for source_sha256 in source_sha256s:
                if not isinstance(source_sha256, str) or source_sha256 not in asset_by_sha256:
                    raise ValueError(
                        f"{prompt}: evidence_frame_fit source sha256 is not a staged asset"
                    )
                if source_sha256 in excluded:
                    raise ValueError(
                        f"{prompt}: broker identity cannot be declared as source evidence"
                    )
                row = asset_by_sha256[source_sha256]
                for field in ("width", "height", "aspect_ratio"):
                    if field not in row:
                        raise ValueError(
                            f"{prompt}: evidence asset is missing canonical {field}"
                        )
                canonical_evidence_assets.append({
                    "path": row["path"],
                    "sha256": row["sha256"],
                    "width": row["width"],
                    "height": row["height"],
                    "aspect_ratio": row["aspect_ratio"],
                })
        else:
            if source_sha256s:
                raise ValueError(
                    f"{prompt}: no-evidence contract cannot list source evidence sha256s"
                )
            if evidence_frame_fit.get("fit_authority") != "NOT_APPLICABLE_NO_EVIDENCE":
                raise ValueError(
                    f"{prompt}: no-evidence fit_authority must be NOT_APPLICABLE_NO_EVIDENCE"
                )
            if evidence_frame_fit.get("fit_mode") != "NOT_APPLICABLE":
                raise ValueError(
                    f"{prompt}: no-evidence fit_mode must be NOT_APPLICABLE"
                )
        normalized_evidence_frame_fit = {
            **evidence_frame_fit,
            "source_asset_sha256s": source_sha256s,
            "evidence_assets": canonical_evidence_assets,
        }

    normalized = {
        **raw,
        "image_count": image_count,
    }
    if regions is not None:
        normalized["layout_regions"] = normalized_regions
    if isinstance(normalized_evidence_frame_fit, dict):
        normalized["evidence_frame_fit"] = normalized_evidence_frame_fit
    return normalized


def validated_broker_identity(
    raw: Any,
    prompt: str,
    workspace: Path,
    asset_rows: list[dict[str, str]],
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"{prompt}: broker_identity must be an object")
    broker_name = str(raw.get("broker_name") or "").strip()
    placement = str(raw.get("placement") or "").strip()
    prominence = str(raw.get("minimum_prominence") or "").strip()
    if not broker_name or not placement or not prominence:
        raise ValueError(
            f"{prompt}: broker_identity requires broker_name, placement, "
            "and minimum_prominence"
        )
    broker_asset = resolve_file(
        raw.get("asset_path"),
        workspace,
        f"{prompt}.broker_identity.asset_path",
    )
    broker_relative = relative(broker_asset, workspace)
    asset_by_path = {
        str(row["path"]): row
        for row in asset_rows
    }
    if broker_relative not in asset_by_path:
        raise ValueError(
            f"{prompt}: broker logo asset must be in asset_paths_by_prompt"
        )
    return {
        "broker_name": broker_name,
        "asset_path": broker_relative,
        "asset_sha256": asset_by_path[broker_relative]["sha256"],
        "placement": placement,
        "minimum_prominence": prominence,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-card", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--workspace", default=str(ROOT))
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--output")
    args = parser.parse_args()

    workspace = Path(args.workspace).resolve()
    config = load_json(Path(args.config).resolve())
    card = load_json(Path(args.job_card).resolve())
    manifest = load_json(Path(args.manifest).resolve())
    job_id = str(card.get("job_id") or "")
    if not job_id or manifest.get("job_id") != job_id:
        raise SystemExit("job-card/manifest job_id mismatch")
    if card.get("job_type") not in REVIEW_JOB_TYPES:
        raise SystemExit("review contract is allowed only for review/article_image")
    workflow_version = card.get("workflow_version")
    if workflow_version != config.get("workflow_version"):
        raise SystemExit("RULE_VERSION_MISMATCH")

    prompts = normalize_required(card.get("required_set"))
    pass_set = normalize_required(manifest.get("pass_set", prompts))
    if pass_set != prompts:
        raise SystemExit("manifest PASS set must exactly match job-card required_set")

    map_keys = (
        "prompt_paths_by_prompt",
        "notes_paths_by_prompt",
        "asset_paths_by_prompt",
        "reference_paths_by_prompt",
        "reference_capacity_by_prompt",
        "reference_role_by_prompt",
        "reference_quality_target_by_prompt",
        "reference_status_by_prompt",
        "reference_safe_zone_compatibility_by_prompt",
        "reference_composition_adjustment_by_prompt",
        "reference_contract_by_prompt",
        "broker_identity_by_prompt",
        "visible_text_by_prompt",
        "on_image_language_by_prompt",
        "cover_alt_by_prompt",
        "cover_caption_by_prompt",
        "pii_by_prompt",
        "logo_safe_zone_by_prompt",
        "locked_filenames",
        "family_by_prompt",
    )
    maps = {key: required_map(manifest, key, prompts) for key in map_keys}
    final_filenames = optional_map(manifest, "final_webp_filenames", prompts)
    brief = resolve_file(manifest.get("brief_path"), workspace, "brief_path")
    style = resolve_file(manifest.get("style_path"), workspace, "style_path")
    logo_asset = resolve_file(config.get("logo", {}).get("asset"), workspace, "logo.asset")
    resolved_on_image_language = resolved_language(card)
    if not resolved_on_image_language:
        raise SystemExit("TARGET_LANGUAGE_BLOCKED: job card missing resolved_on_image_language")
    brief_lint = lint_brief(brief, card)
    if brief_lint.get("status") != "PASS":
        issue_codes = [
            str(issue.get("code"))
            for issue in brief_lint.get("issues", [])
            if isinstance(issue, dict)
        ]
        raise SystemExit(
            "FINAL_BRIEF_LINT_BLOCKED: " + ",".join(issue_codes or ["UNKNOWN"])
        )
    brief_cover_metadata = brief_lint.get("metadata_by_prompt", {})
    fidelity_instruction = str(
        config.get("asset_fidelity_policy", {}).get("imagegen_exact_source_instruction")
        or ""
    ).strip()
    if not fidelity_instruction:
        raise SystemExit("config missing asset_fidelity_policy.imagegen_exact_source_instruction")
    safe_zone_instruction = str(
        config.get("logo_safe_zone_policy", {}).get("exact_generation_instruction")
        or ""
    ).strip()
    if not safe_zone_instruction:
        raise SystemExit(
            "config missing logo_safe_zone_policy.exact_generation_instruction"
        )
    reference_instruction = str(
        config.get("review_reference_policy", {}).get(
            "imagegen_reference_instruction"
        )
        or ""
    ).strip()
    if not reference_instruction:
        raise SystemExit(
            "config missing review_reference_policy.imagegen_reference_instruction"
        )
    broker_instruction = str(
        config.get("broker_identity_policy", {}).get("imagegen_instruction")
        or ""
    ).strip()
    if not broker_instruction:
        raise SystemExit(
            "config missing broker_identity_policy.imagegen_instruction"
        )

    lanes = config.get("review_efficiency", {}).get("registered_lanes", [])
    if not isinstance(lanes, list) or not all(isinstance(item, str) for item in lanes):
        raise SystemExit("invalid review_efficiency.registered_lanes")
    maximum_prompts = int(
        config.get("review_efficiency", {}).get("max_prompts_per_job", 8)
    )
    if len(prompts) > maximum_prompts:
        raise SystemExit(
            "REVIEW_PROMPT_LIMIT_BLOCKED: "
            f"maximum={maximum_prompts} actual={len(prompts)}"
        )
    owner_by_prompt = stable_owner_map(prompts, lanes)

    items: dict[str, dict[str, Any]] = {}
    for prompt in prompts:
        if maps["family_by_prompt"][prompt] != "Family B":
            raise SystemExit(f"{prompt}: review jobs require Family B")
        locked = maps["locked_filenames"][prompt]
        if locked != f"{prompt}.png":
            raise SystemExit(f"{prompt}: locked filename must be {prompt}.png")
        try:
            final_webp_filename = validate_final_webp_filename(
                final_filenames.get(prompt),
                prompt,
            )
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        pii = maps["pii_by_prompt"][prompt]
        if not isinstance(pii, dict):
            raise SystemExit(f"{prompt}: pii record must be an object")
        raw_secret_types = pii.get("detected_secret_types", pii.get("secret_types", []))
        if not isinstance(raw_secret_types, list):
            raise SystemExit(f"{prompt}: detected_secret_types must be an array")
        detected_secret_types = {
            str(value).strip().casefold()
            for value in raw_secret_types
            if str(value).strip()
        }
        blocked_secret_types = {
            str(value).strip().casefold()
            for value in config.get("pii_policy", {}).get("block_only_secret_types", [])
            if str(value).strip()
        }
        blocked_secrets = sorted(detected_secret_types & blocked_secret_types)
        if blocked_secrets:
            raise SystemExit(
                f"PII_PREFLIGHT_BLOCKED: {prompt} contains secret type(s): "
                + ",".join(blocked_secrets)
            )
        requires_redaction = pii.get("requires_redaction") is True
        redaction_verified = pii.get("redaction_verified") is True
        contains_identifiers = (
            requires_redaction
            or pii.get("contains_pii") is True
            or pii.get("contains_sensitive_identifiers") is True
            or str(pii.get("watch_status") or "").upper() == "WATCH_ONLY"
        )
        pii_watch_status = "WATCH_ONLY" if contains_identifiers else "CLEAR"
        source_asset_action = str(
            pii.get("source_asset_action") or "USE_AS_SUPPLIED"
        ).strip().upper()
        if (
            source_asset_action != "USE_AS_SUPPLIED"
            and pii.get("job_scoped_user_override") is not True
        ):
            raise SystemExit(
                f"{prompt}: PII evidence must use source_asset_action=USE_AS_SUPPLIED "
                "without a job-scoped user override"
            )

        prompt_path = resolve_file(
            maps["prompt_paths_by_prompt"][prompt],
            workspace,
            f"{prompt}.prompt_path",
        )
        prompt_text = prompt_path.read_text(encoding="utf-8-sig")
        safe_zone_record = maps["logo_safe_zone_by_prompt"][prompt]
        if not isinstance(safe_zone_record, dict):
            raise SystemExit(f"{prompt}: logo_safe_zone record must be an object")
        if normalize_space(str(safe_zone_record.get("instruction") or "")) != normalize_space(
            safe_zone_instruction
        ):
            raise SystemExit(
                f"{prompt}: logo_safe_zone manifest must carry the exact configured instruction"
            )
        if normalize_space(safe_zone_instruction) not in normalize_space(prompt_text):
            raise SystemExit(
                f"{prompt}: prompt missing exact logo Safe Zone instruction"
            )
        generation_guard = config.get("logo_safe_zone_policy", {}).get(
            "generation_exclusion"
        )
        if generation_guard:
            if safe_zone_record.get("generation_exclusion") != generation_guard:
                raise SystemExit(
                    f"{prompt}: logo Safe Zone generation exclusion mismatch"
                )
        notes_path = resolve_file(
            maps["notes_paths_by_prompt"][prompt],
            workspace,
            f"{prompt}.notes_path",
        )
        raw_assets = maps["asset_paths_by_prompt"][prompt]
        if not isinstance(raw_assets, list):
            raise SystemExit(f"{prompt}: asset_paths must be an array")
        asset_rows = []
        seen_assets: set[str] = set()
        for index, raw_asset in enumerate(raw_assets, 1):
            asset = resolve_file(raw_asset, workspace, f"{prompt}.asset[{index}]")
            asset_relative = relative(asset, workspace)
            if asset_relative in seen_assets:
                raise SystemExit(f"{prompt}: duplicate asset path {asset_relative}")
            seen_assets.add(asset_relative)
            asset_rows.append({
                "path": asset_relative,
                "sha256": sha256_file(asset),
                **raster_metadata(asset),
            })
        if asset_rows:
            if normalize_space(fidelity_instruction) not in normalize_space(prompt_text):
                raise SystemExit(
                    f"{prompt}: prompt missing exact imagegen source-fidelity instruction"
                )
        raw_references = maps["reference_paths_by_prompt"][prompt]
        if not isinstance(raw_references, list):
            raise SystemExit(f"{prompt}: reference_paths must be an array")
        reference_status = str(maps["reference_status_by_prompt"][prompt] or "").strip()
        reference_safe_zone_compatibility = str(
            maps["reference_safe_zone_compatibility_by_prompt"][prompt]
            or ""
        ).strip().upper()
        reference_composition_adjustment = str(
            maps["reference_composition_adjustment_by_prompt"][prompt]
            or ""
        ).strip()
        if reference_safe_zone_compatibility not in {
            "COMPATIBLE",
            "ADJUST_REQUIRED",
            "NO_FIT",
        }:
            raise SystemExit(
                f"{prompt}: invalid reference Safe Zone compatibility"
            )
        if (
            reference_safe_zone_compatibility == "ADJUST_REQUIRED"
            and not reference_composition_adjustment
        ):
            raise SystemExit(
                f"{prompt}: Reference adjustment is required for Safe Zone"
            )
        if (
            reference_safe_zone_compatibility == "ADJUST_REQUIRED"
            and normalize_space(reference_composition_adjustment)
            not in normalize_space(prompt_text)
        ):
            raise SystemExit(
                f"{prompt}: prompt missing Reference Safe Zone adjustment"
            )
        reference_role = str(maps["reference_role_by_prompt"][prompt] or "").strip()
        reference_quality_target = str(
            maps["reference_quality_target_by_prompt"][prompt] or ""
        ).strip()
        raw_reference_capacity = maps["reference_capacity_by_prompt"][prompt]
        reference_capacity = (
            int(raw_reference_capacity)
            if isinstance(raw_reference_capacity, int)
            and not isinstance(raw_reference_capacity, bool)
            else None
        )
        reference_rows = []
        seen_references: set[str] = set()
        for index, raw_reference in enumerate(raw_references, 1):
            reference = resolve_file(
                raw_reference,
                workspace,
                f"{prompt}.reference[{index}]",
            )
            inferred_capacity = reference_capacity_for_path(reference, workspace, config)
            if inferred_capacity is None:
                raise SystemExit(
                    f"{prompt}: reference must be under configured review reference library"
                )
            if reference_capacity is None or reference_capacity != inferred_capacity:
                raise SystemExit(
                    f"{prompt}: reference capacity must match reference folder capacity"
                )
            reference_relative = relative(reference, workspace)
            if reference_relative in seen_references:
                raise SystemExit(
                    f"{prompt}: duplicate reference path {reference_relative}"
                )
            seen_references.add(reference_relative)
            reference_rows.append({
                "path": reference_relative,
                "sha256": sha256_file(reference),
                "capacity": inferred_capacity,
                "role": reference_role,
                "quality_target": reference_quality_target,
            })
        if reference_rows:
            if reference_safe_zone_compatibility == "NO_FIT":
                raise SystemExit(
                    f"{prompt}: selected Reference cannot have Safe Zone status NO_FIT"
                )
            if not reference_role:
                raise SystemExit(f"{prompt}: reference role is required")
            if not reference_quality_target:
                raise SystemExit(f"{prompt}: reference quality target is required")
            if normalize_space(reference_instruction) not in normalize_space(
                prompt_text
            ):
                raise SystemExit(
                    f"{prompt}: prompt missing exact ImageGen Reference instruction"
                )
        elif reference_status.upper() not in {"NO_FIT", "NOT_SELECTED", "NONE"}:
            raise SystemExit(
                f"{prompt}: empty reference_paths requires reference_status=NO_FIT"
            )
        elif reference_safe_zone_compatibility != "NO_FIT":
            raise SystemExit(
                f"{prompt}: empty Reference requires Safe Zone compatibility NO_FIT"
            )
        if not reference_rows:
            raise SystemExit(
                f"{prompt}: ImageGen-only review requires one attached Reference"
            )
        broker_identity = validated_broker_identity(
            maps["broker_identity_by_prompt"][prompt],
            prompt,
            workspace,
            asset_rows,
        )
        reference_contract = validated_reference_contract(
            maps["reference_contract_by_prompt"][prompt],
            prompt,
            int(reference_capacity),
            config,
            reference_rows,
            asset_rows,
            {broker_identity["asset_sha256"]},
        )
        reference_contract_sha256 = sha256_json(reference_contract)
        if normalize_space(broker_instruction) not in normalize_space(prompt_text):
            raise SystemExit(
                f"{prompt}: prompt missing exact broker identity instruction"
            )
        if str(maps["on_image_language_by_prompt"][prompt]).strip() != resolved_on_image_language:
            raise SystemExit(
                f"{prompt}: on-image language must exactly match resolved_on_image_language"
            )
        cover_alt = str(maps["cover_alt_by_prompt"][prompt] or "").strip()
        cover_caption = str(maps["cover_caption_by_prompt"][prompt] or "").strip()
        if not cover_alt or not cover_caption:
            raise SystemExit(f"{prompt}: per-image Cover_ALT/Cover_Caption are required")
        brief_cover = brief_cover_metadata.get(prompt, {})
        if (
            brief_cover.get("Cover_ALT") != cover_alt
            or brief_cover.get("Cover_Caption") != cover_caption
        ):
            raise SystemExit(
                f"{prompt}: manifest Cover fields must exactly match the Brief image block"
            )

        items[prompt] = {
            "prompt": prompt,
            "owner_lane": owner_by_prompt[prompt],
            "family": "Family B",
            "prompt_path": relative(prompt_path, workspace),
            "prompt_sha256": sha256_file(prompt_path),
            "notes_path": relative(notes_path, workspace),
            "notes_sha256": sha256_file(notes_path),
            "assets": asset_rows,
            "asset_set_sha256": sha256_json(asset_rows),
            "references": reference_rows,
            "reference_set_sha256": sha256_json(reference_rows),
            "reference_capacity": reference_capacity,
            "reference_role": reference_role,
            "reference_quality_target": reference_quality_target,
            "reference_status": reference_status,
            "reference_safe_zone_compatibility": (
                reference_safe_zone_compatibility
            ),
            "reference_composition_adjustment": (
                reference_composition_adjustment
            ),
            "reference_contract": reference_contract,
            "reference_contract_sha256": reference_contract_sha256,
            "imagegen_reference_instruction": reference_instruction,
            "broker_identity": broker_identity,
            "broker_identity_instruction": broker_instruction,
            "visible_text": maps["visible_text_by_prompt"][prompt],
            "on_image_language": resolved_on_image_language,
            "cover_alt": cover_alt,
            "cover_caption": cover_caption,
            "imagegen_exact_source_instruction": fidelity_instruction,
            "pii": {
                **pii,
                "requires_redaction": requires_redaction,
                "redaction_verified": redaction_verified,
                "watch_status": pii.get("watch_status") or pii_watch_status,
                "source_asset_action": source_asset_action,
                "detected_secret_types": sorted(detected_secret_types),
            },
            "logo_safe_zone": safe_zone_record,
            "logo_safe_zone_exact_instruction": safe_zone_instruction,
            "locked_filename": locked,
            "final_webp_filename": final_webp_filename,
        }

    policy = config.get("review_efficiency", {})
    output_template = policy.get(
        "contract_path",
        "jobs/Prompt checker/output/{job_id}/review-generation-contract.json",
    )
    output = (
        Path(args.output).resolve()
        if args.output
        else (workspace / str(output_template).format(job_id=job_id)).resolve()
    )
    expected_parent = (
        workspace / "jobs/Prompt checker/output" / job_id
    ).resolve()
    if output.parent != expected_parent:
        raise SystemExit(f"contract output must be under {expected_parent}")

    contract_core = {
        "schema_version": int(policy.get("contract_schema_version", 1)),
        "workflow_version": workflow_version,
        "job_id": job_id,
        "job_type": card["job_type"],
        "run_group_id": card.get("run_group_id") or job_id,
        "resolved_on_image_language": resolved_on_image_language,
        "brief_lint_status": brief_lint["status"],
        "required_set": prompts,
        "assignment_policy": policy.get("owner_assignment"),
        "owner_by_prompt": owner_by_prompt,
        "brief_path": relative(brief, workspace),
        "brief_sha256": sha256_file(brief),
        "style_path": relative(style, workspace),
        "style_sha256": sha256_file(style),
        "logo_asset": relative(logo_asset, workspace),
        "logo_asset_sha256": sha256_file(logo_asset),
        "review_reference_policy": {
            "library_root": config.get("review_reference_policy", {}).get("library_root"),
            "reference_role": config.get("review_reference_policy", {}).get("reference_role"),
            "quality_target": config.get("review_reference_policy", {}).get("quality_target"),
            "attachment_required_every_imagegen_call": config.get(
                "review_reference_policy", {}
            ).get("attachment_required_every_imagegen_call"),
            "imagegen_reference_instruction": reference_instruction,
        },
        "broker_identity_policy": {
            "asset_required": config.get("broker_identity_policy", {}).get(
                "asset_required"
            ),
            "minimum_prominence_score": config.get(
                "broker_identity_policy", {}
            ).get("minimum_prominence_score"),
            "imagegen_instruction": broker_instruction,
        },
        "items": items,
    }
    contract_sha256 = sha256_json(contract_core)
    if output.is_file():
        existing = load_json(output)
        if existing.get("contract_sha256") == contract_sha256:
            print(json.dumps({
                "status": "ALREADY_DONE",
                "job_id": job_id,
                "contract": relative(output, workspace),
                "owner_by_prompt": owner_by_prompt,
            }, ensure_ascii=False, separators=(",", ":")))
            return 0
    contract = {
        **contract_core,
        "status": "PASS",
        "created_at": now_iso(),
        "contract_sha256": contract_sha256,
    }
    atomic_json(output, contract)
    print(json.dumps({
        "status": "PASS",
        "job_id": job_id,
        "contract": relative(output, workspace),
        "owner_by_prompt": owner_by_prompt,
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
