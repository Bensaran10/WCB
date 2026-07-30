#!/usr/bin/env python3
"""Validate and normalize checksum-bound, defect-specific repair orders."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any


SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
GENERIC_ONLY = {
    "fix",
    "fix it",
    "fix this",
    "improve",
    "improve it",
    "make it better",
    "make it match",
    "match reference",
    "match the reference",
    "match the reference better",
    "regenerate",
    "repair",
    "repair it",
    "แก้",
    "แก้ไข",
    "แก้ให้ดีขึ้น",
    "ทำให้ดีขึ้น",
}


class RepairBriefError(ValueError):
    pass


def _text(value: Any) -> str:
    return str(value or "").strip()


def _string_list(value: Any, label: str) -> list[str]:
    if not isinstance(value, list) or not value:
        raise RepairBriefError(f"{label} must be a non-empty array")
    normalized = [_text(item) for item in value]
    if any(not item for item in normalized):
        raise RepairBriefError(f"{label} contains a blank item")
    return normalized


def _bbox(value: Any) -> list[float] | dict[str, float] | None:
    if isinstance(value, list) and len(value) == 4:
        if any(isinstance(item, bool) or not isinstance(item, (int, float)) for item in value):
            return None
        if float(value[2]) <= 0 or float(value[3]) <= 0:
            return None
        return [float(item) for item in value]
    if isinstance(value, dict):
        keys = ("x", "y", "width", "height")
        if any(
            key not in value
            or isinstance(value[key], bool)
            or not isinstance(value[key], (int, float))
            for key in keys
        ):
            return None
        if float(value["width"]) <= 0 or float(value["height"]) <= 0:
            return None
        return {key: float(value[key]) for key in keys}
    return None


def _same_path(left: str, right: str, workspace: Path | None) -> bool:
    if not left or not right:
        return False
    if workspace is None:
        return Path(left) == Path(right)

    def resolve(raw: str) -> Path:
        path = Path(raw)
        return path.resolve() if path.is_absolute() else (workspace / path).resolve()

    return resolve(left) == resolve(right)


def normalize_repair_row(
    row: dict[str, Any],
    *,
    prompt: str,
    expected_image_path: str | None = None,
    expected_image_sha256: str | None = None,
    workspace: Path | None = None,
) -> dict[str, Any]:
    if not isinstance(row, dict):
        raise RepairBriefError("repair row must be an object")
    if _text(row.get("prompt")) != prompt:
        raise RepairBriefError(f"{prompt}: repair row Prompt mismatch")

    delta_brief = _text(row.get("delta_brief"))
    if not delta_brief or delta_brief.casefold() in GENERIC_ONLY:
        raise RepairBriefError(f"{prompt}: delta_brief is missing or generic")

    raw_defects = row.get("defects")
    if raw_defects is None:
        raw_defects = row.get("critical_defects")
    if not isinstance(raw_defects, list) or len(raw_defects) != 1:
        raise RepairBriefError(
            f"{prompt}: exactly one structured defect is required per repair row"
        )
    raw_defect = raw_defects[0]
    if not isinstance(raw_defect, dict):
        raise RepairBriefError(f"{prompt}: defect must be an object")

    code = _text(raw_defect.get("code"))
    actual = _text(raw_defect.get("actual") or raw_defect.get("observed"))
    expected = _text(raw_defect.get("expected") or raw_defect.get("correction"))
    if not code:
        raise RepairBriefError(f"{prompt}: defect code is required")
    if not actual:
        raise RepairBriefError(f"{prompt}: defect actual/observed value is required")
    if not expected:
        raise RepairBriefError(f"{prompt}: defect expected correction is required")

    normalized_bbox = _bbox(raw_defect.get("bbox"))
    area = _text(raw_defect.get("area"))
    location_reason = _text(raw_defect.get("location_not_applicable_reason"))
    if normalized_bbox is None and not area and not location_reason:
        raise RepairBriefError(
            f"{prompt}: defect bbox/area or location_not_applicable_reason is required"
        )

    rejected_path = _text(row.get("rejected_image_path"))
    rejected_sha = _text(
        row.get("rejected_image_sha256") or row.get("image_sha256")
    ).lower()
    if not rejected_path:
        raise RepairBriefError(f"{prompt}: rejected_image_path is required")
    if not SHA256_RE.fullmatch(rejected_sha):
        raise RepairBriefError(f"{prompt}: rejected image sha256 is invalid")
    if expected_image_path and not _same_path(
        rejected_path,
        expected_image_path,
        workspace,
    ):
        raise RepairBriefError(f"{prompt}: rejected image path does not match quota")
    if expected_image_sha256 and rejected_sha != expected_image_sha256:
        raise RepairBriefError(f"{prompt}: rejected image sha256 does not match quota")

    preserve = _string_list(
        row.get("preserve_passed_elements"),
        f"{prompt}: preserve_passed_elements",
    )
    repair_scope = _text(row.get("repair_scope"))
    if not repair_scope:
        raise RepairBriefError(f"{prompt}: repair_scope is required")

    defect = {
        "code": code,
        "actual": actual,
        "expected": expected,
    }
    if normalized_bbox is not None:
        defect["bbox"] = normalized_bbox
    if area:
        defect["area"] = area
    if location_reason:
        defect["location_not_applicable_reason"] = location_reason
    for key in ("notes", "source_aspect_ratio"):
        if key in raw_defect:
            defect[key] = raw_defect[key]

    return {
        "prompt": prompt,
        "delta_brief": delta_brief,
        "defects": [defect],
        "rejected_image_path": rejected_path,
        "rejected_image_sha256": rejected_sha,
        "preserve_passed_elements": preserve,
        "repair_scope": repair_scope,
        **{
            key: row[key]
            for key in ("score", "score_breakdown", "reference_comparison")
            if key in row
        },
    }
