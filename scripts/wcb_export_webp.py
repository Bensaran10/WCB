#!/usr/bin/env python3
"""CLI backend for WCB WebP export.

The production workflow should call the MCP tool `wcb_export_final_webp`.
This script remains useful for local testing and fallback.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image


CANVAS = (1024, 576)
WEBP_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.webp$")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_object(path: Path, label: str) -> dict:
    if not path.is_file():
        raise SystemExit(f"{label} is missing: {path}")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise SystemExit(f"{label} must be a JSON object")
    return value


def convert_one(source: Path, target: Path, quality: int) -> dict:
    item = {
        "source": str(source),
        "target": str(target),
        "quality": quality,
        "status": "BLOCKED",
        "dimensions": None,
        "problem": None,
    }
    if not source.exists():
        item["problem"] = "missing_source"
        return item
    if source.suffix.lower() != ".png":
        item["problem"] = "source_not_png"
        return item

    with Image.open(source) as image:
        if image.size != CANVAS:
            item["dimensions"] = [image.width, image.height]
            item["problem"] = "wrong_source_size"
            return item
        target.parent.mkdir(parents=True, exist_ok=True)
        image.convert("RGB").save(target, "WEBP", quality=quality, method=6)

    with Image.open(target) as verify:
        item["dimensions"] = [verify.width, verify.height]
        if verify.size != CANVAS:
            item["problem"] = "wrong_target_size"
            return item
        if verify.format != "WEBP":
            item["problem"] = "target_not_webp"
            return item

    item["status"] = "PASS"
    return item


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--job-card", required=True)
    parser.add_argument("--guard", required=True)
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--workspace", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--quality", type=int, default=95)
    parser.add_argument("--manifest", required=True)
    parser.add_argument(
        "--name-map",
        help="JSON object mapping source PNG filename or stem to final WebP filename.",
    )
    args = parser.parse_args()

    if not 1 <= args.quality <= 100:
        raise SystemExit("--quality must be 1-100")

    workspace = Path(args.workspace).resolve()
    card_path = Path(args.job_card).resolve()
    card = load_object(card_path, "job card")
    guard_path = Path(args.guard).resolve()
    guard = load_object(guard_path, "WebP export guard")
    if card.get("job_id") != args.job_id or guard.get("job_id") != args.job_id:
        raise SystemExit("job-id/job-card/guard mismatch")
    expected_card_path = (
        workspace
        / "jobs/Project Manager/Report ประจำวัน"
        / args.job_id
        / "job-card.json"
    ).resolve()
    if card_path != expected_card_path:
        raise SystemExit(f"job card is not canonical: {expected_card_path}")
    if guard.get("status") != "WEBP_EXPORT_GUARD_PASS":
        raise SystemExit("WebP export guard is not PASS")
    if guard.get("workflow_version") != card.get("workflow_version"):
        raise SystemExit("job-card/guard RULE_VERSION_MISMATCH")
    if guard.get("job_card_sha256") != sha256_file(card_path):
        raise SystemExit("job card changed after WebP export guard approval")

    input_dir = Path(args.input_dir).resolve()
    guard_input_raw = guard.get("input_dir")
    if not isinstance(guard_input_raw, str) or not guard_input_raw:
        raise SystemExit("WebP export guard input_dir is missing")
    guard_input = Path(guard_input_raw)
    guard_input = (
        guard_input.resolve()
        if guard_input.is_absolute()
        else (workspace / guard_input).resolve()
    )
    if input_dir != guard_input:
        raise SystemExit("input-dir does not match the WebP export guard")
    output_dir = Path(args.output_dir)
    approved_items = guard.get("approved_items")
    if not isinstance(approved_items, list) or not approved_items:
        raise SystemExit("WebP export guard has no approved items")
    approved_by_source = {}
    guard_name_map = {}
    for row in approved_items:
        if not isinstance(row, dict):
            raise SystemExit("invalid WebP export guard item")
        raw_source = row.get("source")
        if not isinstance(raw_source, str) or not raw_source:
            raise SystemExit("WebP export guard source is missing")
        source = Path(raw_source)
        source = (
            source.resolve()
            if source.is_absolute()
            else (workspace / source).resolve()
        )
        if source in approved_by_source:
            raise SystemExit(f"duplicate guarded source: {source}")
        approved_by_source[source] = row
        guard_name_map[source.name] = row.get("final_webp_filename")

    name_map = json.loads(args.name_map) if args.name_map else guard_name_map
    if not isinstance(name_map, dict):
        raise SystemExit("--name-map must be a JSON object")
    if name_map != guard_name_map:
        raise SystemExit("--name-map must exactly match guard-approved final filenames")
    actual_sources = sorted(input_dir.glob("*.png"))
    if set(actual_sources) != set(approved_by_source):
        raise SystemExit("input PNG set does not match the WebP export guard")
    results = []
    for source in actual_sources:
        approved = approved_by_source[source]
        if sha256_file(source) != approved.get("sha256"):
            raise SystemExit(f"guarded source checksum changed: {source}")
        mapped = name_map.get(source.name, name_map.get(source.stem))
        if mapped is not None:
            if not isinstance(mapped, str) or Path(mapped).name != mapped or not WEBP_RE.fullmatch(mapped):
                raise SystemExit(f"invalid mapped WebP filename for {source.name}: {mapped!r}")
            target_name = mapped
        else:
            target_name = f"{source.stem}.webp"
        target = output_dir / target_name
        results.append(convert_one(source, target, args.quality))

    status = "PASS" if results and all(item["status"] == "PASS" for item in results) else "EXPORT_BLOCKED"
    manifest = {
        "job_id": args.job_id,
        "status": status,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "input_dir": str(input_dir),
        "output_dir": str(output_dir),
        "quality": args.quality,
        "expected_format": "webp",
        "guard": str(guard_path),
        "guard_sha256": sha256_file(guard_path),
        "results": results,
    }
    manifest_path = Path(args.manifest)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(json.dumps({
        "status": status,
        "job_id": args.job_id,
        "count": len(results),
        "manifest": str(manifest_path),
    }, ensure_ascii=False))
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
