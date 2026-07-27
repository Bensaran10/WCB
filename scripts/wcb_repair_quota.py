#!/usr/bin/env python3
"""Record checksum-bound QC failures and enforce WCB repair rounds."""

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
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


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


def validate_prompt(card: dict[str, Any], prompt: str) -> None:
    if not re.fullmatch(r"Prompt[0-9]+", prompt):
        raise ValueError(f"invalid Prompt identifier: {prompt}")
    if prompt not in card.get("required_set", []):
        raise ValueError(f"Prompt is outside job required_set: {prompt}")


def quota_entry(card: dict[str, Any], prompt: str, maximum: int) -> dict[str, Any]:
    facts = card.setdefault("state", {}).setdefault("facts", {})
    quota = facts.setdefault("repair_quota_by_prompt", {})
    entry = quota.setdefault(prompt, {
        "max_repair_rounds": maximum,
        "initial_generation_counts_as_repair": False,
        "failures": [],
        "repair_rounds_authorized": [],
        "passed": None,
    })
    if entry.get("max_repair_rounds") != maximum:
        raise ValueError(f"{prompt}: configured repair quota changed inside active job")
    return entry


def decision(entry: dict[str, Any], generation_round: int, maximum: int) -> dict[str, Any]:
    if generation_round < maximum:
        next_round = generation_round + 1
        authorized = entry.setdefault("repair_rounds_authorized", [])
        if next_round not in authorized:
            authorized.append(next_round)
            authorized.sort()
        return {
            "status": "DELTA_RUN_ALLOWED",
            "next_repair_round": next_round,
            "repair_rounds_remaining_after_dispatch": maximum - next_round,
        }
    return {
        "status": "STOP_BRIEF_REQUIRED",
        "next_repair_round": None,
        "repair_rounds_remaining_after_dispatch": 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["status", "fail", "pass"])
    parser.add_argument("--job-card", required=True)
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--generation-round", type=int)
    parser.add_argument("--image-sha256")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    args = parser.parse_args()

    card_path = Path(args.job_card).resolve()
    card = load_json(card_path)
    config = load_json(Path(args.config).resolve())
    prompt = args.prompt
    validate_prompt(card, prompt)
    maximum = int(config.get("quality", {}).get("max_regenerate_rounds", 2))
    entry = quota_entry(card, prompt, maximum)

    if args.action == "status":
        result = {"status": "PASS", "prompt": prompt, "quota": entry}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if args.generation_round is None or not 0 <= args.generation_round <= maximum:
        raise ValueError(f"--generation-round must be between 0 and {maximum}")
    image_sha = str(args.image_sha256 or "").lower()
    if not SHA256_RE.fullmatch(image_sha):
        raise ValueError("--image-sha256 must be a lowercase 64-character SHA-256")
    if (
        args.generation_round > 0
        and args.generation_round not in entry.get("repair_rounds_authorized", [])
    ):
        raise ValueError(
            f"{prompt}: generation round {args.generation_round} was not authorized "
            "by the prior failed round"
        )

    event_key = f"{args.action}:{args.generation_round}:{image_sha}"
    existing = next(
        (row for row in entry.get("failures", []) if row.get("event_key") == event_key),
        None,
    )
    if args.action == "fail" and existing:
        result = {
            **existing["decision"],
            "idempotency": "ALREADY_RECORDED",
            "prompt": prompt,
            "generation_round": args.generation_round,
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    same_round_failure = next(
        (
            row
            for row in entry.get("failures", [])
            if row.get("generation_round") == args.generation_round
        ),
        None,
    )
    if args.action == "fail" and same_round_failure:
        raise ValueError(
            f"{prompt}: generation round {args.generation_round} already has a "
            "different checksum-bound failure"
        )

    if args.action == "pass":
        existing_pass = entry.get("passed")
        if existing_pass:
            if (
                existing_pass.get("generation_round") == args.generation_round
                and existing_pass.get("image_sha256") == image_sha
            ):
                print(json.dumps({
                    "status": "PASS_RECORDED",
                    "idempotency": "ALREADY_RECORDED",
                    "prompt": prompt,
                    **existing_pass,
                }, ensure_ascii=False, indent=2))
                return 0
            raise ValueError(f"{prompt}: a different PASS is already recorded")
        passed = {
            "generation_round": args.generation_round,
            "image_sha256": image_sha,
            "recorded_at": now_iso(),
        }
        entry["passed"] = passed
        atomic_json(card_path, card)
        print(json.dumps({
            "status": "PASS_RECORDED",
            "prompt": prompt,
            **passed,
        }, ensure_ascii=False, indent=2))
        return 0

    outcome = decision(entry, args.generation_round, maximum)
    entry.setdefault("failures", []).append({
        "event_key": event_key,
        "generation_round": args.generation_round,
        "image_sha256": image_sha,
        "recorded_at": now_iso(),
        "decision": outcome,
    })
    entry["latest_decision"] = outcome
    atomic_json(card_path, card)
    print(json.dumps({
        **outcome,
        "idempotency": "RECORDED",
        "prompt": prompt,
        "generation_round": args.generation_round,
        "token_or_call_budget_considered": False,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
