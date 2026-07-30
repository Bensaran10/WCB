#!/usr/bin/env python3
"""Validate the checksum-bound active Prompt subset for a WCB repair."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any


PROMPT_RE = re.compile(r"^Prompt[0-9]+$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
PROMPT_PNG_RE = re.compile(r"^(Prompt[0-9]+)\.png$")


def sha256_json(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def subset_identity(
    job_id: str,
    workflow_version: str,
    items: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    return {
        "job_id": job_id,
        "workflow_version": workflow_version,
        "items": {
            prompt: {
                "repair_round": int(items[prompt]["repair_round"]),
                "rejected_image_path": str(
                    items[prompt]["rejected_image_path"]
                ),
                "rejected_image_sha256": str(
                    items[prompt]["rejected_image_sha256"]
                ),
            }
            for prompt in sorted(items)
        },
    }


def build_active_subset(
    job_id: str,
    workflow_version: str,
    manifest_path: str,
    items: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    identity = subset_identity(job_id, workflow_version, items)
    return {
        "status": "ACTIVE",
        "run_mode": "DELTA_RUN",
        "manifest_path": manifest_path,
        "prompts": list(identity["items"]),
        "items": identity["items"],
        "subset_sha256": sha256_json(identity),
    }


def load_active_subset(
    card: dict[str, Any],
    workspace: Path,
    *,
    required: bool = False,
) -> dict[str, Any] | None:
    state = card.get("state", {})
    raw = state.get("active_prompt_subset") if isinstance(state, dict) else None
    if raw is None:
        if required:
            raise ValueError("active_prompt_subset is required for DELTA_RUN")
        return None
    if not isinstance(raw, dict) or raw.get("status") != "ACTIVE":
        raise ValueError("active_prompt_subset must be an ACTIVE object")
    if raw.get("run_mode") != "DELTA_RUN":
        raise ValueError("active_prompt_subset run_mode must be DELTA_RUN")
    prompts = raw.get("prompts")
    items = raw.get("items")
    if (
        not isinstance(prompts, list)
        or not prompts
        or not isinstance(items, dict)
        or set(prompts) != set(items)
    ):
        raise ValueError("active_prompt_subset prompts/items mismatch")
    required_set = set(card.get("required_set", []))
    if not set(prompts).issubset(required_set):
        raise ValueError("active_prompt_subset contains Prompt outside required_set")
    for prompt, item in items.items():
        if not PROMPT_RE.fullmatch(str(prompt)) or not isinstance(item, dict):
            raise ValueError(f"invalid active_prompt_subset item: {prompt}")
        repair_round = item.get("repair_round")
        rejected_path_raw = str(item.get("rejected_image_path") or "")
        rejected_sha = str(item.get("rejected_image_sha256") or "")
        if (
            isinstance(repair_round, bool)
            or not isinstance(repair_round, int)
            or repair_round < 1
        ):
            raise ValueError(f"{prompt}: invalid repair_round")
        if not SHA256_RE.fullmatch(rejected_sha):
            raise ValueError(f"{prompt}: invalid rejected_image_sha256")
        if not rejected_path_raw:
            raise ValueError(f"{prompt}: rejected_image_path is missing")
        rejected_path = Path(rejected_path_raw)
        if not rejected_path.is_absolute():
            rejected_path = workspace / rejected_path
        rejected_path = rejected_path.resolve()
        try:
            rejected_path.relative_to(workspace.resolve())
        except ValueError as exc:
            raise ValueError(
                f"{prompt}: rejected_image_path is outside workspace"
            ) from exc
        if not rejected_path.is_file():
            raise ValueError(
                f"{prompt}: rejected_image_path is not a file"
            )
        actual_sha = hashlib.sha256(rejected_path.read_bytes()).hexdigest()
        if actual_sha != rejected_sha:
            raise ValueError(
                f"{prompt}: rejected image checksum mismatch"
            )
    identity = subset_identity(
        str(card.get("job_id") or ""),
        str(card.get("workflow_version") or ""),
        items,
    )
    expected_sha = sha256_json(identity)
    if raw.get("subset_sha256") != expected_sha:
        raise ValueError("active_prompt_subset checksum mismatch")

    manifest_raw = str(raw.get("manifest_path") or "")
    if not manifest_raw:
        raise ValueError("active_prompt_subset manifest_path is missing")
    manifest_path = Path(manifest_raw)
    if not manifest_path.is_absolute():
        manifest_path = workspace / manifest_path
    manifest = json.loads(manifest_path.resolve().read_text(encoding="utf-8"))
    if (
        not isinstance(manifest, dict)
        or manifest.get("job_id") != card.get("job_id")
        or manifest.get("active_prompt_subset_sha256") != expected_sha
        or manifest.get("active_prompt_subset") != prompts
        or manifest.get("items") != identity["items"]
    ):
        raise ValueError("delta-run-manifest active subset mismatch")
    return raw


def active_prompts(
    card: dict[str, Any],
    workspace: Path,
) -> tuple[list[str], dict[str, Any] | None]:
    subset = load_active_subset(card, workspace)
    if subset is None:
        return list(card.get("required_set", [])), None
    return list(subset["prompts"]), subset


def remove_stale_prompt_pngs(
    directory: Path,
    allowed_prompts: set[str],
) -> list[Path]:
    """Remove only staged Prompt PNG copies outside an active repair subset."""
    if not directory.exists():
        return []
    removed: list[Path] = []
    for path in sorted(directory.glob("*.png")):
        match = PROMPT_PNG_RE.fullmatch(path.name)
        if not match or match.group(1) in allowed_prompts:
            continue
        if path.is_symlink():
            raise ValueError(f"refusing to remove symlinked staged PNG: {path}")
        if path.is_file():
            path.unlink()
            removed.append(path)
    return removed
