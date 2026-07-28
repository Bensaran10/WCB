#!/usr/bin/env python3
"""Move the completed source package out of root input without overwrite."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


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
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_workspace_path(workspace: Path, raw: str) -> Path:
    path = Path(raw)
    return path.resolve() if path.is_absolute() else (workspace / path).resolve()


def require_under(path: Path, parent: Path, label: str) -> None:
    try:
        path.relative_to(parent)
    except ValueError as exc:
        raise ValueError(f"{label} is outside allowed root: {path}") from exc


def source_prompt_paths(card: dict[str, Any]) -> list[str]:
    values = card.get("source_prompt_paths")
    if isinstance(values, list) and values:
        return list(dict.fromkeys(str(item) for item in values if str(item).strip()))
    facts = card.get("state", {}).get("facts", {})
    values = facts.get("source_prompt_paths")
    if isinstance(values, list) and values:
        return list(dict.fromkeys(str(item) for item in values if str(item).strip()))
    legacy = facts.get("prompt")
    if isinstance(legacy, str) and legacy.strip():
        return [legacy]
    raise ValueError("job card has no exact source_prompt_paths")


def source_folders(card: dict[str, Any]) -> list[str]:
    values = card.get("source_folders")
    if isinstance(values, list) and values:
        folders = list(dict.fromkeys(str(item) for item in values if str(item).strip()))
        if folders:
            return folders
    legacy = card.get("source_folder")
    if isinstance(legacy, str) and legacy.strip():
        return [legacy]
    raise ValueError("job card has no exact source_folder")


def iter_package_files(source_folder: Path) -> list[Path]:
    if not source_folder.exists():
        return []
    if not source_folder.is_dir():
        raise ValueError(f"source_folder is not a directory: {source_folder}")
    result: list[Path] = []
    for root, dirs, files in os.walk(source_folder):
        dirs[:] = sorted(d for d in dirs if d not in {".git", "__pycache__"})
        for name in sorted(files):
            result.append(Path(root) / name)
    return result


def remove_empty_dirs(path: Path, stop: Path) -> None:
    current = path
    while current != stop and current.exists():
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent
    if stop.exists():
        try:
            stop.rmdir()
        except OSError:
            pass


def verify_finalization(
    card: dict[str, Any],
    workspace: Path,
    policy: dict[str, Any],
    final_output_policy: dict[str, Any],
) -> None:
    state = card.get("state", {})
    status = state.get("status")
    if status not in set(policy.get("allowed_statuses", [])):
        raise ValueError(f"job status is not ready for Prompt movement: {status}")
    facts = state.get("facts", {})

    webp_skipped_by_user = (
        facts.get("webp_export_status") == "SKIPPED_BY_USER"
        and facts.get("webp_export_required") is False
    )
    webps = facts.get("final_webps")
    if not isinstance(webps, list) or not webps:
        single = facts.get("final_webp")
        webps = [single] if isinstance(single, str) and single else []
    pngs = facts.get("final_pngs") if webp_skipped_by_user else []
    if not isinstance(pngs, list):
        pngs = []
    if not webps and not pngs:
        if webp_skipped_by_user:
            raise ValueError("final PNG fact is missing for user-skipped WebP export")
        raise ValueError("final WebP fact is missing")
    output_root = (workspace / "output").resolve()
    final_dirs: set[Path] = set()
    for raw in webps:
        path = resolve_workspace_path(workspace, str(raw))
        require_under(path, output_root, "final WebP")
        if path.suffix.lower() != ".webp" or not path.is_file():
            raise ValueError(f"final WebP is missing or invalid: {path}")
        final_dirs.add(path.parent)
    for raw in pngs:
        path = resolve_workspace_path(workspace, str(raw))
        require_under(path, output_root, "final PNG")
        if path.suffix.lower() != ".png" or not path.is_file():
            raise ValueError(f"final PNG is missing or invalid: {path}")
        final_dirs.add(path.parent)

    brief_raw = facts.get("final_brief")
    if not isinstance(brief_raw, str) or not brief_raw:
        raise ValueError("final Brief fact is missing")
    brief = resolve_workspace_path(workspace, brief_raw)
    require_under(brief, output_root, "final Brief")
    if not brief.is_file():
        raise ValueError(f"final Brief is missing: {brief}")
    final_dirs.add(brief.parent)

    if len(final_dirs) != 1:
        raise ValueError("final image and Brief img must be in the same job-scoped output folder")
    final_dir = next(iter(final_dirs))
    if final_output_policy.get("job_scoped_directory", False) and card["job_id"] not in final_dir.parts:
        raise ValueError(f"final output folder must include job_id: {final_dir}")


def source_root_for(path: Path, roots: list[Path]) -> Path:
    matches = []
    for root in roots:
        try:
            path.relative_to(root)
        except ValueError:
            continue
        matches.append(root)
    if len(matches) != 1:
        raise ValueError(f"source must belong to exactly one source folder: {path}")
    return matches[0]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-card", required=True)
    parser.add_argument("--workspace", default=str(ROOT))
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    args = parser.parse_args()

    workspace = Path(args.workspace).resolve()
    card = load_json(Path(args.job_card))
    config = load_json(Path(args.config))
    policy = config["completed_prompts"]
    final_output_policy = config.get("final_output", {})
    job_id = card["job_id"]
    manifest_path = workspace / policy["manifest_path"].format(job_id=job_id)

    try:
        verify_finalization(card, workspace, policy, final_output_policy)
        raw_sources = source_prompt_paths(card)
        input_root = (workspace / policy["input_root"]).resolve()
        source_roots = [
            resolve_workspace_path(workspace, raw)
            for raw in source_folders(card)
        ]
        if len(set(source_roots)) != len(source_roots):
            raise ValueError("source_folders must be unique")
        for source_root in source_roots:
            require_under(source_root, input_root, "source_folder")
        destination_dir = (workspace / policy["destination_root"] / job_id).resolve()

        previous = load_json(manifest_path) if manifest_path.is_file() else {}
        previous_items = {
            item.get("source"): item
            for item in previous.get("items", [])
            if isinstance(item, dict) and item.get("source")
        }

        plans: list[dict[str, Any]] = []
        destinations: set[Path] = set()
        problems: list[str] = []
        source_files = [
            source
            for source_root in source_roots
            for source in iter_package_files(source_root)
        ]
        previous_sources = [
            resolve_workspace_path(workspace, str(source))
            for source in previous_items
        ]
        tracked_sources = [resolve_workspace_path(workspace, raw) for raw in raw_sources]
        for source in tracked_sources:
            require_under(source, input_root, "source Prompt")
            source_root_for(source, source_roots)
        for source in previous_sources:
            require_under(source, input_root, "previous package source")
            source_root_for(source, source_roots)
        all_sources = list(dict.fromkeys([*source_files, *tracked_sources, *previous_sources]))
        if not all_sources and not previous_items:
            problems.append("source_package_empty_or_missing")

        for source in all_sources:
            try:
                source_root = source_root_for(source, source_roots)
                relative = source.relative_to(source_root)
            except ValueError as exc:
                problems.append(f"source_outside_package:{source}")
                continue
            destination = (
                destination_dir / source_root.name / relative
                if len(source_roots) > 1
                else destination_dir / relative
            )
            if destination in destinations:
                problems.append(f"duplicate_destination:{destination}")
                continue
            destinations.add(destination)
            if source.is_symlink() or destination.is_symlink():
                problems.append(f"symlink_forbidden:{source}")
                continue

            source_exists = source.is_file()
            destination_exists = destination.is_file()
            item: dict[str, Any] = {
                "source": str(source),
                "destination": str(destination),
            }
            if source_exists and not destination_exists:
                item.update(action="MOVE", sha256=sha256(source))
            elif source_exists and destination_exists:
                source_hash = sha256(source)
                destination_hash = sha256(destination)
                if source_hash != destination_hash:
                    problems.append(f"destination_conflict:{destination}")
                    continue
                item.update(action="REMOVE_IDENTICAL_SOURCE", sha256=source_hash)
            elif not source_exists and destination_exists:
                destination_hash = sha256(destination)
                prior = previous_items.get(str(source), {})
                if prior.get("sha256") != destination_hash:
                    problems.append(f"untracked_destination:{destination}")
                    continue
                item.update(action="ALREADY_MOVED", sha256=destination_hash)
            else:
                problems.append(f"source_and_destination_missing:{source}")
                continue
            plans.append(item)

        if problems:
            payload = {
                "schema_version": 1,
                "status": "PROMPT_MOVE_BLOCKED",
                "job_id": job_id,
                "created_at": now_iso(),
                "destination_dir": str(destination_dir),
                "problems": problems,
                "items": plans,
            }
            atomic_json(manifest_path, payload)
            print(json.dumps(payload, ensure_ascii=False))
            return 2

        destination_dir.mkdir(parents=True, exist_ok=True)
        changed = False
        for item in plans:
            source = Path(item["source"])
            destination = Path(item["destination"])
            if item["action"] == "MOVE":
                destination.parent.mkdir(parents=True, exist_ok=True)
                os.replace(source, destination)
                changed = True
            elif item["action"] == "REMOVE_IDENTICAL_SOURCE":
                source.unlink()
                changed = True
            if sha256(destination) != item["sha256"]:
                raise ValueError(f"destination checksum mismatch: {destination}")
        for source_root in source_roots:
            remove_empty_dirs(source_root, input_root)

        move_status = "MOVED" if changed else "ALREADY_DONE"
        payload = {
            "schema_version": 1,
            "status": "PASS",
            "prompt_move_status": move_status,
            "job_id": job_id,
            "created_at": now_iso(),
            "destination_dir": str(destination_dir),
            "manifest_path": str(manifest_path),
            "problems": [],
            "items": plans,
        }
        atomic_json(manifest_path, payload)
        print(json.dumps(payload, ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        payload = {
            "schema_version": 1,
            "status": "PROMPT_MOVE_BLOCKED",
            "job_id": job_id,
            "created_at": now_iso(),
            "problems": [str(exc)],
            "items": [],
        }
        atomic_json(manifest_path, payload)
        print(json.dumps(payload, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
