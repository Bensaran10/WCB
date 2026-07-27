#!/usr/bin/env python3
"""Compact WCB station preflight for handoff gates.

Checks expected PromptXX PNG files in a station directory and writes a small
JSON manifest that agents can reference instead of listing every file in reports.
"""

from __future__ import annotations

import argparse
import imghdr
import json
import re
from datetime import datetime, timezone
from pathlib import Path

try:
    from PIL import Image
except Exception:  # pragma: no cover - reported in JSON for agents.
    Image = None


PROMPT_RE = re.compile(r"^Prompt([0-9]+)(?:\.png)?$")


def parse_expected(value: str) -> list[str]:
    """Return exact Prompt stems while preserving intentional zero padding."""
    result: list[str] = []
    for chunk in value.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        prompt_match = PROMPT_RE.fullmatch(chunk)
        if prompt_match:
            result.append(f"Prompt{prompt_match.group(1)}")
            continue
        if re.fullmatch(r"[0-9]+-[0-9]+", chunk):
            start, end = chunk.split("-", 1)
            width = max(len(start), len(end)) if start.startswith("0") or end.startswith("0") else 0
            for number in range(int(start), int(end) + 1):
                suffix = f"{number:0{width}d}" if width else str(number)
                result.append(f"Prompt{suffix}")
            continue
        if chunk.isdigit():
            result.append(f"Prompt{chunk}")
            continue
        raise ValueError(f"invalid --expected item: {chunk}")
    return list(dict.fromkeys(result))


def check_png(path: Path, allow_any_size: bool = False) -> dict:
    item = {
        "path": str(path),
        "exists": path.exists(),
        "is_png": False,
        "size": None,
        "ok": False,
        "problem": None,
    }
    if not path.exists():
        item["problem"] = "missing"
        return item
    if imghdr.what(path) != "png":
        item["problem"] = "not_png"
        return item
    item["is_png"] = True
    if Image is None:
        item["problem"] = "pillow_unavailable"
        return item
    with Image.open(path) as image:
        item["size"] = [image.width, image.height]
    if allow_any_size:
        item["ok"] = True
        return item
    if item["size"] != [1024, 576]:
        item["problem"] = "wrong_size"
        return item
    item["ok"] = True
    return item


def check_generation_accounting(
    manifest_path: str | None,
    job_id: str,
    expected: list[str],
) -> dict:
    """Validate the declared one-call/one-image production contract."""
    result = {
        "checked": bool(manifest_path),
        "path": manifest_path,
        "ok": True,
        "problems": [],
    }
    if not manifest_path:
        return result

    path = Path(manifest_path)
    if not path.is_file():
        result["ok"] = False
        result["problems"].append("production_manifest_missing")
        return result

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        result["ok"] = False
        result["problems"].append(f"production_manifest_invalid:{exc}")
        return result

    if payload.get("job_id") != job_id:
        result["problems"].append("production_manifest_job_id_mismatch")

    accounting = payload.get("generation_accounting")
    if not isinstance(accounting, dict):
        result["problems"].append("generation_accounting_missing")
        accounting = {}

    expected_set = set(expected)
    actual_set = set(accounting)
    for prompt in sorted(expected_set - actual_set):
        result["problems"].append(f"{prompt}:accounting_missing")
    for prompt in sorted(actual_set - expected_set):
        result["problems"].append(f"{prompt}:unexpected_accounting")

    exact_values = {
        "imagegen_calls": 1,
        "returned_images": 1,
        "preview_created": False,
        "alternate_created": False,
        "multi_candidate_canvas": False,
        "single_full_frame": True,
    }
    for prompt in expected:
        item = accounting.get(prompt)
        if not isinstance(item, dict):
            continue
        for field, required in exact_values.items():
            value = item.get(field)
            if type(value) is not type(required) or value != required:
                result["problems"].append(
                    f"{prompt}:{field}_must_equal_{str(required).lower()}"
                )
        if item.get("output_file") != f"{prompt}.png":
            result["problems"].append(f"{prompt}:output_file_mismatch")

    result["ok"] = not result["problems"]
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--stage", required=True)
    parser.add_argument("--dir", required=True, help="Directory containing PromptXX.png files")
    parser.add_argument("--expected", default="01-15", help="Example: 1-3, 01-15, or Prompt1,Prompt3")
    parser.add_argument("--job-card", help="Use required_set from a WCB job-card.json")
    parser.add_argument(
        "--allow-any-size",
        action="store_true",
        help="Allow any PNG dimensions; use when a later deterministic script owns resizing.",
    )
    parser.add_argument(
        "--production-manifest",
        help="Validate generation_accounting before allowing handoff",
    )
    parser.add_argument("--manifest", help="Output JSON path")
    args = parser.parse_args()

    root = Path(args.dir)
    if args.job_card:
        card = json.loads(Path(args.job_card).read_text(encoding="utf-8"))
        expected = parse_expected(",".join(card.get("required_set", [])))
        if card.get("job_id") != args.job_id:
            raise SystemExit("job-card job_id mismatch")
    else:
        card = None
        expected = parse_expected(args.expected)
    files = {prompt: check_png(root / f"{prompt}.png", args.allow_any_size) for prompt in expected}

    seen = [p for p in root.iterdir()] if root.exists() else []
    expected_names = {f"{prompt}.png" for prompt in expected}
    forbidden = [
        str(path)
        for path in seen
        if path.name not in expected_names and path.suffix.lower() != ".png"
    ]
    extra_png = [
        str(path)
        for path in seen
        if path.suffix.lower() == ".png"
        and not any(path.name == f"{prompt}.png" for prompt in expected)
    ]

    missing = [number for number, item in files.items() if item["problem"] == "missing"]
    wrong = {
        number: item
        for number, item in files.items()
        if item["exists"] and not item["ok"]
    }
    done = [number for number, item in files.items() if item["ok"]]
    generation_accounting = check_generation_accounting(
        args.production_manifest,
        args.job_id,
        expected,
    )
    ok = (
        not missing
        and not wrong
        and not forbidden
        and not extra_png
        and generation_accounting["ok"]
    )

    manifest = {
        "job_id": args.job_id,
        "stage": args.stage,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "directory": str(root),
        "expected": expected,
        "done": done,
        "missing": missing,
        "wrong": wrong,
        "forbidden_files": forbidden,
        "extra_png": extra_png,
        "generation_accounting": generation_accounting,
        "status": "PASS" if ok else "BLOCKED",
        "files": files,
    }

    output = Path(args.manifest) if args.manifest else root / "preflight-manifest.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({
        "status": manifest["status"],
        "job_id": args.job_id,
        "stage": args.stage,
        "done": f"{len(done)}/{len(expected)}",
        "missing": missing,
        "wrong": sorted(wrong),
        "forbidden_count": len(forbidden),
        "extra_png_count": len(extra_png),
        "generation_accounting_status": (
            "PASS"
            if generation_accounting["checked"] and generation_accounting["ok"]
            else "NOT_CHECKED"
            if not generation_accounting["checked"]
            else "BLOCKED"
        ),
        "manifest": str(output),
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
