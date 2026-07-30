#!/usr/bin/env python3
"""Stage compact WCB DELTA_RUN input for affected prompts only."""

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

from wcb_repair_brief import RepairBriefError, normalize_repair_row
from wcb_repair_subset import build_active_subset


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/wcb_factory.json"
PROMPT_RE = re.compile(r"^Prompt([0-9]+)(?:\.[A-Za-z0-9]+)?$")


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


def normalize_prompts(raw: str) -> list[str]:
    prompts: list[str] = []
    for chunk in raw.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        match = PROMPT_RE.fullmatch(chunk)
        if not match:
            raise ValueError(f"invalid prompt: {chunk}")
        prompt = f"Prompt{int(match.group(1))}"
        if prompt not in prompts:
            prompts.append(prompt)
    if not prompts:
        raise ValueError("at least one affected prompt is required")
    return prompts


def copy_file(path: Path, target_dir: Path, workspace: Path) -> dict[str, str]:
    source = path.resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    target = target_dir / source.name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    return {
        "source": rel(source, workspace),
        "staged": rel(target, workspace),
    }


def rel(path: Path, workspace: Path) -> str:
    try:
        return str(path.resolve().relative_to(workspace))
    except ValueError:
        return str(path.resolve())


def extract_repair_briefs(
    source_result: dict[str, Any],
    affected: list[str],
    *,
    subset_items: dict[str, dict[str, Any]] | None = None,
    workspace: Path | None = None,
) -> dict[str, dict[str, Any]]:
    rows = source_result.get("repair_rows")
    if not isinstance(rows, list):
        return {}
    by_prompt: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        prompt = str(row.get("prompt") or "")
        if prompt not in affected:
            continue
        expected = (subset_items or {}).get(prompt, {})
        normalized = normalize_repair_row(
            row,
            prompt=prompt,
            expected_image_path=expected.get("rejected_image_path"),
            expected_image_sha256=expected.get("rejected_image_sha256"),
            workspace=workspace,
        )
        by_prompt[prompt] = {
            "source": "source_result.repair_rows",
            **normalized,
        }
    return by_prompt


