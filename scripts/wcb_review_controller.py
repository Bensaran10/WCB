#!/usr/bin/env python3
"""Prepare and collect deterministic WCB review producer-lane work."""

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

from PIL import Image

from wcb_repair_brief import RepairBriefError, normalize_repair_row
from wcb_repair_subset import active_prompts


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


def relative(path: Path, workspace: Path) -> str:
    return str(path.resolve().relative_to(workspace))


def resolve_workspace_file(raw: str, workspace: Path, label: str) -> Path:
    path = Path(raw)
    resolved = path.resolve() if path.is_absolute() else (workspace / path).resolve()
    try:
        resolved.relative_to(workspace)
    except ValueError as exc:
        raise ValueError(f"{label} is outside workspace: {resolved}") from exc
    if not resolved.is_file():
        raise ValueError(f"{label} is missing: {resolved}")
    return resolved


def validate_inputs(
    card: dict[str, Any],
    contract: dict[str, Any],
    config: dict[str, Any],
) -> tuple[str, list[str], list[str]]:
    job_id = str(card.get("job_id") or "")
    if not job_id or contract.get("job_id") != job_id:
        raise ValueError("job-card/contract job_id mismatch")
    if card.get("job_type") not in {"review", "article_image"}:
        raise ValueError("review controller is allowed only for review/article_image")
    workflow_version = str(card.get("workflow_version") or "")
    if (
        contract.get("workflow_version") != workflow_version
        or config.get("workflow_version") != workflow_version
    ):
        raise ValueError("RULE_VERSION_MISMATCH")
    if contract.get("status") != "PASS":
        raise ValueError("contract status must be PASS")
    expected_hash = contract.get("contract_sha256")
    identity = {
        key: value
        for key, value in contract.items()
        if key not in {"contract_sha256", "created_at", "status"}
    }
    if expected_hash != sha256_json(identity):
        raise ValueError("contract checksum mismatch")
    required = contract.get("required_set")
    if not isinstance(required, list) or required != card.get("required_set"):
        raise ValueError("contract required_set mismatch")
    lanes = config.get("review_efficiency", {}).get("registered_lanes")
    if not isinstance(lanes, list) or not lanes:
        raise ValueError("registered review lanes missing")
    owners = contract.get("owner_by_prompt")
    if not isinstance(owners, dict) or set(owners) != set(required):
        raise ValueError("contract owner coverage mismatch")
    if any(owner not in lanes for owner in owners.values()):
        raise ValueError("contract contains unregistered owner lane")
    return job_id, required, lanes


def load_delta_manifest(repair_subset: dict[str, Any], workspace: Path) -> dict[str, Any]:
    manifest_raw = str(repair_subset.get("manifest_path") or "")
    if not manifest_raw:
        raise ValueError("active repair subset manifest_path is missing")
    manifest_path = Path(manifest_raw)
    if not manifest_path.is_absolute():
        manifest_path = workspace / manifest_path
    manifest = load_json(manifest_path.resolve())
    if manifest.get("active_prompt_subset_sha256") != repair_subset.get("subset_sha256"):
        raise ValueError("delta-run-manifest subset checksum mismatch")
    return manifest


def stage_contract_file(
    workspace: Path,
    source_raw: str,
    expected_sha: str,
    target: Path,
) -> dict[str, Any]:
    source = resolve_workspace_file(source_raw, workspace, str(source_raw))
    actual_sha = sha256_file(source)
    if actual_sha != expected_sha:
        raise ValueError(f"source checksum changed: {source_raw}")
    atomic_copy(source, target)
    if sha256_file(target) != expected_sha:
        raise ValueError(f"staged checksum mismatch: {target}")
    return {
        "source": relative(source, workspace),
        "staged": relative(target, workspace),
        "sha256": expected_sha,
    }


