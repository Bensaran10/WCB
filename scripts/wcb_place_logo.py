#!/usr/bin/env python3
"""Deterministic, job-scoped WCB website-logo placement and handoff."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image

from wcb_repair_subset import active_prompts, remove_stale_prompt_pngs


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/wcb_factory.json"
JOB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
PROMPT_RE = re.compile(r"^Prompt([0-9]+)(?:\.png)?$")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def load_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"JSON object required: {path}")
    return value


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


def atomic_copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=target.suffix, dir=target.parent)
    os.close(fd)
    try:
        shutil.copy2(source, temp_name)
        os.replace(temp_name, target)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_prompt(value: str) -> str:
    match = PROMPT_RE.fullmatch(value)
    if not match:
        raise ValueError(f"invalid Prompt identifier: {value}")
    return f"Prompt{int(match.group(1))}"


def normalize_required(values: list[str]) -> list[str]:
    result: list[str] = []
    for value in values:
        item = normalize_prompt(value)
        if item not in result:
            result.append(item)
    if not result:
        raise ValueError("job-card required_set must not be empty")
    return result


def normalize_family_map(card: dict[str, Any], required_set: list[str], family_override: str | None) -> dict[str, str]:
    if family_override:
        return {item: family_override for item in required_set}
    raw = card.get("family_by_prompt") or {}
    normalized: dict[str, str] = {}
    for key, value in raw.items():
        normalized[normalize_prompt(key)] = value
    if card.get("family"):
        for item in required_set:
            normalized.setdefault(item, card["family"])
    return normalized


def relative(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path.resolve())


def require_exact_path(actual: Path, expected: Path, label: str) -> None:
    if actual.resolve() != expected.resolve():
        raise SystemExit(f"{label} must be the exact job-scoped path: {expected}")


def load_previous_manifest(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    manifest = load_json(path)
    result: dict[str, dict[str, Any]] = {}
    for item in manifest.get("files", []):
        if isinstance(item, dict) and item.get("prompt"):
            result[normalize_prompt(item["prompt"])] = item
    return result


def inspect_png(path: Path, canvas: tuple[int, int]) -> dict[str, Any]:
    item: dict[str, Any] = {"path": str(path), "status": "BLOCKED", "problem": None}
    if not path.exists():
        item["problem"] = "missing"
        return item
    try:
        with Image.open(path) as image:
            item.update(format=image.format, mode=image.mode, dimensions=[image.width, image.height])
            if image.format != "PNG":
                item["problem"] = "not_png"
                return item
            if image.size != canvas:
                item["problem"] = "wrong_size"
                return item
    except Exception as exc:  # noqa: BLE001 - compact blocker for station-result.
        item["problem"] = f"unreadable_png:{type(exc).__name__}"
        return item
    item["status"] = "PASS"
    item["sha256"] = sha256_file(path)
    return item


def composite_logo(source: Path, target: Path, logo_crop: Image.Image, cfg: dict[str, Any]) -> None:
    with Image.open(source) as source_image:
        source_mode = source_image.mode
        canvas = source_image.convert("RGBA")
        resized = logo_crop.resize((cfg["width"], cfg["height"]), Image.Resampling.LANCZOS)
        canvas.alpha_composite(resized, (cfg["x"], cfg["y"]))
        rendered = canvas if "A" in source_mode else canvas.convert("RGB")

        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".png", dir=target.parent)
        os.close(fd)
        try:
            rendered.save(temp_name, "PNG")
            os.replace(temp_name, target)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)


def station_result(
    *,
    status: str,
    job_id: str,
    required_set: list[str],
    done: list[str],
    missing: list[str],
    blocked: list[str],
    manifest_path: Path,
    next_station: str | None,
    workflow_version: str | None,
) -> dict[str, Any]:
    if status == "BLOCKED":
        next_action = "resolve logo-script blockers"
    elif next_station:
        next_action = f"dispatch {next_station}"
    else:
        next_action = "logo placement complete"
    return {
        "schema_version": 1,
        "workflow_version": workflow_version,
        "status": status,
        "job_id": job_id,
        "station": "LOGO_SCRIPT",
        "required_set": required_set,
        "done": done,
        "missing": missing,
        "blocked": blocked,
        "manifest_path": str(manifest_path),
        "next_station": next_station,
        "next_action": next_action,
        "created_at": now_iso(),
        "preflight_result": "PASS" if status == "PASS_READY" else "BLOCKED",
        "facts_path": None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--job-card", required=True)
    parser.add_argument("--workspace", default=str(ROOT))
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--input-dir")
    parser.add_argument("--output-dir")
    parser.add_argument("--next-station", choices=["Agent06", "Agent07", "Agent04", "NONE"])
    parser.add_argument("--family", choices=["Family B"])
    parser.add_argument("--replace-existing", action="store_true")
    args = parser.parse_args()

    if not JOB_ID_RE.fullmatch(args.job_id):
        raise SystemExit("invalid --job-id")

    workspace = Path(args.workspace).resolve()
    config = load_json(Path(args.config))
    card_path = Path(args.job_card).resolve()
    card = load_json(card_path)
    if card.get("job_id") != args.job_id:
        raise SystemExit(f"job-card mismatch: expected {args.job_id}, found {card.get('job_id')}")

    required_set = normalize_required(card.get("required_set", []))
    processing_set_raw, repair_subset = active_prompts(card, workspace)
    processing_set = normalize_required(processing_set_raw)
    input_dir_default = workspace / "jobs/Logo Placer/input" / args.job_id
    input_dir_probe = Path(args.input_dir).resolve() if args.input_dir else input_dir_default
    actual_prompt_names = {
        normalize_prompt(path.name)
        for path in input_dir_probe.glob("*.png")
        if path.is_file() and PROMPT_RE.fullmatch(path.name)
    } if input_dir_probe.exists() else set()
    partial_run = repair_subset is not None
    if actual_prompt_names and actual_prompt_names != set(processing_set):
        raise SystemExit(
            "logo input Prompt set must match active_prompt_subset or required_set: "
            f"actual={sorted(actual_prompt_names)} expected={processing_set}"
        )
    route_blocked_prompts: list[str] = []
    family_map = normalize_family_map(card, required_set, args.family)
    next_station = args.next_station or card.get("logo_next_station") or "NONE"
    input_dir = input_dir_probe
    output_dir = Path(args.output_dir).resolve() if args.output_dir else workspace / "jobs/Logo Placer/output" / args.job_id
    require_exact_path(input_dir, workspace / "jobs/Logo Placer/input" / args.job_id, "input_dir")
    require_exact_path(output_dir, workspace / "jobs/Logo Placer/output" / args.job_id, "output_dir")
    require_exact_path(
        card_path.parent,
        workspace / "jobs/Project Manager/Report ประจำวัน" / args.job_id,
        "job-card parent",
    )
    manifest_path = output_dir / "logo-placement-manifest.json"
    result_path = output_dir / "station-result.json"
    repair_subset_sha = (
        str(repair_subset["subset_sha256"])
        if repair_subset is not None
        else None
    )
    resize_rows: dict[str, dict[str, Any]] = {}
    if repair_subset is not None:
        resize_path = (
            workspace
            / "jobs/Resize Script/output"
            / args.job_id
            / "resize-reframe-manifest.json"
        )
        resize_manifest = load_json(resize_path)
        if resize_manifest.get("repair_subset_sha256") != repair_subset_sha:
            raise SystemExit("resize manifest repair subset checksum mismatch")
        resize_rows = {
            str(row.get("prompt")): row
            for row in resize_manifest.get("files", [])
            if isinstance(row, dict) and row.get("prompt")
        }

    expected_input = {f"{item}.png" for item in processing_set}
    actual_png = {path.name for path in input_dir.glob("*.png")} if input_dir.exists() else set()
    missing = sorted(item[:-4] for item in expected_input - actual_png)
    extra = sorted(actual_png - expected_input)
    blocked: list[str] = []
    if extra:
        blocked.append(f"extra_png:{','.join(extra)}")
    forbidden_candidates = sorted(path.name for path in input_dir.glob("candidate-*") if path.is_file()) if input_dir.exists() else []
    if forbidden_candidates:
        blocked.append(f"forbidden_candidate:{','.join(forbidden_candidates)}")

    logo_cfg = config["logo"]
    canvas = tuple(logo_cfg["canvas"])
    logo_path = workspace / logo_cfg["asset"]
    if not logo_path.exists():
        blocked.append(f"missing_logo_asset:{relative(logo_path, workspace)}")
        logo_sha = None
        logo_bbox = None
        logo_crop = None
    else:
        logo_sha = sha256_file(logo_path)
        with Image.open(logo_path) as logo_source:
            logo = logo_source.convert("RGBA")
            logo_bbox = logo.getchannel("A").getbbox()
            if not logo_bbox:
                blocked.append("logo_alpha_bbox_empty")
                logo_crop = None
            else:
                logo_crop = logo.crop(logo_bbox)

    previous = load_previous_manifest(manifest_path)
    files: list[dict[str, Any]] = []
    done: list[str] = []

    for prompt in processing_set:
        source = input_dir / f"{prompt}.png"
        inspected = inspect_png(source, canvas)
        if inspected["status"] != "PASS":
            if prompt not in missing:
                blocked.append(f"{prompt}:{inspected['problem']}")
            continue
        if repair_subset is not None:
            resize_row = resize_rows.get(prompt, {})
            if resize_row.get("sha256") != inspected["sha256"]:
                blocked.append(f"{prompt}:resize-to-logo_checksum_mismatch")
                continue
        family = family_map.get(prompt)
        if family not in logo_cfg["families"]:
            blocked.append(f"{prompt}:missing_or_invalid_family")
            continue
        if logo_crop is None or logo_sha is None:
            continue

        target = output_dir / f"{prompt}.png"
        placement = logo_cfg["families"][family]
        prior = previous.get(prompt)
        action = "CREATED"
        can_reuse = bool(
            target.exists()
            and prior
            and prior.get("source_sha256") == inspected["sha256"]
            and prior.get("logo_sha256") == logo_sha
            and prior.get("family") == family
            and prior.get("output_sha256") == sha256_file(target)
        )
        if can_reuse:
            action = "ALREADY_DONE"
        elif target.exists() and not prior and not args.replace_existing:
            blocked.append(f"{prompt}:untracked_existing_output")
            continue
        else:
            if target.exists():
                action = "UPDATED_SOURCE_CHANGED"
            composite_logo(source, target, logo_crop, placement)

        output_check = inspect_png(target, canvas)
        if output_check["status"] != "PASS":
            blocked.append(f"{prompt}:output_{output_check['problem']}")
            continue
        entry = {
            "prompt": prompt,
            "family": family,
            "action": action,
            "source": relative(source, workspace),
            "source_sha256": inspected["sha256"],
            "output": relative(target, workspace),
            "output_sha256": output_check["sha256"],
            "dimensions": output_check["dimensions"],
            "mode": output_check["mode"],
            "logo_asset": relative(logo_path, workspace),
            "logo_sha256": logo_sha,
            "logo_alpha_bbox": list(logo_bbox) if logo_bbox else None,
            "placement": placement,
        }
        files.append(entry)
        done.append(prompt)

    complete = not missing and not blocked and sorted(done) == sorted(processing_set)
    staged: list[dict[str, Any]] = []
    removed_staged_pngs: list[Path] = []
    if complete and next_station != "NONE":
        station_root = config["station_input_roots"].get(next_station)
        if not station_root:
            blocked.append(f"invalid_next_station:{next_station}")
            complete = False
        else:
            handoff_dir = workspace / station_root / args.job_id
            if partial_run:
                removed_staged_pngs = remove_stale_prompt_pngs(
                    handoff_dir,
                    set(processing_set),
                )
            for entry in files:
                source = workspace / entry["output"]
                target = handoff_dir / f"{entry['prompt']}.png"
                if not target.exists() or sha256_file(target) != entry["output_sha256"]:
                    atomic_copy(source, target)
                staged_sha = sha256_file(target)
                if staged_sha != entry["output_sha256"]:
                    blocked.append(f"{entry['prompt']}:handoff_checksum_mismatch")
                    complete = False
                    break
                staged.append({
                    "prompt": entry["prompt"],
                    "path": relative(target, workspace),
                    "sha256": staged_sha,
                })

    status = "PASS_READY" if complete else "BLOCKED"
    manifest = {
        "schema_version": 2,
        "workflow_version": card.get("workflow_version") or config.get("workflow_version"),
        "job_id": args.job_id,
        "station": "LOGO_SCRIPT",
        "status": status,
        "created_at": now_iso(),
        "job_card": relative(card_path, workspace),
        "required_set": required_set,
        "processing_set": processing_set,
        "prompt_level_partial": partial_run,
        "run_mode": "DELTA_RUN" if partial_run else "NORMAL_RUN",
        "repair_subset_sha256": repair_subset_sha,
        "repair_round_by_prompt": (
            {
                prompt: repair_subset["items"][prompt]["repair_round"]
                for prompt in processing_set
            }
            if repair_subset is not None
            else {}
        ),
        "done": done,
        "missing": missing,
        "blocked": route_blocked_prompts + blocked,
        "prompt_level_blocked_prompts": route_blocked_prompts,
        "script_blockers": blocked,
        "input_dir": relative(input_dir, workspace),
        "output_dir": relative(output_dir, workspace),
        "next_station": None if next_station == "NONE" else next_station,
        "logo_asset": relative(logo_path, workspace),
        "logo_sha256": logo_sha,
        "files": files,
        "staged": staged,
        "stale_staged_pngs_removed": [
            relative(path, workspace) for path in removed_staged_pngs
        ],
    }
    result = station_result(
        status=status,
        job_id=args.job_id,
        required_set=required_set,
        done=done,
        missing=missing,
        blocked=route_blocked_prompts + blocked,
        manifest_path=manifest_path,
        next_station=None if status == "BLOCKED" or next_station == "NONE" else next_station,
        workflow_version=card.get("workflow_version") or config.get("workflow_version"),
    )
    atomic_json(manifest_path, manifest)
    atomic_json(result_path, result)
    print(json.dumps({
        "status": status,
        "job_id": args.job_id,
        "done": done,
        "missing": missing,
        "blocked": blocked,
        "manifest": relative(manifest_path, workspace),
        "station_result": relative(result_path, workspace),
        "next_station": result["next_station"],
    }, ensure_ascii=False, separators=(",", ":")))
    return 0 if status == "PASS_READY" else 1


if __name__ == "__main__":
    raise SystemExit(main())
