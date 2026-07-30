#!/usr/bin/env python3
"""Build one deterministic evidence packet for WCB review Language/Image QC."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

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


def atomic_png(image: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".png", dir=path.parent)
    os.close(fd)
    try:
        image.save(temporary, "PNG")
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


def compact_language_translation_rubric(
    config: dict[str, Any],
) -> dict[str, Any] | None:
    rubric = config.get("language_translation_qc_rubric")
    if not isinstance(rubric, dict) or rubric.get("enabled") is not True:
        return None
    reference = rubric.get("source_reference", {})
    return {
        "enabled": True,
        "mode": rubric.get("mode"),
        "rubric_version": rubric.get("rubric_version"),
        "source_reference_sha256": (
            reference.get("sha256") if isinstance(reference, dict) else None
        ),
        "applies_when": rubric.get("applies_when", {}),
        "total_max": rubric.get("total_max"),
        "pass_score": rubric.get("pass_score"),
        "score_enforcement": rubric.get("score_enforcement"),
        "below_pass_score_recommended_status": rubric.get(
            "below_pass_score_recommended_status"
        ),
        "hard_gates_affect_status": rubric.get("hard_gates_affect_status"),
        "dimensions": rubric.get("dimensions", {}),
        "hard_gates": rubric.get("hard_gates", []),
        "required_fact_fields": rubric.get("required_fact_fields", []),
        "status_mapping": rubric.get("status_mapping", {}),
        "routine_rule": (
            "use this compact rubric; do not reread the source reference "
            "during routine QC"
        ),
    }


def relative(path: Path, workspace: Path) -> str:
    return str(path.resolve().relative_to(workspace))


def require_manifest(
    path: Path,
    job_id: str,
    workflow_version: str,
    station: str,
) -> dict[str, Any]:
    payload = load_json(path)
    if payload.get("job_id") != job_id:
        raise ValueError(f"{station} manifest job_id mismatch")
    if payload.get("workflow_version") != workflow_version:
        raise ValueError(f"{station} manifest RULE_VERSION_MISMATCH")
    return payload


def rows_by_prompt(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    rows = payload.get("files")
    if isinstance(rows, dict):
        return {
            str(prompt): value
            for prompt, value in rows.items()
            if isinstance(value, dict)
        }
    if isinstance(rows, list):
        return {
            str(row.get("prompt")): row
            for row in rows
            if isinstance(row, dict) and row.get("prompt")
        }
    return {}


def clamp_bbox(raw: Any, width: int, height: int) -> tuple[int, int, int, int]:
    if (
        isinstance(raw, list)
        and len(raw) == 4
        and all(isinstance(item, (int, float)) for item in raw)
    ):
        left, top, right, bottom = [int(item) for item in raw]
        left = max(0, min(width - 1, left))
        top = max(0, min(height - 1, top))
        right = max(left + 1, min(width, right))
        bottom = max(top + 1, min(height, bottom))
        return left, top, right, bottom
    return 0, 0, width, height


def safe_zone_metrics(image: Image.Image, logo_bbox: tuple[int, int, int, int]) -> dict[str, Any]:
    """Measure the clear-space ring around the logo, excluding logo pixels."""
    left, top, right, bottom = logo_bbox
    sample_bbox = (
        max(0, left - 16),
        max(0, top - 19),
        min(image.width, right + 16),
        min(image.height, bottom + 20),
    )
    grayscale = image.convert("L")
    pixels = grayscale.load()
    samples: list[int] = []
    edge_differences: list[int] = []

    def outside_logo(x: int, y: int) -> bool:
        return not (left <= x < right and top <= y < bottom)

    for y in range(sample_bbox[1], sample_bbox[3]):
        for x in range(sample_bbox[0], sample_bbox[2]):
            if not outside_logo(x, y):
                continue
            value = int(pixels[x, y])
            samples.append(value)
            if x + 1 < sample_bbox[2] and outside_logo(x + 1, y):
                edge_differences.append(abs(value - int(pixels[x + 1, y])))
            if y + 1 < sample_bbox[3] and outside_logo(x, y + 1):
                edge_differences.append(abs(value - int(pixels[x, y + 1])))
    mean = sum(samples) / len(samples) if samples else 0.0
    variance = (
        sum((value - mean) ** 2 for value in samples) / len(samples)
        if samples
        else 0.0
    )
    edge_density = round(
        sum(edge_differences) / len(edge_differences)
        if edge_differences
        else 0.0,
        3,
    )
    warnings = []
    if variance > 2500:
        warnings.append("SAFE_ZONE_HIGH_VISUAL_VARIANCE")
    if edge_density > 22:
        warnings.append("SAFE_ZONE_HIGH_EDGE_DENSITY")
    return {
        "authority": "WARNING_ONLY",
        "logo_bbox_excluded": list(logo_bbox),
        "sample_bbox": list(sample_bbox),
        "luminance_variance": round(variance, 3),
        "edge_density": edge_density,
        "warnings": warnings,
    }


def create_contact_sheet(
    images: list[tuple[str, Image.Image]],
    output: Path,
    columns: int,
) -> None:
    thumb_width, thumb_height = 512, 288
    label_height = 28
    rows = (len(images) + columns - 1) // columns
    sheet = Image.new("RGB", (thumb_width * columns, (thumb_height + label_height) * rows), "white")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default()
    for index, (prompt, source) in enumerate(images):
        row, column = divmod(index, columns)
        x = column * thumb_width
        y = row * (thumb_height + label_height)
        thumb = source.convert("RGB").resize((thumb_width, thumb_height), Image.Resampling.LANCZOS)
        sheet.paste(thumb, (x, y + label_height))
        draw.text((x + 8, y + 7), prompt, fill="black", font=font)
    atomic_png(sheet, output)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-card", required=True)
    parser.add_argument("--contract", required=True)
    parser.add_argument("--workspace", default=str(ROOT))
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--image-dir")
    parser.add_argument("--production-manifest")
    parser.add_argument("--resize-manifest")
    parser.add_argument("--logo-manifest")
    parser.add_argument("--ocr-json")
    parser.add_argument("--output")
    parser.add_argument("--all-prompts", action="store_true")
    args = parser.parse_args()

    workspace = Path(args.workspace).resolve()
    config = load_json(Path(args.config).resolve())
    card = load_json(Path(args.job_card).resolve())
    contract = load_json(Path(args.contract).resolve())
    job_id = str(card.get("job_id") or "")
    workflow_version = str(card.get("workflow_version") or "")
    if (
        not job_id
        or contract.get("job_id") != job_id
        or contract.get("workflow_version") != workflow_version
        or config.get("workflow_version") != workflow_version
    ):
        raise SystemExit("job/contract/config RULE_VERSION_MISMATCH")
    if card.get("job_type") not in {"review", "article_image"}:
        raise SystemExit("review QC packet is allowed only for review/article_image")

    required = contract.get("required_set", [])
    if required != card.get("required_set"):
        raise SystemExit("contract required_set mismatch")
    if args.all_prompts:
        processing_set, repair_subset = list(required), None
    else:
        processing_set, repair_subset = active_prompts(card, workspace)
    prompt_level_blocked: list[str] = []
    prompt_level_partial = repair_subset is not None
    repair_subset_sha = (
        str(repair_subset["subset_sha256"])
        if repair_subset is not None
        else None
    )

    image_dir = (
        Path(args.image_dir).resolve()
        if args.image_dir
        else workspace / "jobs/Logo Placer/output" / job_id
    )
    expected_image_dir = (workspace / "jobs/Logo Placer/output" / job_id).resolve()
    if image_dir != expected_image_dir:
        raise SystemExit(f"image-dir must be exact job path: {expected_image_dir}")
    production_path = (
        Path(args.production_manifest).resolve()
        if args.production_manifest
        else workspace / "jobs/Image Producer/Report" / job_id / "production-manifest.json"
    )
    resize_path = (
        Path(args.resize_manifest).resolve()
        if args.resize_manifest
        else workspace / "jobs/Resize Script/output" / job_id / "resize-reframe-manifest.json"
    )
    logo_path = (
        Path(args.logo_manifest).resolve()
        if args.logo_manifest
        else image_dir / "logo-placement-manifest.json"
    )
    production = require_manifest(production_path, job_id, workflow_version, "Agent02")
    resize = require_manifest(resize_path, job_id, workflow_version, "RESIZE_SCRIPT")
    logo = require_manifest(logo_path, job_id, workflow_version, "LOGO_SCRIPT")
    if repair_subset is not None:
        for label, manifest in (
            ("production", production),
            ("resize", resize),
            ("logo", logo),
        ):
            if manifest.get("repair_subset_sha256") != repair_subset_sha:
                raise SystemExit(
                    f"{label} manifest repair subset checksum mismatch"
                )
    production_rows = rows_by_prompt(production)
    accounting_rows = production.get("generation_accounting", {})
    if not isinstance(accounting_rows, dict):
        raise SystemExit("Agent02 generation accounting missing")
    resize_rows = rows_by_prompt(resize)
    logo_rows = rows_by_prompt(logo)

    ocr = load_json(Path(args.ocr_json).resolve()) if args.ocr_json else {}
    ocr_prompts = ocr.get("prompts", {}) if isinstance(ocr.get("prompts", {}), dict) else {}
    report_dir = workspace / "jobs/Image Producer/Report" / job_id
    crop_dir = report_dir / "review-qc-crops"
    safe_zone_crop_dir = report_dir / "review-safe-zone-crops"
    contact_sheet_path = report_dir / "review-contact-sheet.png"
    output_path = (
        Path(args.output).resolve()
        if args.output
        else report_dir / "review-qc-packet.json"
    )
    if output_path.parent != report_dir.resolve():
        raise SystemExit(f"output must be under {report_dir}")

    logo_cfg = config.get("logo", {}).get("families", {}).get("Family B", {})
    safe_bbox = (
        int(logo_cfg.get("x", 0)),
        int(logo_cfg.get("y", 0)),
        int(logo_cfg.get("x", 0)) + int(logo_cfg.get("width", 0)),
        int(logo_cfg.get("y", 0)) + int(logo_cfg.get("height", 0)),
    )
    zoom_scale = int(config.get("review_pre_qc", {}).get("zoom_scale", 2))
    packet_items: dict[str, Any] = {}
    contact_images: list[tuple[str, Image.Image]] = []
    warnings: list[str] = []
    safe_zone_suspects: list[str] = []

    for prompt in processing_set:
        filename = contract["items"][prompt]["locked_filename"]
        image_path = image_dir / filename
        if not image_path.is_file():
            raise SystemExit(f"{prompt}: logo output missing")
        with Image.open(image_path) as opened:
            if opened.format != "PNG":
                raise SystemExit(f"{prompt}: logo output is not PNG")
            image = opened.convert("RGB")
        dimensions = [image.width, image.height]
        contact_images.append((prompt, image.copy()))
        safe = safe_zone_metrics(image, clamp_bbox(list(safe_bbox), image.width, image.height))
        warnings.extend(f"{prompt}:{warning}" for warning in safe["warnings"])
        if safe["warnings"]:
            safe_zone_suspects.append(prompt)
        safe_zone_crop = image.crop(tuple(safe["sample_bbox"]))
        if zoom_scale > 1:
            safe_zone_crop = safe_zone_crop.resize(
                (
                    safe_zone_crop.width * zoom_scale,
                    safe_zone_crop.height * zoom_scale,
                ),
                Image.Resampling.LANCZOS,
            )
        safe_zone_crop_path = safe_zone_crop_dir / f"{prompt}-safe-zone.png"
        atomic_png(safe_zone_crop, safe_zone_crop_path)

        safe_spec = contract["items"][prompt].get("logo_safe_zone")
        text_bbox_raw = safe_spec.get("text_bbox") if isinstance(safe_spec, dict) else None
        text_bbox = clamp_bbox(text_bbox_raw, image.width, image.height)
        text_crop = image.crop(text_bbox)
        if zoom_scale > 1:
            text_crop = text_crop.resize(
                (text_crop.width * zoom_scale, text_crop.height * zoom_scale),
                Image.Resampling.LANCZOS,
            )
        crop_path = crop_dir / f"{prompt}-text.png"
        atomic_png(text_crop, crop_path)

        producer_row = production_rows.get(prompt, {})
        accounting_row = accounting_rows.get(prompt, {})
        if not isinstance(accounting_row, dict):
            raise SystemExit(f"{prompt}: generation accounting row missing")
        producer_warnings = accounting_row.get("producer_warnings", [])
        if not isinstance(producer_warnings, list):
            raise SystemExit(f"{prompt}: producer_warnings must be a list")
        resize_row = resize_rows.get(prompt, {})
        logo_row = logo_rows.get(prompt, {})
        required_hashes = {
            "producer_sha256": producer_row.get("sha256"),
            "resized_sha256": resize_row.get("sha256"),
            "logo_output_sha256": logo_row.get("output_sha256"),
        }
        missing_hashes = [key for key, value in required_hashes.items() if not value]
        if missing_hashes:
            raise SystemExit(f"{prompt}: dependency hashes missing: {missing_hashes}")
        actual_sha = sha256_file(image_path)
        if actual_sha != required_hashes["logo_output_sha256"]:
            raise SystemExit(f"{prompt}: logo output checksum mismatch")

        item = contract["items"][prompt]
        dependencies = {
            "workflow_version": workflow_version,
            "prompt_sha256": item["prompt_sha256"],
            "notes_sha256": item["notes_sha256"],
            "brief_sha256": contract["brief_sha256"],
            "style_sha256": contract["style_sha256"],
            "asset_set_sha256": item["asset_set_sha256"],
            "reference_set_sha256": item.get("reference_set_sha256"),
            "reference_contract_sha256": item.get(
                "reference_contract_sha256"
            ),
            "broker_asset_sha256": item.get("broker_identity", {}).get(
                "asset_sha256"
            ),
            "producer_sha256": required_hashes["producer_sha256"],
            "resized_sha256": required_hashes["resized_sha256"],
            "logo_asset_sha256": contract["logo_asset_sha256"],
            "logo_output_sha256": required_hashes["logo_output_sha256"],
        }
        packet_items[prompt] = {
            "image_path": relative(image_path, workspace),
            "final_webp_filename": item["final_webp_filename"],
            "image_sha256": actual_sha,
            "dimensions": dimensions,
            "owner_lane": contract["owner_by_prompt"][prompt],
            "approved_visible_text": item["visible_text"],
            "on_image_language": item["on_image_language"],
            "cover_alt": item["cover_alt"],
            "cover_caption": item["cover_caption"],
            "source_assets": item.get("assets", []),
            "source_references": item.get("references", []),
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
            "broker_identity": item.get("broker_identity"),
            "imagegen_exact_source_instruction": item.get(
                "imagegen_exact_source_instruction"
            ),
            "producer_warnings": producer_warnings,
            "pii": item["pii"],
            "text_crop": relative(crop_path, workspace),
            "text_crop_bbox": list(text_bbox),
            "safe_zone": safe,
            "safe_zone_crop": relative(safe_zone_crop_path, workspace),
            "safe_zone_crop_sha256": sha256_file(safe_zone_crop_path),
            "generation_round": int(
                accounting_row.get(
                    "repair_round",
                    accounting_row.get("generation_round", 0),
                )
                or 0
            ),
            "ocr": ocr_prompts.get(prompt, {
                "status": "NOT_RUN",
                "authority": "WARNING_ONLY",
            }),
            "dependencies": dependencies,
        }

    columns = int(config.get("review_pre_qc", {}).get("contact_sheet_columns", 2))
    create_contact_sheet(contact_images, contact_sheet_path, max(1, columns))
    packet = {
        "schema_version": 1,
        "workflow_version": workflow_version,
        "job_id": job_id,
        "job_type": card["job_type"],
        "status": "PASS",
        "created_at": now_iso(),
        "required_set": required,
        "processing_set": processing_set,
        "done": processing_set,
        "blocked": prompt_level_blocked,
        "prompt_level_partial": prompt_level_partial,
        "run_mode": (
            "DELTA_RUN" if repair_subset is not None else "NORMAL_RUN"
        ),
        "repair_subset_sha256": repair_subset_sha,
        "repair_round_by_prompt": (
            {
                prompt: repair_subset["items"][prompt]["repair_round"]
                for prompt in processing_set
            }
            if repair_subset is not None
            else {}
        ),
        "authority": {
            "safe_zone": "WARNING_ONLY",
            "ocr": "WARNING_ONLY",
            "language": "Agent06",
            "final_visual": "Agent04",
        },
        "language_translation_qc_rubric": compact_language_translation_rubric(
            config
        ),
        "contact_sheet": relative(contact_sheet_path, workspace),
        "warnings": warnings,
        "safe_zone_triage": {
            "status": (
                "REVIEW_REQUIRED"
                if safe_zone_suspects
                else "NOT_REQUIRED"
            ),
            "automatic_fail": False,
            "authority": "Agent04",
            "suspect_prompts": safe_zone_suspects,
        },
        "items": packet_items,
    }
    per_prompt_packets: dict[str, dict[str, str]] = {}
    packet_dir = report_dir / "review-qc-packets"
    agent06_input = (
        workspace
        / config.get("station_input_roots", {}).get(
            "Agent06",
            "jobs/Language QC/input",
        )
        / job_id
        / "prompts"
    )
    agent04_input = (
        workspace
        / config.get("station_input_roots", {}).get(
            "Agent04",
            "jobs/QC/input",
        )
        / job_id
        / "prompts"
    )
    for prompt in processing_set:
        prompt_packet = {
            "schema_version": 1,
            "workflow_version": workflow_version,
            "job_id": job_id,
            "job_type": card["job_type"],
            "status": "PASS",
            "created_at": packet["created_at"],
            "prompt": prompt,
            "processing_set": [prompt],
            "run_mode": packet["run_mode"],
            "repair_subset_sha256": repair_subset_sha,
            "repair_round": packet["repair_round_by_prompt"].get(prompt, 0),
            "authority": packet["authority"],
            "language_translation_qc_rubric": packet[
                "language_translation_qc_rubric"
            ],
            "warnings": [
                warning
                for warning in warnings
                if warning.startswith(f"{prompt}:")
            ],
            "safe_zone_triage": {
                "status": (
                    "REVIEW_REQUIRED"
                    if prompt in safe_zone_suspects
                    else "NOT_REQUIRED"
                ),
                "automatic_fail": False,
                "authority": "Agent04",
                "suspect_prompts": (
                    [prompt] if prompt in safe_zone_suspects else []
                ),
            },
            "item": packet_items[prompt],
        }
        prompt_packet["packet_sha256"] = sha256_json(prompt_packet)
        canonical_prompt_packet = packet_dir / f"{prompt}.json"
        staged_prompt_packet = (
            agent06_input / prompt / "review-qc-packet.json"
        )
        staged_agent04_packet = (
            agent04_input / prompt / "review-qc-packet.json"
        )
        atomic_json(canonical_prompt_packet, prompt_packet)
        atomic_json(staged_prompt_packet, prompt_packet)
        atomic_json(staged_agent04_packet, prompt_packet)
        per_prompt_packets[prompt] = {
            "canonical": relative(canonical_prompt_packet, workspace),
            "agent06_staged": relative(staged_prompt_packet, workspace),
            "agent04_staged": relative(staged_agent04_packet, workspace),
            "packet_sha256": prompt_packet["packet_sha256"],
        }
    packet["per_prompt_packets"] = per_prompt_packets
    packet["packet_scope"] = "CONTROLLER_INVENTORY_ONLY"
    atomic_json(output_path, packet)
    print(json.dumps({
        "status": "PASS",
        "job_id": job_id,
        "packet": relative(output_path, workspace),
        "per_prompt_packets": per_prompt_packets,
        "contact_sheet": relative(contact_sheet_path, workspace),
        "warning_count": len(warnings),
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
