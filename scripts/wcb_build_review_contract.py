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

    lanes = config.get("review_efficiency", {}).get("registered_lanes", [])
    if not isinstance(lanes, list) or not all(isinstance(item, str) for item in lanes):
        raise SystemExit("invalid review_efficiency.registered_lanes")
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
            asset_rows.append({"path": asset_relative, "sha256": sha256_file(asset)})
        if asset_rows:
            if normalize_space(fidelity_instruction) not in normalize_space(prompt_text):
                raise SystemExit(
                    f"{prompt}: prompt missing exact imagegen source-fidelity instruction"
                )
        raw_references = maps["reference_paths_by_prompt"][prompt]
        if not isinstance(raw_references, list):
            raise SystemExit(f"{prompt}: reference_paths must be an array")
        reference_status = str(maps["reference_status_by_prompt"][prompt] or "").strip()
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
            if not reference_role:
                raise SystemExit(f"{prompt}: reference role is required")
            if not reference_quality_target:
                raise SystemExit(f"{prompt}: reference quality target is required")
        elif reference_status.upper() not in {"NO_FIT", "NOT_SELECTED", "NONE"}:
            raise SystemExit(
                f"{prompt}: empty reference_paths requires reference_status=NO_FIT"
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
