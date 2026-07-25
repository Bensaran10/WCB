#!/usr/bin/env python3
"""Decide whether WCB review QC facts may be reused after a delta run."""

from __future__ import annotations

import argparse
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/wcb_factory.json"
PROMPT_RE = re.compile(r"^Prompt([0-9]+)(?:\.png)?$")
GLOBAL_KEYS = {
    "workflow_version",
    "brief_sha256",
    "style_sha256",
    "logo_asset_sha256",
}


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


def normalize_prompt(value: str) -> str:
    match = PROMPT_RE.fullmatch(value.strip())
    if not match:
        raise ValueError(f"invalid Prompt identifier: {value}")
    return f"Prompt{int(match.group(1))}"


def parse_affected(raw: str) -> list[str]:
    if not raw.strip():
        return []
    return list(dict.fromkeys(normalize_prompt(value) for value in raw.split(",") if value.strip()))


def dependencies(packet: dict[str, Any], prompt: str) -> dict[str, Any]:
    item = packet.get("items", {}).get(prompt)
    if not isinstance(item, dict) or not isinstance(item.get("dependencies"), dict):
        return {}
    return item["dependencies"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", required=True)
    parser.add_argument("--current", required=True)
    parser.add_argument("--affected", required=True, help="Comma-separated Prompt identifiers")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--output")
    args = parser.parse_args()

    previous = load_json(Path(args.previous).resolve())
    current = load_json(Path(args.current).resolve())
    config = load_json(Path(args.config).resolve())
    if previous.get("job_id") != current.get("job_id"):
        raise SystemExit("previous/current job_id mismatch")
    required = current.get("required_set")
    if not isinstance(required, list) or not required:
        raise SystemExit("current packet required_set missing")
    affected = parse_affected(args.affected)
    unknown = sorted(set(affected) - set(required))
    if unknown:
        raise SystemExit(f"affected set contains unknown Prompts: {unknown}")
    required_keys = config.get("delta_reuse_policy", {}).get("required_dependency_keys", [])
    if not isinstance(required_keys, list) or not required_keys:
        raise SystemExit("delta_reuse_policy.required_dependency_keys missing")

    changes: dict[str, list[str]] = {}
    missing_dependencies: dict[str, list[str]] = {}
    global_changed = False
    for prompt in required:
        prior = dependencies(previous, prompt)
        latest = dependencies(current, prompt)
        missing = [
            key
            for key in required_keys
            if not prior.get(key) or not latest.get(key)
        ]
        if missing:
            missing_dependencies[prompt] = missing
        changed = [
            key
            for key in required_keys
            if prior.get(key) != latest.get(key)
        ]
        if changed:
            changes[prompt] = changed
        if GLOBAL_KEYS.intersection(changed):
            global_changed = True

    if global_changed:
        mode = "FULL_RECHECK"
        inspect = list(required)
        reusable: list[str] = []
        reason = "global dependency changed"
    else:
        inspect = [
            prompt
            for prompt in required
            if prompt in affected or prompt in changes or prompt in missing_dependencies
        ]
        reusable = [prompt for prompt in required if prompt not in inspect]
        mode = "DELTA_REVIEW" if inspect else "NO_CHANGES"
        reason = "affected or dependency-changed Prompt set only" if inspect else "all dependencies unchanged"

    result = {
        "schema_version": 1,
        "job_id": current["job_id"],
        "status": mode,
        "created_at": now_iso(),
        "affected_requested": affected,
        "inspect_prompts": inspect,
        "reusable_prompts": reusable,
        "dependency_changes": changes,
        "missing_dependencies": missing_dependencies,
        "reason": reason,
    }
    if args.output:
        atomic_json(Path(args.output).resolve(), result)
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