def prepare(
    workspace: Path,
    config: dict[str, Any],
    card: dict[str, Any],
    contract: dict[str, Any],
) -> dict[str, Any]:
    job_id, required, lanes = validate_inputs(card, contract, config)
    processing_set, repair_subset = active_prompts(card, workspace)
    repair_subset_sha = (
        str(repair_subset["subset_sha256"])
        if repair_subset is not None
        else None
    )
    lane_root = workspace / "jobs/Image Producer/input" / job_id
    if repair_subset_sha:
        lane_root = lane_root / "repairs" / repair_subset_sha / "lanes"
    else:
        lane_root = lane_root / "lanes"
    report_dir = workspace / "jobs/Image Producer/Report" / job_id
    delta_manifest = load_delta_manifest(repair_subset, workspace) if repair_subset else None
    repair_briefs = (
        delta_manifest.get("repair_briefs", {})
        if isinstance(delta_manifest, dict)
        else {}
    )
    repair_policy = config.get("repair_delta_brief_policy", {})
    expected_prompt_dirs = {
        lane: {
            prompt
            for prompt in processing_set
            if contract["owner_by_prompt"][prompt] == lane
        }
        for lane in lanes
    }
    stale: list[str] = []
    for lane in lanes:
        lane_dir = lane_root / lane
        if not lane_dir.exists():
            continue
        for child in lane_dir.iterdir():
            if child.name == "lane-packet.json":
                continue
            if child.is_dir() and child.name in expected_prompt_dirs[lane]:
                continue
            stale.append(relative(child, workspace))
    if stale:
        raise ValueError(f"STALE_LANE_PACKET_BLOCKED: {stale}")

    lane_packets: dict[str, str] = {}
    dispatches: list[dict[str, Any]] = []
    registry = config.get("registered_station_tasks", {})
    for lane in lanes:
        assigned = [
            prompt
            for prompt in processing_set
            if contract["owner_by_prompt"][prompt] == lane
        ]
        if not assigned:
            continue
        packet_items: dict[str, Any] = {}
        lane_dir = lane_root / lane
        for prompt in assigned:
            item = contract["items"][prompt]
            prompt_dir = lane_dir / prompt
            staged_prompt = stage_contract_file(
                workspace,
                item["prompt_path"],
                item["prompt_sha256"],
                prompt_dir / "prompt.md",
            )
            staged_notes = stage_contract_file(
                workspace,
                item["notes_path"],
                item["notes_sha256"],
                prompt_dir / "notes.md",
            )
            staged_assets = []
            for index, asset in enumerate(item.get("assets", []), 1):
                source_name = Path(asset["path"]).name
                staged_assets.append(stage_contract_file(
                    workspace,
                    asset["path"],
                    asset["sha256"],
                    prompt_dir / "assets" / f"{index:03d}-{source_name}",
                ))
            staged_references = []
            for index, reference in enumerate(item.get("references", []), 1):
                source_name = Path(reference["path"]).name
                staged_references.append(stage_contract_file(
                    workspace,
                    reference["path"],
                    reference["sha256"],
                    prompt_dir / "references" / f"{index:03d}-{source_name}",
                ))
            repair_input = None
            if repair_subset is not None:
                repair_item = repair_subset["items"][prompt]
                rejected_source = Path(
                    str(repair_item["rejected_image_path"])
                )
                rejected_name = rejected_source.name or f"{prompt}.png"
                repair_input = stage_contract_file(
                    workspace,
                    str(repair_item["rejected_image_path"]),
                    str(repair_item["rejected_image_sha256"]),
                    prompt_dir / "repair" / f"rejected-{rejected_name}",
                )
                repair_brief = repair_briefs.get(prompt)
                if not isinstance(repair_brief, dict):
                    repair_brief = {}
                if repair_policy.get(
                    "defect_specific_required_for_agent02_delta",
                    False,
                ):
                    try:
                        repair_brief = normalize_repair_row(
                            repair_brief,
                            prompt=prompt,
                            expected_image_path=str(
                                repair_item["rejected_image_path"]
                            ),
                            expected_image_sha256=str(
                                repair_item["rejected_image_sha256"]
                            ),
                            workspace=workspace,
                        )
                    except RepairBriefError as exc:
                        raise ValueError(
                            f"{prompt}: "
                            f"DEFECT_SPECIFIC_REPAIR_BRIEF_REQUIRED: {exc}"
                        ) from exc
                delta_brief = str(repair_brief.get("delta_brief") or "").strip()
                repair_input = {
                    **repair_input,
                    "repair_round": repair_item["repair_round"],
                    "repair_brief": delta_brief,
                    "defects": repair_brief.get("defects", []),
                    "preserve_passed_elements": repair_brief.get(
                        "preserve_passed_elements",
                        [],
                    ),
                    "repair_scope": repair_brief.get("repair_scope"),
                    "source_result_repair_brief": repair_brief,
                }
            broker_identity = dict(item.get("broker_identity", {}))
            broker_source = str(broker_identity.get("asset_path") or "")
            broker_staged = next(
                (
                    asset
                    for asset in staged_assets
                    if asset.get("source") == broker_source
                ),
                None,
            )
            if not broker_staged:
                raise ValueError(
                    f"{prompt}: staged broker identity asset is missing"
                )
            packet_items[prompt] = {
                "prompt": prompt,
                "family": item["family"],
                "locked_filename": item["locked_filename"],
                "final_webp_filename": item["final_webp_filename"],
                "visible_text": item["visible_text"],
                "on_image_language": item["on_image_language"],
                "cover_alt": item["cover_alt"],
                "cover_caption": item["cover_caption"],
                "pii": item["pii"],
                "logo_safe_zone": item["logo_safe_zone"],
                "repair_round": (
                    repair_subset["items"][prompt]["repair_round"]
                    if repair_subset is not None
                    else 0
                ),
                "repair_input": repair_input,
                "prompt_file": staged_prompt,
                "notes_file": staged_notes,
                "assets": staged_assets,
                "references": staged_references,
                "reference_capacity": item.get("reference_capacity"),
                "reference_role": item.get("reference_role"),
                "reference_quality_target": item.get("reference_quality_target"),
                "reference_status": item.get("reference_status"),
                "reference_safe_zone_compatibility": item.get(
                    "reference_safe_zone_compatibility"
                ),
                "reference_composition_adjustment": item.get(
                    "reference_composition_adjustment"
                ),
                "reference_contract": item.get("reference_contract"),
                "reference_contract_sha256": item.get(
                    "reference_contract_sha256"
                ),
                "imagegen_reference_instruction": item.get(
                    "imagegen_reference_instruction"
                ),
                "broker_identity": {
                    **broker_identity,
                    "staged_asset": broker_staged,
                },
                "broker_identity_instruction": item.get(
                    "broker_identity_instruction"
                ),
                "imagegen_contract": {
                    "generation_tool": "imagegen",
                    "calls": 1,
                    "returned_images": 1,
                    "standalone_full_frame": True,
                    "variants": False,
                    "previews": False,
                    "contact_sheet": False,
                    "other_composition_tools_allowed": False,
                    "exact_source_instruction": item["imagegen_exact_source_instruction"],
                    "exact_reference_instruction": item[
                        "imagegen_reference_instruction"
                    ],
                    "exact_broker_identity_instruction": item[
                        "broker_identity_instruction"
                    ],
                    "required_attached_asset_sha256s": [
                        asset["sha256"] for asset in staged_assets
                    ],
                    "required_attached_reference_sha256s": [
                        reference["sha256"] for reference in staged_references
                    ],
                    "required_attached_broker_logo_sha256": broker_staged[
                        "sha256"
                    ],
                    "required_attached_rejected_image_sha256": (
                        repair_input["sha256"] if repair_input else None
                    ),
                    "defect_specific_repair_brief": (
                        repair_input.get("repair_brief") if repair_input else None
                    ),
                    "repair_defects": (
                        repair_input.get("defects") if repair_input else []
                    ),
                    "preserve_passed_elements": (
                        repair_input.get("preserve_passed_elements")
                        if repair_input
                        else []
                    ),
                },
            }
        packet = {
            "schema_version": 1,
            "workflow_version": contract["workflow_version"],
            "job_id": job_id,
            "lane": lane,
            "contract_sha256": contract["contract_sha256"],
            "assigned_prompts": assigned,
            "run_mode": "DELTA_RUN" if repair_subset else "NORMAL_RUN",
            "repair_subset_sha256": repair_subset_sha,
            "items": packet_items,
        }
        packet_path = lane_dir / "lane-packet.json"
        packet["packet_sha256"] = sha256_json(packet)
        atomic_json(packet_path, packet)
        lane_packets[lane] = relative(packet_path, workspace)
        dispatches.append({
            "station": lane,
            "thread_id": registry.get(lane, {}).get("thread_id"),
            "packet": relative(packet_path, workspace),
            "assigned_prompts": assigned,
        })

    manifest = {
        "schema_version": 1,
        "workflow_version": contract["workflow_version"],
        "job_id": job_id,
        "status": "READY_TO_DISPATCH",
        "created_at": now_iso(),
        "contract_sha256": contract["contract_sha256"],
        "required_set": required,
        "processing_set": processing_set,
        "run_mode": "DELTA_RUN" if repair_subset else "NORMAL_RUN",
        "repair_subset_sha256": repair_subset_sha,
        "owner_by_prompt": contract["owner_by_prompt"],
        "lane_packets": lane_packets,
        "dispatches": dispatches,
        "dispatch_policy": "parallel_single_wave_once_per_non_empty_lane",
    }
    manifest_path = report_dir / "review-controller-manifest.json"
    atomic_json(manifest_path, manifest)
    return {
        "status": "READY_TO_DISPATCH",
        "job_id": job_id,
        "manifest": relative(manifest_path, workspace),
        "dispatches": dispatches,
    }


