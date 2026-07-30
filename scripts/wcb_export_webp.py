#!/usr/bin/env python3
"""CLI backend for WCB WebP export.

The production workflow should call the MCP tool `wcb_export_final_webp`.
This script remains useful for local testing and fallback.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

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


def job_identity_sha256(card: dict[str, Any]) -> str:
    identity = {
        key: card.get(key)
        for key in (
            "schema_version",
            "workflow_version",
            "job_id",
            "job_type",
            "run_group_id",
            "required_set",
            "route_plan",
            "source_folder",
            "source_folders",
            "source_prompt_paths",
        )
    }
    encoded = json.dumps(
        identity,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def record_prompt_exports(
    card_path: Path,
    guard: dict[str, Any],
    guard_path: Path,
    results: list[dict[str, Any]],
    manifest_path: Path,
) -> None:
    lock_path = card_path.with_suffix(".lock")
    with lock_path.open("a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        card = load_object(card_path, "job card")
        if job_identity_sha256(card) != guard.get("job_identity_sha256"):
            raise SystemExit("job identity changed after WebP export guard approval")
        state = card.setdefault("state", {})
        facts = state.setdefault("facts", {})
        delivery = facts.get("prompt_delivery")
        if not isinstance(delivery, dict):
            delivery = {}
        items = delivery.get("items")
        if not isinstance(items, dict):
            items = {}
        final_webps = [
            str(value)
            for value in facts.get("final_webps", [])
            if value
        ] if isinstance(facts.get("final_webps"), list) else []
        result_by_prompt = {
            str(row.get("prompt")): row
            for row in results
            if row.get("status") == "PASS" and row.get("prompt")
        }
        for prompt, row in result_by_prompt.items():
            previous = items.get(prompt, {})
            if not isinstance(previous, dict):
                previous = {}
            target = str(Path(str(row["target"])).resolve())
            items[prompt] = {
                **previous,
                "status": "EXPORTED",
                "webp_path": target,
                "webp_sha256": sha256_file(Path(target)),
                "source_sha256": str(row.get("source_sha256") or ""),
                "export_manifest": str(manifest_path.resolve()),
                "export_guard": str(guard_path.resolve()),
                "export_batch_id": str(guard.get("export_batch_id") or ""),
            }
            if target not in final_webps:
                final_webps.append(target)
        required = [str(value) for value in card.get("required_set", [])]
        exported = sorted(
            prompt
            for prompt, row in items.items()
            if isinstance(row, dict) and row.get("status") == "EXPORTED"
        )
        delivery.update({
            "items": items,
            "exported_prompts": exported,
            "export_ready_prompts": sorted(
                prompt
                for prompt, row in items.items()
                if isinstance(row, dict)
                and row.get("status") == "QC_PASS_READY_FOR_WEBP_EXPORT"
            ),
            "repair_pending_prompts": sorted(
                prompt
                for prompt, row in items.items()
                if isinstance(row, dict) and row.get("status") == "REPAIR_REQUIRED"
            ),
            "stopped_prompts": sorted(
                prompt
                for prompt, row in items.items()
                if isinstance(row, dict)
                and row.get("status") == "STOP_BRIEF_REQUIRED"
            ),
            "status": (
                "ALL_PROMPTS_EXPORTED"
                if set(required).issubset(exported)
                else "PARTIAL_EXPORT_IN_PROGRESS"
            ),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })
        facts["prompt_delivery"] = delivery
        facts["final_webps"] = final_webps
        facts["final_images"] = len(exported)
        facts["webp_export_status"] = (
            "PASS"
            if set(required).issubset(exported)
            else "PARTIAL_IN_PROGRESS"
        )
        atomic_json(card_path, card)
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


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
    item["source_sha256"] = sha256_file(source)
    item["target_sha256"] = sha256_file(target)
    return item


def existing_export(
    card: dict[str, Any],
    prompt: str,
    source: Path,
    target: Path,
) -> dict[str, Any] | None:
    delivery = (
        card.get("state", {})
        .get("facts", {})
        .get("prompt_delivery", {})
    )
    items = delivery.get("items", {}) if isinstance(delivery, dict) else {}
    row = items.get(prompt) if isinstance(items, dict) else None
    if not isinstance(row, dict) or row.get("status") != "EXPORTED":
        return None
    if str(Path(str(row.get("webp_path") or "")).resolve()) != str(target):
        return None
    if not target.is_file() or row.get("webp_sha256") != sha256_file(target):
        return None
    return {
        "source": str(source),
        "target": str(target),
        "quality": None,
        "status": "REUSED",
        "dimensions": list(CANVAS),
        "problem": None,
        "source_sha256": sha256_file(source),
        "target_sha256": sha256_file(target),
    }


def load_existing_manifest(
    manifest_path: Path,
    *,
    job_id: str,
    guard_path: Path,
) -> dict[str, Any] | None:
    if not manifest_path.is_file():
        return None
    manifest = load_object(manifest_path, "existing WebP export manifest")
    if (
        manifest.get("job_id") != job_id
        or manifest.get("guard_sha256") != sha256_file(guard_path)
        or manifest.get("status") != "PASS"
    ):
        raise SystemExit(
            f"immutable WebP export manifest collision: {manifest_path}"
        )
    for row in manifest.get("results", []):
        if not isinstance(row, dict):
            raise SystemExit("existing WebP export manifest has invalid results")
        source = Path(str(row.get("source") or "")).resolve()
        target = Path(str(row.get("target") or "")).resolve()
        if (
            not source.is_file()
            or row.get("source_sha256") != sha256_file(source)
        ):
            raise SystemExit(f"guarded source checksum changed: {source}")
        if (
            row.get("status") not in {"PASS", "REUSED"}
            or not target.is_file()
            or row.get("target_sha256") != sha256_file(target)
        ):
            raise SystemExit("existing WebP export no longer matches its manifest")
    return manifest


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
    if guard.get("job_identity_sha256") != job_identity_sha256(card):
        raise SystemExit("job identity changed after WebP export guard approval")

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
    output_dir = Path(args.output_dir).resolve()
    manifest_path = Path(args.manifest).resolve()
    existing_manifest = load_existing_manifest(
        manifest_path,
        job_id=args.job_id,
        guard_path=guard_path,
    )
    if existing_manifest is not None:
        record_prompt_exports(
            card_path,
            guard,
            guard_path,
            existing_manifest["results"],
            manifest_path,
        )
        print(json.dumps({
            "status": "ALREADY_EXPORTED",
            "job_id": args.job_id,
            "count": len(existing_manifest["results"]),
            "manifest": str(manifest_path),
        }, ensure_ascii=False))
        return 0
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
    results = []
    for source in sorted(approved_by_source):
        try:
            source.relative_to(input_dir)
        except ValueError as exc:
            raise SystemExit(
                f"guarded source is outside input directory: {source}"
            ) from exc
        approved = approved_by_source[source]
        if not source.is_file():
            raise SystemExit(f"guarded source is missing: {source}")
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
        prompt = str(approved.get("prompt") or "")
        converted = existing_export(card, prompt, source, target)
        if converted is None:
            if target.exists():
                raise SystemExit(
                    f"target exists without matching export evidence: {target}"
                )
            converted = convert_one(source, target, args.quality)
        converted["prompt"] = prompt
        results.append(converted)

    status = (
        "PASS"
        if results
        and all(item["status"] in {"PASS", "REUSED"} for item in results)
        else "EXPORT_BLOCKED"
    )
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
        "export_batch_id": guard.get("export_batch_id"),
        "results": results,
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(manifest_path, manifest)
    if status == "PASS":
        record_prompt_exports(
            card_path,
            guard,
            guard_path,
            results,
            manifest_path,
        )

    print(json.dumps({
        "status": status,
        "job_id": args.job_id,
        "count": len(results),
        "manifest": str(manifest_path),
    }, ensure_ascii=False))
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
