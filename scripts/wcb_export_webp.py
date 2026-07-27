#!/usr/bin/env python3
"""CLI backend for WCB WebP export.

The production workflow should call the MCP tool `wcb_export_final_webp`.
This script remains useful for local testing and fallback.
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image


CANVAS = (1024, 576)
WEBP_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.webp$")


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
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--quality", type=int, default=95)
    parser.add_argument("--manifest", required=True)
    parser.add_argument(
        "--name-map",
        help="JSON object mapping source PNG filename or stem to final WebP filename.",
    )
    args = parser.parse_args()

    if not 1 <= args.quality <= 100:
        raise SystemExit("--quality must be 1-100")

    input_dir = Path(args.input_dir)
    output_dir = Path(args.output_dir)
    name_map = json.loads(args.name_map) if args.name_map else {}
    if not isinstance(name_map, dict):
        raise SystemExit("--name-map must be a JSON object")
    results = []
    for source in sorted(input_dir.glob("*.png")):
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