def collect(
    workspace: Path,
    config: dict[str, Any],
    card: dict[str, Any],
    contract: dict[str, Any],
    accounting_path: Path,
    prompts: list[str] | None = None,
) -> dict[str, Any]:
    job_id, required, _ = validate_inputs(card, contract, config)
    processing_set, repair_subset = active_prompts(card, workspace)
    selected = list(processing_set) if prompts is None else list(prompts)
    if not selected or len(selected) != len(set(selected)):
        raise ValueError("selected Prompt set must be non-empty and unique")
    if not set(selected).issubset(set(processing_set)):
        raise ValueError("selected Prompt set is outside active processing set")
    streaming = set(selected) != set(processing_set)
    if streaming and config.get("prompt_flow", {}).get(
        "normal_run_producer_collect"
    ) != "PER_PROMPT":
        raise ValueError("PER_PROMPT_STREAMING is not enabled")
    repair_subset_sha = (
        str(repair_subset["subset_sha256"])
        if repair_subset is not None
        else None
    )
    accounting_payload = load_json(accounting_path)
    accounting = accounting_payload.get("generation_accounting", accounting_payload)
    if not isinstance(accounting, dict):
        raise ValueError("generation accounting must be an object")
    if set(accounting) != set(selected):
        raise ValueError("generation accounting coverage mismatch")

    output_dir = workspace / "jobs/Image Producer/output" / job_id
    report_dir = workspace / "jobs/Image Producer/Report" / job_id
    expected_names = {
        contract["items"][prompt]["locked_filename"]
        for prompt in required
    }
    actual_files = {path.name for path in output_dir.iterdir()} if output_dir.exists() else set()
    unexpected = sorted(actual_files - expected_names)
    if unexpected:
        raise ValueError(f"producer output contains unexpected files: {unexpected}")

    exact = {
        "imagegen_calls": 1,
        "returned_images": 1,
        "preview_created": False,
        "alternate_created": False,
        "multi_candidate_canvas": False,
        "single_full_frame": True,
        "generation_tool": "imagegen",
        "other_composition_tools_used": False,
    }
    files: dict[str, Any] = {}
    normalized_accounting: dict[str, Any] = {}
    maximum_repairs = int(
        config.get("quality", {}).get("max_regenerate_rounds", 2)
    )
    repair_quota = (
        card.get("state", {})
        .get("facts", {})
        .get("repair_quota_by_prompt", {})
    )
    if not isinstance(repair_quota, dict):
        repair_quota = {}
    for prompt in selected:
        entry = accounting[prompt]
        if not isinstance(entry, dict):
            raise ValueError(f"{prompt}: accounting entry must be an object")
        for key, required_value in exact.items():
            if type(entry.get(key)) is not type(required_value) or entry.get(key) != required_value:
                raise ValueError(f"{prompt}: {key} must equal {required_value!r}")
        expected_asset_hashes = [
            asset["sha256"] for asset in contract["items"][prompt].get("assets", [])
        ]
        attached_asset_hashes = entry.get("attached_asset_sha256s")
        if attached_asset_hashes != expected_asset_hashes:
            raise ValueError(
                f"{prompt}: attached_asset_sha256s must exactly match packet assets"
            )
        expected_reference_hashes = [
            reference["sha256"]
            for reference in contract["items"][prompt].get("references", [])
        ]
        attached_reference_hashes = entry.get("attached_reference_sha256s", [])
        if attached_reference_hashes != expected_reference_hashes:
            raise ValueError(
                f"{prompt}: attached_reference_sha256s must exactly match packet references"
            )
        expected_broker_sha = str(
            contract["items"][prompt]
            .get("broker_identity", {})
            .get("asset_sha256")
            or ""
        )
        if entry.get("attached_broker_logo_sha256") != expected_broker_sha:
            raise ValueError(
                f"{prompt}: attached_broker_logo_sha256 mismatch"
            )
        if entry.get("reference_contract_sha256") != contract["items"][
            prompt
        ].get("reference_contract_sha256"):
            raise ValueError(
                f"{prompt}: reference_contract_sha256 mismatch"
            )
        expected_rejected_sha = (
            str(repair_subset["items"][prompt]["rejected_image_sha256"])
            if repair_subset is not None
            else None
        )
        if entry.get("attached_rejected_image_sha256") != expected_rejected_sha:
            raise ValueError(
                f"{prompt}: attached_rejected_image_sha256 mismatch"
            )
        if entry.get("owner_lane") != contract["owner_by_prompt"][prompt]:
            raise ValueError(f"{prompt}: owner lane mismatch")
        filename = contract["items"][prompt]["locked_filename"]
        if entry.get("output_file") != filename:
            raise ValueError(f"{prompt}: output filename mismatch")
        raw_round = entry.get(
            "repair_round",
            entry.get("generation_round", 0),
        )
        if isinstance(raw_round, bool) or not isinstance(raw_round, int):
            raise ValueError(f"{prompt}: repair_round must be an integer")
        generation_round = int(raw_round)
        if not 0 <= generation_round <= maximum_repairs:
            raise ValueError(
                f"{prompt}: repair_round must be between 0 and "
                f"{maximum_repairs}"
            )
        entry_run_mode = str(
            entry.get("run_mode")
            or ("DELTA_RUN" if generation_round else "NORMAL_RUN")
        )
        if entry_run_mode == "DELTA_RUN":
            if repair_subset is None:
                raise ValueError(
                    f"{prompt}: DELTA_RUN accounting has no active Prompt subset"
                )
            if entry.get("repair_subset_sha256") != repair_subset_sha:
                raise ValueError(
                    f"{prompt}: repair_subset_sha256 mismatch"
                )
            expected_round = repair_subset["items"][prompt]["repair_round"]
            if generation_round != expected_round:
                raise ValueError(
                    f"{prompt}: repair_round does not match active subset"
                )
            authorized = (
                repair_quota.get(prompt, {})
                .get("repair_rounds_authorized", [])
            )
            if generation_round == 0 or generation_round not in authorized:
                raise ValueError(
                    f"{prompt}: DELTA_RUN repair round {generation_round} "
                    "is not authorized by repair_quota_by_prompt"
                )
        else:
            if repair_subset is not None:
                raise ValueError(
                    f"{prompt}: active repair subset requires DELTA_RUN accounting"
                )
            if generation_round != 0:
                raise ValueError(
                    f"{prompt}: non-delta accounting cannot use repair round "
                    f"{generation_round}"
                )
        path = output_dir / filename
        if not path.is_file():
            raise ValueError(f"{prompt}: generated output missing")
        with Image.open(path) as image:
            if image.format != "PNG":
                raise ValueError(f"{prompt}: output is not PNG")
            dimensions = [image.width, image.height]
        files[prompt] = {
            "path": relative(path, workspace),
            "sha256": sha256_file(path),
            "dimensions": dimensions,
            "owner_lane": contract["owner_by_prompt"][prompt],
            "generation_round": generation_round,
            "reference_set_sha256": contract["items"][prompt].get("reference_set_sha256"),
        }
        normalized_accounting[prompt] = {
            **entry,
            "output_file": filename,
            "run_mode": entry_run_mode,
            "generation_round": generation_round,
            "repair_round": generation_round,
        }

    production_manifest = {
        "schema_version": 2,
        "workflow_version": contract["workflow_version"],
        "job_id": job_id,
        "status": "PASS",
        "created_at": now_iso(),
        "contract_sha256": contract["contract_sha256"],
        "required_set": required,
        "processing_set": selected,
        "run_mode": "DELTA_RUN" if repair_subset else "NORMAL_RUN",
        "repair_subset_sha256": repair_subset_sha,
        "owner_by_prompt": contract["owner_by_prompt"],
        "generation_accounting": normalized_accounting,
        "final_webp_filenames": {
            prompt: contract["items"][prompt]["final_webp_filename"]
            for prompt in selected
        },
        "files": files,
    }
    production_path = (
        report_dir / "production-manifests" / f"{selected[0]}.json"
        if streaming and len(selected) == 1
        else report_dir / "production-manifest.json"
    )
    atomic_json(production_path, production_manifest)
    result = {
        "status": "PASS",
        "job_id": job_id,
        "production_manifest": relative(production_path, workspace),
        "done": selected,
    }
    if streaming:
        result["next_station"] = str(
            config.get("prompt_flow", {}).get(
                "postprocess_station", "POSTPROCESS_SCRIPT"
            )
        )
        result["postprocess_dispatches"] = [
            {
                "prompt": prompt,
                "source": files[prompt]["path"],
                "source_sha256": files[prompt]["sha256"],
                "production_manifest": relative(production_path, workspace),
            }
            for prompt in selected
        ]
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("prepare", "collect"):
        subparser = subparsers.add_parser(command)
        subparser.add_argument("--job-card", required=True)
        subparser.add_argument("--contract", required=True)
        subparser.add_argument("--workspace", default=str(ROOT))
        subparser.add_argument("--config", default=str(DEFAULT_CONFIG))
        if command == "collect":
            subparser.add_argument("--generation-accounting", required=True)
            subparser.add_argument("--prompts")
    args = parser.parse_args()

    workspace = Path(args.workspace).resolve()
    config = load_json(Path(args.config).resolve())
    card = load_json(Path(args.job_card).resolve())
    contract = load_json(Path(args.contract).resolve())
    if args.command == "prepare":
        result = prepare(workspace, config, card, contract)
    else:
        result = collect(
            workspace,
            config,
            card,
            contract,
            Path(args.generation_accounting).resolve(),
            (
                [item.strip() for item in args.prompts.split(",") if item.strip()]
                if args.prompts
                else None
            ),
        )
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
