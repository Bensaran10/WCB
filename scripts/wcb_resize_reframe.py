#!/usr/bin/env python3
"""Deterministic WCB real-photo crop/reframe handoff."""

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


def relative(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path.resolve())


def crop_center_to_aspect(width: int, height: int, target_width: int, target_height: int) -> tuple[int, int, int, int]:
    target_ratio = target_width / target_height
    source_ratio = width / height
    if source_ratio > target_ratio:
        crop_width = round(height * target_ratio)
        left = (width - crop_width) // 2
        return left, 0, left + crop_width, height
    crop_height = round(width / target_ratio)
    top = (height - crop_height) // 2
    return 0, top, width, top + crop_height


def render(source: Path, target: Path, target_size: tuple[int, int]) -> dict[str, Any]:
    with Image.open(source) as image:
        original = {"format": image.format, "mode": image.mode, "dimensions": [image.width, image.height]}
        box = crop_center_to_aspect(image.width, image.height, *target_size)
        cropped = image.crop(box)
        resized = cropped.resize(target_size, Image.Resampling.LANCZOS).convert("RGB")

        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".png", dir=target.parent)
        os.close(fd)
        try:
            resized.save(temp_name, "PNG")
            os.replace(temp_name, target)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
    return {"source": original, "crop_box": list(box), "target_dimensions": list(target_size)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--job-card", required=True)
    parser.add_argument(
        "--source",
        required=True,
        action="append",
        help="Source image path. Repeat with --prompt for multiple prompts.",
    )
    parser.add_argument(
        "--prompt",
        action="append",
        help="Prompt identifier. Repeat to match --source. Defaults to Prompt1 for one source.",
    )
    parser.add_argument("--workspace", default=str(ROOT))
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    args = parser.parse_args()

    if not JOB_ID_RE.fullmatch(args.job_id):
        raise SystemExit("invalid --job-id")

    workspace = Path(args.workspace).resolve()
    config = load_json(Path(args.config))
    card_path = Path(args.job_card).resolve()
    card = load_json(card_path)
    if card.get("job_id") != args.job_id:
        raise SystemExit(f"job-card mismatch: expected {args.job_id}, found {card.get('job_id')}")

    sources = args.source
    if args.prompt:
        prompts = [normalize_prompt(value) for value in args.prompt]
    elif len(sources) == 1:
        prompts = ["Prompt1"]
    else:
        prompts = [f"Prompt{index}" for index in range(1, len(sources) + 1)]

    if len(prompts) != len(sources):
        raise SystemExit("--prompt count must match --source count")

    required_set = card.get("required_set", [])
    processing_set, repair_subset = active_prompts(card, workspace)
    partial_run = repair_subset is not None
    if sorted(prompts) != sorted(processing_set):
        raise SystemExit(
            "resize prompt set must match active_prompt_subset or required_set: "
            f"prompts={prompts}, processing_set={processing_set}"
        )

    source_paths = [(workspace / source).resolve() for source in sources]
    for source in source_paths:
        if not source.is_file():
            raise SystemExit(f"missing source asset: {source}")
    production_rows: dict[str, Any] = {}
    repair_subset_sha = None
    if repair_subset is not None:
        repair_subset_sha = str(repair_subset["subset_sha256"])
        production_path = (
            workspace
            / "jobs/Image Producer/Report"
            / args.job_id
            / "production-manifest.json"
        )
        production = load_json(production_path)
        if production.get("repair_subset_sha256") != repair_subset_sha:
            raise SystemExit("production manifest repair subset checksum mismatch")
        production_rows = {
            str(row.get("prompt")): row
            for row in production.get("files", {}).values()
            if isinstance(row, dict) and row.get("prompt")
        }
        if not production_rows:
            production_rows = {
                str(prompt): row
                for prompt, row in production.get("files", {}).items()
                if isinstance(row, dict)
            }
        for prompt, source in zip(prompts, source_paths):
            row = production_rows.get(prompt, {})
            if row.get("sha256") != sha256_file(source):
                raise SystemExit(
                    f"{prompt}: production-to-resize checksum mismatch"
                )

    canvas = tuple(config.get("production_policy", {}).get("canvas", [1024, 576]))
    if canvas != (1024, 576):
        raise SystemExit(f"unsupported resize canvas: {canvas}")

    output_dir = workspace / "jobs/Resize Script/output" / args.job_id
    route = card.get("route_plan", [])
    try:
        next_station = route[route.index("RESIZE_SCRIPT") + 1]
    except (ValueError, IndexError):
        raise SystemExit("RESIZE_SCRIPT route is missing next station")
    next_input_root = config.get("station_input_roots", {}).get(next_station)
    if not next_input_root:
        raise SystemExit(f"next station has no input root: {next_station}")

    next_input_dir = workspace / next_input_root / args.job_id
    removed_staged_pngs = (
        remove_stale_prompt_pngs(
            next_input_dir,
            set(processing_set),
        )
        if partial_run
        else []
    )
    files = []
    manifest_path = output_dir / "resize-reframe-manifest.json"
    result_path = output_dir / "station-result.json"

    for prompt, source in zip(prompts, source_paths):
        output_png = output_dir / f"{prompt}.png"
        staged_png = next_input_dir / f"{prompt}.png"
        render_facts = render(source, output_png, canvas)
        render(source, staged_png, canvas)
        with Image.open(staged_png) as staged:
            if staged.format != "PNG" or staged.size != canvas:
                raise SystemExit(f"staged PNG verification failed: {staged_png}")
        files.append(
            {
                "prompt": prompt,
                "source_asset": relative(source, workspace),
                "source_sha256": sha256_file(source),
                "output_png": relative(output_png, workspace),
                "staged_png": relative(staged_png, workspace),
                "sha256": sha256_file(staged_png),
                "operation": "center_crop_reframe_resize",
                "generated_pixels": False,
                "outpaint": False,
                "added_content": False,
                **render_facts,
            }
        )

    manifest = {
        "schema_version": 2,
        "workflow_version": card.get("workflow_version") or config.get("workflow_version"),
        "job_id": args.job_id,
        "station": "RESIZE_SCRIPT",
        "created_at": now_iso(),
        "prompt_level_partial": partial_run,
        "run_mode": "DELTA_RUN" if partial_run else "NORMAL_RUN",
        "repair_subset_sha256": repair_subset_sha,
        "repair_round_by_prompt": (
            {
                prompt: repair_subset["items"][prompt]["repair_round"]
                for prompt in prompts
            }
            if repair_subset is not None
            else {}
        ),
        "required_set": required_set,
        "stale_staged_pngs_removed": [
            relative(path, workspace) for path in removed_staged_pngs
        ],
        "done": prompts,
        "blocked": [],
        "files": files,
    }
    atomic_json(manifest_path, manifest)

    result = {
        "schema_version": 1,
        "workflow_version": card.get("workflow_version") or config.get("workflow_version"),
        "status": "PASS_READY",
        "job_id": args.job_id,
        "station": "RESIZE_SCRIPT",
        "required_set": card["required_set"],
        "done": prompts,
        "missing": [],
        "blocked": [],
        "manifest_path": str(manifest_path),
        "next_station": next_station,
        "next_action": f"run {next_station} for active_prompt_subset" if partial_run else f"run {next_station}",
        "created_at": now_iso(),
        "preflight_result": "PASS",
        "facts_path": None,
    }
    atomic_json(result_path, result)
    print(json.dumps({"status": "PASS", "job_id": args.job_id, "result": str(result_path)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