def matching_source_prompts(card: dict[str, Any], affected: list[str], workspace: Path) -> list[Path]:
    paths = [workspace / str(raw) for raw in card.get("source_prompt_paths", [])]
    if len(paths) == len(card.get("required_set", [])):
        by_prompt = dict(zip(card.get("required_set", []), paths))
        return [by_prompt[prompt] for prompt in affected if prompt in by_prompt]
    if len(paths) == 1 and len(affected) == 1:
        return paths
    return []


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-card", required=True)
    parser.add_argument("--affected", required=True, help="Comma-separated Prompt IDs, e.g. Prompt1,Prompt3")
    parser.add_argument("--target-station", required=True)
    parser.add_argument("--source-result", required=True)
    parser.add_argument("--defect-brief")
    parser.add_argument("--fact-sheet", action="append", default=[])
    parser.add_argument("--workspace", default=str(ROOT))
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    args = parser.parse_args()

    workspace = Path(args.workspace).resolve()
    config = load_json(Path(args.config))
    card_path = Path(args.job_card).resolve()
    card = load_json(card_path)
    affected = normalize_prompts(args.affected)
    unknown = sorted(set(affected) - set(card.get("required_set", [])))
    if unknown:
        raise SystemExit(f"affected prompts outside required_set: {','.join(unknown)}")
    quota = (
        card.get("state", {})
        .get("facts", {})
        .get("repair_quota_by_prompt", {})
    )
    if not isinstance(quota, dict):
        raise SystemExit("repair_quota_by_prompt is missing")
    authorized_rounds: dict[str, int] = {}
    subset_items: dict[str, dict[str, Any]] = {}
    for prompt in affected:
        entry = quota.get(prompt)
        if not isinstance(entry, dict):
            raise SystemExit(f"{prompt}: repair quota entry is missing")
        latest = entry.get("latest_decision")
        if (
            not isinstance(latest, dict)
            or latest.get("status") != "DELTA_RUN_ALLOWED"
            or not isinstance(latest.get("next_repair_round"), int)
        ):
            raise SystemExit(
                f"{prompt}: latest repair quota decision does not authorize "
                "DELTA_RUN"
            )
        repair_round = int(latest["next_repair_round"])
        if repair_round not in entry.get("repair_rounds_authorized", []):
            raise SystemExit(
                f"{prompt}: authorized repair round is missing from quota ledger"
            )
        authorized_rounds[prompt] = repair_round
        failures = entry.get("failures", [])
        latest_failure = failures[-1] if isinstance(failures, list) and failures else None
        rejected_sha = (
            str(latest_failure.get("image_sha256") or "")
            if isinstance(latest_failure, dict)
            else ""
        )
        if len(rejected_sha) != 64:
            raise SystemExit(
                f"{prompt}: checksum-bound rejected image is missing"
            )
        rejected_path_raw = (
            str(latest_failure.get("image_path") or "")
            if isinstance(latest_failure, dict)
            else ""
        )
        rejected_path = Path(rejected_path_raw)
        if not rejected_path.is_absolute():
            rejected_path = workspace / rejected_path
        rejected_path = rejected_path.resolve()
        try:
            rejected_relative = str(rejected_path.relative_to(workspace))
        except ValueError as exc:
            raise SystemExit(
                f"{prompt}: rejected image path is outside workspace"
            ) from exc
        if (
            not rejected_path.is_file()
            or hashlib.sha256(rejected_path.read_bytes()).hexdigest()
            != rejected_sha
        ):
            raise SystemExit(
                f"{prompt}: rejected image path/checksum mismatch"
            )
        subset_items[prompt] = {
            "repair_round": repair_round,
            "rejected_image_path": rejected_relative,
            "rejected_image_sha256": rejected_sha,
        }

    source_result_path = Path(args.source_result)
    source_result = load_json(source_result_path)
    try:
        repair_briefs = extract_repair_briefs(
            source_result,
            affected,
            subset_items=subset_items,
            workspace=workspace,
        )
    except RepairBriefError as exc:
        raise SystemExit(f"DEFECT_SPECIFIC_REPAIR_BRIEF_REQUIRED: {exc}") from exc
    policy = config.get("repair_delta_brief_policy", {})
    if policy.get("defect_specific_required_for_agent02_delta", False):
        missing = [
            prompt
            for prompt in affected
            if not str(repair_briefs.get(prompt, {}).get("delta_brief") or "").strip()
        ]
        if args.target_station == "Agent02" and missing:
            raise SystemExit(
                "DEFECT_SPECIFIC_REPAIR_BRIEF_REQUIRED: "
                + ",".join(missing)
            )

    input_root = config.get("station_input_roots", {}).get(args.target_station)
    if not input_root:
        raise SystemExit(f"target station has no input root: {args.target_station}")
    target_dir = workspace / input_root / card["job_id"]
    target_dir.mkdir(parents=True, exist_ok=True)

    copied: dict[str, list[dict[str, str]]] = {
        "source_prompts": [],
        "fact_sheets": [],
        "defect_briefs": [],
        "source_results": [],
    }
    for path in matching_source_prompts(card, affected, workspace):
        copied["source_prompts"].append(copy_file(path, target_dir, workspace))
    copied["source_results"].append(copy_file(source_result_path, target_dir, workspace))
    if args.defect_brief:
        copied["defect_briefs"].append(copy_file(Path(args.defect_brief), target_dir, workspace))
    for raw in args.fact_sheet:
        copied["fact_sheets"].append(copy_file(Path(raw), target_dir, workspace))

    manifest_path = target_dir / "delta-run-manifest.json"
    manifest_relative = rel(manifest_path, workspace)
    active_subset = build_active_subset(
        card["job_id"],
        str(card.get("workflow_version") or ""),
        manifest_relative,
        subset_items,
    )
    manifest = {
        "schema_version": 2,
        "workflow_version": card.get("workflow_version"),
        "status": "PASS",
        "job_id": card["job_id"],
        "run_mode": "DELTA_RUN",
        "target_station": args.target_station,
        "affected": affected,
        "active_prompt_subset": affected,
        "active_prompt_subset_sha256": active_subset["subset_sha256"],
        "items": active_subset["items"],
        "authorized_repair_round_by_prompt": authorized_rounds,
        "repair_briefs": repair_briefs,
        "created_at": now_iso(),
        "job_card": rel(card_path, workspace),
        "copied": copied,
        "handoff_message": {
            "job_id": card["job_id"],
            "job_card": rel(card_path, workspace),
            "result_path": rel(Path(args.source_result), workspace),
        },
        "compact_context_policy": "affected prompts plus latest defect/result/fact sheets only",
    }
    atomic_json(manifest_path, manifest)
    state = card.setdefault("state", {})
    state["active_prompt_subset"] = active_subset
    state.setdefault("facts", {})["repair_transaction_status"] = "SUBSET_ACTIVE"
    state["facts"]["repair_subset_sha256"] = active_subset["subset_sha256"]
    atomic_json(card_path, card)
    print(json.dumps({
        "status": "PASS",
        "job_id": card["job_id"],
        "target_station": args.target_station,
        "affected": affected,
        "active_prompt_subset_sha256": active_subset["subset_sha256"],
        "manifest": str(manifest_path),
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
