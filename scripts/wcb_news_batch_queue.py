#!/usr/bin/env python3
"""Create one compatible multi-Prompt news job from several source packages.

The script stages a read-only working copy for Agent01 and leaves each original
package in place.  Final cleanup moves those exact source packages together.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from wcb_fast_queue import (
    DEFAULT_CONFIG,
    ROOT,
    extract_job_id,
    extract_locked_filename,
    extract_target_country,
    load_country_language_map,
    load_json,
    read_text,
)


@dataclass(frozen=True)
class SourcePackage:
    folder: Path
    job_id: str
    brief: Path
    prompt: Path
    notes: Path | None
    final_webp_filename: str
    target_country: str
    on_image_language: str


def relative_to_root(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ROOT))
    except ValueError as exc:
        raise ValueError(f"path must be inside workspace: {path}") from exc


def brief_for(folder: Path) -> Path:
    direct = folder / "brief.md"
    candidates = [direct] if direct.is_file() else sorted(folder.glob("brief*.md"))
    if len(candidates) != 1:
        raise ValueError(
            f"{folder}: exactly one brief.md or brief*.md file is required"
        )
    return candidates[0]


def discover_packages(batch_root: Path, config: dict[str, Any]) -> list[SourcePackage]:
    policy = config.get("target_language_policy", {})
    country_map = load_country_language_map(
        Path(str(policy.get("country_language_map_path") or ""))
    )
    defaults = policy.get("default_country_language", {})
    packages: list[SourcePackage] = []
    for prompt in sorted(batch_root.rglob("prompt.md")):
        folder = prompt.parent
        brief = brief_for(folder)
        brief_text = read_text(brief)
        target_country = extract_target_country(brief_text)
        language = (
            country_map.get(target_country or "")
            or defaults.get(target_country or "")
        )
        filename = extract_locked_filename(brief_text)
        if not target_country or not language:
            raise ValueError(f"TARGET_LANGUAGE_BLOCKED: {folder}")
        if not filename:
            raise ValueError(f"missing locked final WebP filename: {folder}")
        packages.append(SourcePackage(
            folder=folder.resolve(),
            job_id=extract_job_id(brief_text, folder.name),
            brief=brief.resolve(),
            prompt=prompt.resolve(),
            notes=(folder / "notes.md").resolve() if (folder / "notes.md").is_file() else None,
            final_webp_filename=filename,
            target_country=target_country,
            on_image_language=str(language),
        ))
    return packages


def validate_compatible(packages: list[SourcePackage], batch_job_id: str) -> None:
    if len(packages) < 2:
        raise ValueError("NEWS_BATCH_REQUIRES_AT_LEAST_TWO_SOURCE_PACKAGES")
    if batch_job_id in {package.job_id for package in packages}:
        raise ValueError("batch job_id must differ from every source job_id")
    fields = {
        "source job_id": [package.job_id for package in packages],
        "final WebP filename": [package.final_webp_filename for package in packages],
        "source folder": [str(package.folder) for package in packages],
        "source package directory name": [package.folder.name for package in packages],
    }
    for label, values in fields.items():
        if len(values) != len(set(values)):
            raise ValueError(f"duplicate {label} in news batch")
    language_keys = {
        (package.target_country, package.on_image_language)
        for package in packages
    }
    if len(language_keys) != 1:
        raise ValueError(
            "NEWS_BATCH_INCOMPATIBLE_TARGET_LANGUAGE: split packages by "
            "Target Country and resolved on-image language"
        )


def batch_manifest(
    batch_job_id: str,
    run_group_id: str,
    workflow_version: str,
    job_type: str,
    packages: list[SourcePackage],
) -> dict[str, Any]:
    prompts = []
    for index, package in enumerate(packages, 1):
        prompt_id = f"Prompt{index}"
        staged = Path("sources") / prompt_id
        prompts.append({
            "prompt": prompt_id,
            "source_job_id": package.job_id,
            "source_folder": relative_to_root(package.folder),
            "source_brief": relative_to_root(package.brief),
            "source_prompt": relative_to_root(package.prompt),
            "source_notes": relative_to_root(package.notes) if package.notes else None,
            "staged_folder": str(staged),
            "staged_brief": str(staged / package.brief.name),
            "staged_prompt": str(staged / "prompt.md"),
            "staged_notes": str(staged / "notes.md") if package.notes else None,
            "locked_final_webp_filename": package.final_webp_filename,
        })
    return {
        "schema_version": 1,
        "status": "READY_FOR_AGENT01",
        "batch_job_id": batch_job_id,
        "run_group_id": run_group_id,
        "workflow_version": workflow_version,
        "job_type": job_type,
        "target_country": packages[0].target_country,
        "resolved_on_image_language": packages[0].on_image_language,
        "required_set": [row["prompt"] for row in prompts],
        "prompts": prompts,
        "rules": {
            "one_source_package_per_prompt": True,
            "one_imagegen_call_per_prompt": True,
            "per_prompt_qc_and_checksum_required": True,
            "locked_final_webp_filenames_preserved": True,
        },
    }


def stage_agent01(
    target: Path,
    manifest: dict[str, Any],
    packages: list[SourcePackage],
) -> None:
    if target.exists():
        raise FileExistsError(f"Agent01 batch input already exists: {target}")
    staging = target.with_name(f".{target.name}.staging")
    if staging.exists():
        raise FileExistsError(f"stale Agent01 batch staging exists: {staging}")
    try:
        staging.mkdir(parents=True)
        if len(manifest["prompts"]) != len(packages):
            raise ValueError("batch manifest prompt count does not match packages")
        for row, package in zip(manifest["prompts"], packages):
            shutil.copytree(package.folder, staging / row["staged_folder"])
        (staging / "batch-manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        staging.replace(target)
    except Exception:
        if staging.exists():
            shutil.rmtree(staging)
        raise


def initialize_job(
    batch_job_id: str,
    run_group_id: str,
    job_type: str,
    packages: list[SourcePackage],
    dry_run: bool,
    test_run: bool,
) -> Path:
    card = ROOT / "jobs/Project Manager/Report ประจำวัน" / batch_job_id / "job-card.json"
    if card.exists():
        return card
    if dry_run:
        return card
    required_set = ",".join(f"Prompt{index}" for index in range(1, len(packages) + 1))
    command = [
        "python3", "scripts/wcb_job_state.py", "init",
        "--job-id", batch_job_id,
        "--job-type", job_type,
        "--run-mode", "NORMAL_RUN",
        "--run-group-id", run_group_id,
        "--required-set", required_set,
        "--target-country", packages[0].target_country,
        "--resolved-on-image-language", packages[0].on_image_language,
    ]
    if test_run:
        command.append("--test-run")
    for package in packages:
        command.extend(["--source-folder", relative_to_root(package.folder)])
        command.extend(["--source-prompt", relative_to_root(package.prompt)])
    subprocess.run(command, cwd=ROOT, check=True)
    return card


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch-root", required=True)
    parser.add_argument("--batch-job-id", required=True)
    parser.add_argument("--run-group-id")
    parser.add_argument("--job-type", choices=["news", "cover"], default="news")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--test-run", action="store_true")
    args = parser.parse_args()

    config = load_json(Path(args.config))
    batch_root = Path(args.batch_root)
    if not batch_root.is_absolute():
        batch_root = ROOT / batch_root
    batch_root = batch_root.resolve()
    if not batch_root.is_dir():
        raise FileNotFoundError(batch_root)
    input_root = (ROOT / config["completed_prompts"]["input_root"]).resolve()
    try:
        batch_root.relative_to(input_root)
    except ValueError as exc:
        raise ValueError("batch_root must be under configured input_root") from exc

    preflight = subprocess.run(
        ["python3", "scripts/wcb_station_model_preflight.py", "--job-type", args.job_type, "--config", str(Path(args.config).resolve())],
        cwd=ROOT,
        text=True,
        capture_output=True,
    )
    if preflight.returncode:
        print(preflight.stdout, end="")
        print(preflight.stderr, end="")
        return preflight.returncode

    packages = discover_packages(batch_root, config)
    validate_compatible(packages, args.batch_job_id)
    run_group_id = args.run_group_id or args.batch_job_id
    manifest = batch_manifest(
        args.batch_job_id,
        run_group_id,
        str(config.get("workflow_version") or ""),
        args.job_type,
        packages,
    )
    card = initialize_job(
        args.batch_job_id,
        run_group_id,
        args.job_type,
        packages,
        args.dry_run,
        args.test_run,
    )
    target = ROOT / config["station_input_roots"]["Agent01"] / args.batch_job_id
    if not args.dry_run:
        stage_agent01(target, manifest, packages)
    payload = {
        "status": "PASS",
        "mode": "NEWS_BATCH",
        "job_id": args.batch_job_id,
        "run_group_id": run_group_id,
        "job_card": str(card),
        "staged_input": str(target),
        "batch_manifest": str(target / "batch-manifest.json"),
        "required_set": manifest["required_set"],
        "source_count": len(packages),
        "next_dispatch": {
            "station": "Agent01",
            "job_id": args.batch_job_id,
            "job_card": str(card),
            "staged_input": str(target),
        },
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
