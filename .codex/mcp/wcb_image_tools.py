#!/usr/bin/env python3
"""Small MCP server for WCB image utilities.

Provides WebP export/verification tools over stdio JSON-RPC.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image


CANVAS = (1024, 576)


def respond(message_id: Any, result: dict | None = None, error: dict | None = None) -> None:
    payload: dict[str, Any] = {"jsonrpc": "2.0", "id": message_id}
    if error is not None:
        payload["error"] = error
    else:
        payload["result"] = result or {}
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def text_result(data: dict) -> dict:
    return {
        "content": [
            {
                "type": "text",
                "text": json.dumps(data, ensure_ascii=False, indent=2),
            }
        ],
        "structuredContent": data,
    }


def convert_one(source: Path, target: Path, quality: int, expected_size: tuple[int, int]) -> dict:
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
        item["dimensions"] = [image.width, image.height]
        if image.size != expected_size:
            item["problem"] = "wrong_source_size"
            return item
        target.parent.mkdir(parents=True, exist_ok=True)
        image.convert("RGB").save(target, "WEBP", quality=quality, method=6)

    with Image.open(target) as verify:
        if verify.format != "WEBP":
            item["problem"] = "target_not_webp"
            return item
        if verify.size != expected_size:
            item["dimensions"] = [verify.width, verify.height]
            item["problem"] = "wrong_target_size"
            return item

    item["status"] = "PASS"
    return item


def export_final_webp(arguments: dict) -> dict:
    job_id = arguments["job_id"]
    input_dir = Path(arguments["input_dir"]).expanduser().resolve()
    output_dir = Path(arguments["output_dir"]).expanduser().resolve()
    quality = int(arguments.get("quality", 95))
    manifest_path = Path(arguments.get("manifest_path") or output_dir / "webp-export-manifest.json").expanduser().resolve()
    width = int(arguments.get("width", CANVAS[0]))
    height = int(arguments.get("height", CANVAS[1]))
    expected_size = (width, height)

    if not 1 <= quality <= 100:
        raise ValueError("quality must be 1-100")
    if not input_dir.exists():
        raise FileNotFoundError(f"input_dir not found: {input_dir}")

    results = []
    for source in sorted(input_dir.glob("*.png")):
        target = output_dir / f"{source.stem}.webp"
        results.append(convert_one(source, target, quality, expected_size))

    final_pngs = sorted(str(path) for path in output_dir.glob("*.png")) if output_dir.exists() else []
    status = "PASS" if results and all(item["status"] == "PASS" for item in results) and not final_pngs else "EXPORT_BLOCKED"
    manifest = {
        "job_id": job_id,
        "status": status,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "input_dir": str(input_dir),
        "output_dir": str(output_dir),
        "quality": quality,
        "expected_format": "webp",
        "expected_dimensions": [width, height],
        "final_pngs_forbidden": final_pngs,
        "webp_paths": [item["target"] for item in results if item["status"] == "PASS"],
        "results": results,
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest["manifest_path"] = str(manifest_path)
    return manifest


def verify_webp(arguments: dict) -> dict:
    path = Path(arguments["path"]).expanduser().resolve()
    width = int(arguments.get("width", CANVAS[0]))
    height = int(arguments.get("height", CANVAS[1]))
    result = {
        "path": str(path),
        "status": "BLOCKED",
        "format": None,
        "dimensions": None,
        "problem": None,
    }
    if not path.exists():
        result["problem"] = "missing_file"
        return result
    with Image.open(path) as image:
        result["format"] = image.format
        result["dimensions"] = [image.width, image.height]
        if image.format != "WEBP":
            result["problem"] = "not_webp"
            return result
        if image.size != (width, height):
            result["problem"] = "wrong_size"
            return result
    result["status"] = "PASS"
    return result


TOOLS = [
    {
        "name": "wcb_export_final_webp",
        "description": "Convert QC-approved WCB PNG images in input_dir to verified WebP-only output_dir and write a manifest.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "input_dir": {"type": "string"},
                "output_dir": {"type": "string"},
                "quality": {"type": "integer", "default": 95, "minimum": 1, "maximum": 100},
                "manifest_path": {"type": "string"},
                "width": {"type": "integer", "default": 1024},
                "height": {"type": "integer", "default": 576},
            },
            "required": ["job_id", "input_dir", "output_dir"],
        },
    },
    {
        "name": "wcb_verify_webp",
        "description": "Verify one WebP file opens and matches expected WCB dimensions.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "width": {"type": "integer", "default": 1024},
                "height": {"type": "integer", "default": 576},
            },
            "required": ["path"],
        },
    },
]


def handle(message: dict) -> None:
    method = message.get("method")
    message_id = message.get("id")
    try:
        if method == "initialize":
            respond(message_id, {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "wcb_image_tools", "version": "1.0.0"},
            })
        elif method == "tools/list":
            respond(message_id, {"tools": TOOLS})
        elif method == "tools/call":
            params = message.get("params", {})
            name = params.get("name")
            arguments = params.get("arguments") or {}
            if name == "wcb_export_final_webp":
                respond(message_id, text_result(export_final_webp(arguments)))
            elif name == "wcb_verify_webp":
                respond(message_id, text_result(verify_webp(arguments)))
            else:
                respond(message_id, error={"code": -32601, "message": f"Unknown tool: {name}"})
        elif method and method.startswith("notifications/"):
            return
        else:
            respond(message_id, error={"code": -32601, "message": f"Unknown method: {method}"})
    except Exception as exc:
        respond(message_id, error={"code": -32000, "message": str(exc)})


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            handle(json.loads(line))
        except Exception as exc:
            respond(None, error={"code": -32700, "message": str(exc)})


if __name__ == "__main__":
    main()
