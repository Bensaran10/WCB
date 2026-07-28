#!/usr/bin/env python3
"""Prepare a fast WCB queue without dispatching multiple jobs to one station.

This helper does filesystem-only PM work:
- discover job packages under an input batch root
- initialize missing job cards
- stage Agent01 input
- write a queue manifest
- print exactly one next dispatch payload when the target station is free

It does not send Codex thread messages. PM still wakes the station once.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/wcb_factory.json"
PM_REPORT_ROOT = ROOT / "jobs/Project Manager/Report ประจำวัน"
PM_DISPATCH_ROOT = ROOT / "jobs/Project Manager/Dispatch"
TERMINAL_STATUSES = {"FINAL_DONE", "BLOCKED", "STOP"}
LANGUAGE_LABELS = {
    "จีน (ตัวย่อ)": "Simplified Chinese",
    "จีน (ตัวเต็ม)": "Traditional Chinese",
    "ฮินดี (อักษรเทวนาครี)": "Hindi (Devanagari)",
    "อินโดนีเซีย (อักษรโรมัน)": "Indonesian (Latin)",
    "ญี่ปุ่น (คันจิ)": "Japanese (Kanji)",
    "อุรดู (อักษรอาหรับ)": "Urdu (Arabic script)",
    "เบงกาลี": "Bengali",
    "ตุรกี": "Turkish",
    "ฟิลิปปินส์ (ตากาล็อก)": "Filipino (Tagalog)",
    "เกาหลี (ฮันกึล)": "Korean (Hangul)",
    "ไทย": "Thai",
    "อาหรับ": "Arabic",
    "มาเลย์ (อักษรโรมัน)": "Malay (Latin)",
    "อังกฤษ": "English",
    "ฮีบรู": "Hebrew",
    "อุซเบก (อักษรโรมัน)": "Uzbek (Latin)",
    "คาซัค (อักษรซีริลลิก)": "Kazakh (Cyrillic)",
    "สิงหล": "Sinhala",
    "พัชโต/ดารี (อักษรอาหรับ)": "Pashto/Dari (Arabic script)",
    "เนปาล": "Nepali",
    "พม่า": "Burmese",
    "เขมร": "Khmer",
    "อาเซอร์ไบจาน": "Azerbaijani",
    "ทาจิก (อักษรซีริลลิก)": "Tajik (Cyrillic)",
    "ลาว": "Lao",
    "คีร์กีซ (อักษรซีริลลิก)": "Kyrgyz (Cyrillic)",
    "มองโกเลีย (อักษรซีริลลิก)": "Mongolian (Cyrillic)",
    "จอร์เจีย": "Georgian",
    "มาเลย์/อังกฤษ": "Malay/English",
    "อังกฤษ/สวาฮีลี": "English/Swahili",
    "อัมฮาริก": "Amharic",
    "สวาฮีลี/อังกฤษ": "Swahili/English",
    "โปรตุเกส": "Portuguese",
    "ฝรั่งเศส": "French",
    "มาลากาซี": "Malagasy",
    "คินยาร์วันดา/อังกฤษ/ฝรั่งเศส": "Kinyarwanda/English/French",
    "สวาซี (Swazi)": "Swazi",
    "รัสเซีย (อักษรซีริลลิก)": "Russian (Cyrillic)",
    "เซอร์เบีย (อักษรซีริลลิก)": "Serbian (Cyrillic)",
    "สเปน": "Spanish",
}


@dataclass
class Package:
    folder: Path
    job_id: str
    brief: Path
    prompt: Path
    locked_filename: str | None
    target_country: str | None
    on_image_language: str | None


def load_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"JSON object required: {path}")
    return value


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def extract_job_id(brief_text: str, fallback: str) -> str:
    match = re.search(r"(?im)^Job ID:\s*([A-Za-z0-9_.-]+)\s*$", brief_text)
    return match.group(1).strip() if match else fallback


def extract_locked_filename(brief_text: str) -> str | None:
    patterns = [
        r"(?i)Filename:\*\*\s*`([^`]+\.webp)`",
        r"(?i)Filename:\s*`([^`]+\.webp)`",
        r"(?i)filename\s+`([^`]+\.webp)`",
    ]
    for pattern in patterns:
        match = re.search(pattern, brief_text)
        if match:
            return match.group(1).strip()
    return None


def extract_target_country(brief_text: str) -> str | None:
    match = re.search(r"(?im)^Target Country:\s*(.+?)\s*$", brief_text)
    if not match:
        return None
    country = match.group(1).strip()
    return country or None


def load_country_language_map(path: Path) -> dict[str, str]:
    mapping: dict[str, str] = {}
    if not path.is_file():
        return mapping
    for line in read_text(path).splitlines():
        parts = [part.strip() for part in line.strip().strip("|").split("|")]
        if len(parts) != 2 or parts[0] in {"ชื่อประเทศ", "---"}:
            continue
        mapping[parts[0]] = LANGUAGE_LABELS.get(parts[1], parts[1])
    return mapping


def discover_packages(batch_root: Path, config: dict[str, Any]) -> list[Package]:
    packages: list[Package] = []
    policy = config.get("target_language_policy", {})
    country_map = load_country_language_map(Path(policy.get("country_language_map_path", "")))
    defaults = policy.get("default_country_language", {})
    for brief in sorted(batch_root.rglob("brief.md")):
        folder = brief.parent
        prompt = folder / "prompt.md"
        if not prompt.is_file():
            continue
        brief_text = read_text(brief)
        target_country = extract_target_country(brief_text)
        on_image_language = None
        if target_country:
            on_image_language = country_map.get(target_country) or defaults.get(target_country)
        packages.append(
            Package(
                folder=folder,
                job_id=extract_job_id(brief_text, folder.name),
                brief=brief,
                prompt=prompt,
                locked_filename=extract_locked_filename(brief_text),
                target_country=target_country,
                on_image_language=on_image_language,
            )
        )
    return packages


def card_path(job_id: str) -> Path:
    return PM_REPORT_ROOT / job_id / "job-card.json"


def load_card(job_id: str) -> dict[str, Any] | None:
    path = card_path(job_id)
    return load_json(path) if path.is_file() else None


def state_status(card: dict[str, Any] | None) -> str | None:
    if not card:
        return None
    state = card.get("state", {})
    return str(state.get("status") or "")


def is_completed_source(job_id: str) -> bool:
    return (ROOT / "Prompt ทำแล้ว" / job_id).exists()


def init_job(pkg: Package, job_type: str, required_set: str, dry_run: bool, test_run: bool) -> str:
    existing = load_card(pkg.job_id)
    if existing:
        return "existing_card"
    if is_completed_source(pkg.job_id):
        return "already_completed_source"
    if dry_run:
        return "would_init"
    rel_folder = str(pkg.folder.relative_to(ROOT)) if pkg.folder.is_absolute() else str(pkg.folder)
    rel_prompt = str(pkg.prompt.relative_to(ROOT)) if pkg.prompt.is_absolute() else str(pkg.prompt)
    command = [
        "python3",
        "scripts/wcb_job_state.py",
        "init",
        "--job-id",
        pkg.job_id,
        "--job-type",
        job_type,
        "--run-mode",
        "NORMAL_RUN",
        "--required-set",
        required_set,
        "--target-country",
        pkg.target_country or "",
        "--resolved-on-image-language",
        pkg.on_image_language or "",
        "--source-folder",
        rel_folder,
        "--source-prompt",
        rel_prompt,
    ]
    if test_run:
        command.append("--test-run")
    subprocess.run(
        command,
        cwd=ROOT,
        check=True,
    )
    return "initialized"


def stage_agent01(pkg: Package, config: dict[str, Any], dry_run: bool) -> str:
    input_root = ROOT / config["station_input_roots"]["Agent01"]
    target = input_root / pkg.job_id
    if target.exists():
        return "existing_stage"
    if is_completed_source(pkg.job_id):
        return "skip_completed_source"
    if dry_run:
        return "would_stage"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(pkg.folder, target)
    return "staged"


def station_busy(station: str) -> dict[str, str] | None:
    if not PM_REPORT_ROOT.exists():
        return None
    for path in sorted(PM_REPORT_ROOT.glob("*/job-card.json")):
        try:
            card = load_json(path)
        except (OSError, json.JSONDecodeError, ValueError):
            continue
        state = card.get("state", {})
        status = str(state.get("status") or "")
        current = str(state.get("current_station") or "")
        if current != station or status in TERMINAL_STATUSES:
            continue
        if status == "READY":
            continue
        return {
            "job_id": str(card.get("job_id") or path.parent.name),
            "status": status,
            "current_station": current,
        }
    return None


def next_ready_job(job_ids: list[str], station: str) -> dict[str, Any] | None:
    for job_id in job_ids:
        card = load_card(job_id)
        if not card:
            continue
        state = card.get("state", {})
        if state.get("status") == "READY" and state.get("current_station") == station:
            return {"job_id": job_id, "card": card}
    return None


def write_dispatch_note(pkg: Package, config: dict[str, Any], dry_run: bool) -> Path:
    version = config.get("workflow_version")
    staged_input = ROOT / config["station_input_roots"]["Agent01"] / pkg.job_id
    result_path = ROOT / "jobs/Prompt checker/output" / pkg.job_id / "station-result.json"
    note = PM_DISPATCH_ROOT / f"{pkg.job_id}-to-agent01.md"
    content = [
        f"job_id: {pkg.job_id}",
        "job_type: news",
        f"workflow_version: {version}",
        "route: Agent01 -> Agent05 -> RESIZE_SCRIPT -> Agent06 -> Agent07 -> Agent04 -> MCP_WEBP_EXPORT -> PM_FINAL",
        "",
        f"job-card: {card_path(pkg.job_id)}",
        f"staged-input: {staged_input}",
        f"result path: {result_path}",
        f"target-country: {pkg.target_country or 'UNRESOLVED'}",
        f"on-image-language: {pkg.on_image_language or 'UNRESOLVED'}",
        "language-source: /Users/saransuw/Desktop/Target country.md",
        "",
        "Scope:",
        "- Validate only Prompt1 for the current news cover packet.",
        "- Recheck Target Country against the language-source file before PASS; if unresolved or conflicting, return TARGET_LANGUAGE_BLOCKED.",
    ]
    if pkg.locked_filename:
        content.extend([
            f"- Preserve locked output filename from brief.md: {pkg.locked_filename}.",
            "- Final WebP must use the locked filename, not Prompt1.webp.",
        ])
    content.append("- If PASS, stage next input for Agent05 and commit handoff once.")
    if not dry_run:
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text("\n".join(content) + "\n", encoding="utf-8")
    return note


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch-root", required=True, help="Input folder containing job package folders.")
    parser.add_argument("--job-type", default="news")
    parser.add_argument("--required-set", default="Prompt1")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--queue-id", help="Manifest name suffix. Defaults to UTC timestamp.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--test-run", action="store_true")
    args = parser.parse_args()

    config = load_json(Path(args.config))
    batch_root = Path(args.batch_root)
    if not batch_root.is_absolute():
        batch_root = ROOT / batch_root
    if not batch_root.is_dir():
        raise FileNotFoundError(batch_root)

    preflight = subprocess.run(
        ["python3", "scripts/wcb_station_model_preflight.py", "--job-type", args.job_type],
        cwd=ROOT,
        text=True,
        capture_output=True,
    )
    if preflight.returncode != 0:
        print(preflight.stdout, end="")
        print(preflight.stderr, end="")
        return preflight.returncode

    packages = discover_packages(batch_root, config)
    rows: list[dict[str, Any]] = []
    queued_job_ids: list[str] = []
    locked_by_job: dict[str, str | None] = {}
    for pkg in packages:
        locked_by_job[pkg.job_id] = pkg.locked_filename
        action = init_job(pkg, args.job_type, args.required_set, args.dry_run, args.test_run)
        stage = stage_agent01(pkg, config, args.dry_run)
        card = load_card(pkg.job_id)
        status = state_status(card)
        if status == "READY" or action in {"would_init"}:
            queued_job_ids.append(pkg.job_id)
        rows.append({
            "job_id": pkg.job_id,
            "source_folder": str(pkg.folder),
            "locked_filename": pkg.locked_filename,
            "target_country": pkg.target_country,
            "on_image_language": pkg.on_image_language,
            "init": action,
            "stage_agent01": stage,
            "status": status or action,
        })

    busy = station_busy("Agent01")
    dispatch = None
    ready = next_ready_job(queued_job_ids, "Agent01") if not busy else None
    if ready:
        job_id = ready["job_id"]
        pkg = next(pkg for pkg in packages if pkg.job_id == job_id)
        note = write_dispatch_note(pkg, config, args.dry_run)
        dispatch = {
            "station": "Agent01",
            "job_id": job_id,
            "thread_id": config["registered_station_tasks"]["Agent01"]["thread_id"],
            "dispatch_note": str(note),
            "job_card": str(card_path(job_id)),
            "staged_input": str(ROOT / config["station_input_roots"]["Agent01"] / job_id),
            "result_path": str(ROOT / "jobs/Prompt checker/output" / job_id / "station-result.json"),
            "locked_filename": locked_by_job.get(job_id),
            "target_country": pkg.target_country,
            "on_image_language": pkg.on_image_language,
            "language_source": str(Path(config.get("target_language_policy", {}).get("country_language_map_path", ""))),
            "wake_rule": "send exactly this one job; do not dispatch another Agent01 job until this leaves Agent01",
        }

    queue_id = args.queue_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    manifest = {
        "schema_version": 1,
        "mode": "FAST_QUEUE",
        "workflow_version": config.get("workflow_version"),
        "batch_root": str(batch_root),
        "job_type": args.job_type,
        "required_set": args.required_set,
        "dry_run": args.dry_run,
        "station_policy": "stage many, dispatch one per station only when free",
        "agent01_busy": busy,
        "jobs": rows,
        "next_dispatch": dispatch,
    }
    manifest_path = PM_DISPATCH_ROOT / f"{queue_id}-fast-queue.json"
    if not args.dry_run:
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest["manifest_path"] = str(manifest_path)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
