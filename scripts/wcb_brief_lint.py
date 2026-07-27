#!/usr/bin/env python3
"""Validate WCB Brief encoding, resolved language, and per-image Cover fields."""

from __future__ import annotations

import argparse
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any


MOJIBAKE_MARKERS = ("�", "โ”", "โ€", "โ", "โ", "โ", "๐")
IMAGE_HEADER_RE = re.compile(r"^###\s+Image\s+([0-9]+)\b", re.MULTILINE)
TARGET_LANGUAGE_RE = re.compile(
    r"(?:^|\|)\s*Target Language:\s*([^|\r\n]+)",
    re.MULTILINE,
)
TARGET_COUNTRY_RE = re.compile(
    r"(?:^|\|)\s*Target Country:\s*([^|\r\n]+)",
    re.MULTILINE,
)
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
THAI_RE = re.compile(r"[\u0e00-\u0e7f]")
LATIN_RE = re.compile(r"[A-Za-z]")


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


def normalize_language(value: Any) -> str:
    text = str(value or "").strip().casefold()
    if not text:
        return ""
    if "จีน" in text or "chinese" in text or "mandarin" in text:
        return "chinese"
    if "ไทย" in text or text == "thai":
        return "thai"
    if "อังกฤษ" in text or "english" in text:
        return "english"
    return re.sub(r"\s+", " ", text)


def resolved_language(card: dict[str, Any]) -> str:
    direct = card.get("resolved_on_image_language")
    facts = card.get("state", {}).get("facts", {})
    return str(direct or facts.get("resolved_on_image_language") or "").strip()


def target_country(card: dict[str, Any]) -> str:
    direct = card.get("target_country")
    facts = card.get("state", {}).get("facts", {})
    return str(direct or facts.get("target_country") or "").strip()


def field_values(lines: list[str], field: str) -> list[str]:
    prefix = f"{field}:"
    return [line[len(prefix):].strip() for line in lines if line.startswith(prefix)]


def language_matches(value: str, language: str, *, alt: bool = False) -> bool:
    if not value:
        return False
    if alt:
        return bool(LATIN_RE.search(value)) and not THAI_RE.search(value) and not CJK_RE.search(value)
    normalized = normalize_language(language)
    if normalized == "chinese":
        return bool(CJK_RE.search(value))
    if normalized == "thai":
        return bool(THAI_RE.search(value))
    if normalized == "english":
        return bool(LATIN_RE.search(value)) and not THAI_RE.search(value) and not CJK_RE.search(value)
    return True


def lint(brief: Path, card: dict[str, Any]) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    try:
        text = brief.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        return {
            "status": "FINAL_BRIEF_LINT_BLOCKED",
            "brief": str(brief),
            "issues": [{"code": "BRIEF_UTF8_INVALID", "detail": str(exc)}],
        }

    for marker in MOJIBAKE_MARKERS:
        if marker in text:
            issues.append({"code": "BRIEF_MOJIBAKE", "marker": marker})

    resolved = resolved_language(card)
    country = target_country(card)
    if not resolved:
        issues.append({"code": "RESOLVED_LANGUAGE_MISSING"})
    if not country:
        issues.append({"code": "TARGET_COUNTRY_MISSING"})

    language_match = TARGET_LANGUAGE_RE.search(text)
    if language_match and normalize_language(language_match.group(1)) != normalize_language(resolved):
        issues.append({
            "code": "TARGET_LANGUAGE_CONFLICT",
            "brief_value": language_match.group(1).strip(),
            "resolved_value": resolved,
        })
    country_match = TARGET_COUNTRY_RE.search(text)
    if country_match and country and country_match.group(1).strip().casefold() != country.casefold():
        issues.append({
            "code": "TARGET_COUNTRY_CONFLICT",
            "brief_value": country_match.group(1).strip(),
            "job_card_value": country,
        })

    headers = list(IMAGE_HEADER_RE.finditer(text))
    expected_prompts = card.get("required_set", [])
    expected_numbers = [
        int(match.group(1))
        for prompt in expected_prompts
        if (match := re.fullmatch(r"Prompt([0-9]+)", str(prompt)))
    ]
    actual_numbers = [int(match.group(1)) for match in headers]
    if actual_numbers != expected_numbers:
        issues.append({
            "code": "IMAGE_SECTION_COVERAGE_MISMATCH",
            "expected": expected_numbers,
            "actual": actual_numbers,
        })

    preamble = text[:headers[0].start()] if headers else text
    if "Cover_ALT:" in preamble or "Cover_Caption:" in preamble:
        issues.append({"code": "GLOBAL_COVER_PAIR_FORBIDDEN"})

    metadata: dict[str, dict[str, str]] = {}
    for index, header in enumerate(headers):
        number = int(header.group(1))
        end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
        block = text[header.start():end]
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        while lines and lines[-1] == "---":
            lines.pop()
        alts = field_values(lines, "Cover_ALT")
        captions = field_values(lines, "Cover_Caption")
        prompt = f"Prompt{number}"
        if len(alts) != 1 or not alts[0]:
            issues.append({"code": "COVER_ALT_INVALID", "prompt": prompt, "count": len(alts)})
        if len(captions) != 1 or not captions[0]:
            issues.append({"code": "COVER_CAPTION_INVALID", "prompt": prompt, "count": len(captions)})
        if len(lines) < 2 or not lines[-2].startswith("Cover_ALT:") or not lines[-1].startswith("Cover_Caption:"):
            issues.append({"code": "COVER_FIELDS_NOT_AT_IMAGE_END", "prompt": prompt})
        if alts and alts[0] and not language_matches(alts[0], "English", alt=True):
            issues.append({"code": "COVER_ALT_NOT_ENGLISH", "prompt": prompt})
        if captions and captions[0] and resolved and not language_matches(captions[0], resolved):
            issues.append({
                "code": "COVER_CAPTION_LANGUAGE_MISMATCH",
                "prompt": prompt,
                "resolved_language": resolved,
            })
        if alts and captions:
            metadata[prompt] = {"Cover_ALT": alts[0], "Cover_Caption": captions[0]}

    final_lines = [line.strip() for line in text.splitlines() if line.strip()]
    if (
        len(final_lines) < 2
        or not final_lines[-2].startswith("Cover_ALT:")
        or not final_lines[-1].startswith("Cover_Caption:")
    ):
        issues.append({"code": "FINAL_TWO_LINES_NOT_LAST_IMAGE_COVER_FIELDS"})

    return {
        "status": "PASS" if not issues else "FINAL_BRIEF_LINT_BLOCKED",
        "brief": str(brief),
        "job_id": card.get("job_id"),
        "target_country": country,
        "resolved_on_image_language": resolved,
        "image_count": len(headers),
        "metadata_by_prompt": metadata,
        "issues": issues,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--brief", required=True)
    parser.add_argument("--job-card", required=True)
    parser.add_argument("--output")
    args = parser.parse_args()

    brief = Path(args.brief).resolve()
    card = load_json(Path(args.job_card).resolve())
    result = lint(brief, card)
    if args.output:
        atomic_json(Path(args.output).resolve(), result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
