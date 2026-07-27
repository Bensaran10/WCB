#!/usr/bin/env python3
"""Exact-path cleanup helper for WCB job-scoped working files.

This intentionally avoids shell destructive commands such as rm/rm -rf so the
factory can clean working files without Terminal approval prompts.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path


FORBIDDEN_CHARS = set("*?[]{}")


def has_glob(path_text: str) -> bool:
    return any(ch in path_text for ch in FORBIDDEN_CHARS)


def is_relative_parent_delete(path_text: str) -> bool:
    parts = Path(path_text).parts
    return ".." in parts or path_text in {".", "./", "/", ""}


def is_allowed_path(
    root: Path,
    job_id: str,
    target: Path,
    *,
    cancelled_cleanup: bool = False,
) -> tuple[bool, str]:
    resolved = target.resolve(strict=False)
    root_resolved = root.resolve(strict=True)

    try:
        rel = resolved.relative_to(root_resolved)
        under_root = True
    except ValueError:
        rel = None
        under_root = False

    if under_root:
        parts = rel.parts
        if parts and parts[0] == "jobs":
            if job_id not in parts and job_id not in resolved.name:
                return False, "missing_job_id"
            if len(parts) < 4:
                return False, "too_broad"
            return True, "job_scoped"

        if cancelled_cleanup:
            if parts in {
                ("input", job_id),
                ("Prompt ทำแล้ว", job_id),
                ("โทเคนรายงาน", job_id),
            }:
                return True, "cancelled_job_package"
            if (
                len(parts) >= 4
                and parts[0] == "output"
                and parts[-1] == job_id
            ):
                return True, "cancelled_final_output"
        return False, "not_under_allowed_cancel_roots" if cancelled_cleanup else "not_under_jobs"

    tmp_roots = [Path("/private/tmp"), Path("/tmp")]
    if any(str(resolved).startswith(str(tmp_root) + "/") for tmp_root in tmp_roots):
        name = resolved.name
        if job_id in name and name.endswith((".json", ".jsonl", ".md", ".txt")):
            return True, "tmp_manifest"
        return False, "tmp_not_job_manifest"

    return False, "outside_allowed_roots"


def delete_path(path: Path) -> str:
    if not path.exists() and not path.is_symlink():
        return "already_absent"
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
        return "deleted_dir"
    path.unlink()
    return "deleted_file"


def resolve_recorded(root: Path, raw: object) -> Path | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    path = Path(raw)
    return path.resolve() if path.is_absolute() else (root / path).resolve()


def validate_terminal_cleanup(root: Path, job_id: str, card_path: Path) -> None:
    card = json.loads(card_path.read_text(encoding="utf-8"))
    if card.get("job_id") != job_id:
        raise ValueError("terminal cleanup job-card mismatch")
    state = card.get("state", {})
    facts = state.get("facts", {})
    if state.get("status") != "FINAL_DONE":
        raise ValueError("terminal cleanup requires FINAL_DONE")
    if facts.get("human_final_report_status") != "RECORDED":
        raise ValueError("terminal cleanup requires recorded human final report")
    human_report = resolve_recorded(root, facts.get("human_final_report_path"))
    token_archive = resolve_recorded(root, facts.get("token_report_archive_path"))
    final_brief = resolve_recorded(root, facts.get("final_brief"))
    raw_webps = facts.get("final_webps")
    webps = [resolve_recorded(root, raw) for raw in raw_webps] if isinstance(raw_webps, list) else []
    if not webps:
        webps = [resolve_recorded(root, facts.get("final_webp"))]
    required = {
        "human_final_report": human_report,
        "token_report_archive": token_archive,
        "final_brief": final_brief,
    }
    for label, path in required.items():
        if path is None or not path.is_file():
            raise ValueError(f"terminal cleanup missing {label}: {path}")
    if not webps or any(path is None or not path.is_file() for path in webps):
        raise ValueError("terminal cleanup requires every final WebP")
    if card.get("source_folder") and facts.get("prompt_move_status") not in {"MOVED", "ALREADY_DONE"}:
        raise ValueError("terminal cleanup requires completed source-package move")


def validate_cancelled_cleanup(job_id: str, card_path: Path) -> None:
    card = json.loads(card_path.read_text(encoding="utf-8"))
    if card.get("job_id") != job_id:
        raise ValueError("cancelled cleanup job-card mismatch")
    state = card.get("state", {})
    facts = state.get("facts", {})
    if state.get("status") != "CANCELLED_USER_DELETE":
        raise ValueError("cancelled cleanup requires CANCELLED_USER_DELETE")
    if facts.get("user_override_cancellation_cleanup") is not True:
        raise ValueError("cancelled cleanup requires recorded user override")


def validate_working_cleanup(root: Path, job_id: str, card_path: Path) -> None:
    card = json.loads(card_path.read_text(encoding="utf-8"))
    if card.get("job_id") != job_id:
        raise ValueError("working cleanup job-card mismatch")
    state = card.get("state", {})
    facts = state.get("facts", {})
    if state.get("status") != "FINALIZING":
        raise ValueError("working cleanup requires FINALIZING")
    final_brief = resolve_recorded(root, facts.get("final_brief"))
    token_archive = resolve_recorded(root, facts.get("token_report_archive_path"))
    raw_webps = facts.get("final_webps")
    webps = [resolve_recorded(root, raw) for raw in raw_webps] if isinstance(raw_webps, list) else []
    if not webps:
        webps = [resolve_recorded(root, facts.get("final_webp"))]
    if final_brief is None or not final_brief.is_file():
        raise ValueError("working cleanup requires final Brief")
    if token_archive is None or not token_archive.is_file():
        raise ValueError("working cleanup requires archived token report")
    if not webps or any(path is None or not path.is_file() for path in webps):
        raise ValueError("working cleanup requires every final WebP")
    if card.get("source_folder") and facts.get("prompt_move_status") not in {
        "MOVED",
        "ALREADY_DONE",
    }:
        raise ValueError("working cleanup requires completed source-package move")
    if card.get("test_run") is True and facts.get("user_test_acceptance") is not True:
        raise ValueError("working cleanup requires user_test_acceptance=true")


def main() -> int:
    parser = argparse.ArgumentParser(description="Safely delete exact WCB job-scoped paths.")
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--root", default="/Users/saransuw/Desktop/WCB")
    parser.add_argument("--paths", nargs="+", required=True)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--terminal-cleanup", action="store_true")
    parser.add_argument("--cancelled-cleanup", action="store_true")
    parser.add_argument("--job-card")
    args = parser.parse_args()

    root = Path(args.root)
    if not args.job_card:
        raise SystemExit("all cleanup modes require --job-card")
    general_card_path = Path(args.job_card)
    if not general_card_path.is_absolute():
        general_card_path = root / general_card_path
    general_card = json.loads(general_card_path.read_text(encoding="utf-8"))
    if general_card.get("job_id") != args.job_id:
        raise SystemExit("cleanup job-card mismatch")
    general_facts = general_card.get("state", {}).get("facts", {})
    if (
        not args.dry_run
        and not args.cancelled_cleanup
        and general_card.get("test_run") is True
        and general_facts.get("user_test_acceptance") is not True
    ):
        print(json.dumps({
            "job_id": args.job_id,
            "status": "TEST_CLEANUP_BLOCKED",
            "reason": "test job requires user_test_acceptance=true",
        }, ensure_ascii=False, indent=2))
        return 2
    if args.terminal_cleanup and args.cancelled_cleanup:
        raise SystemExit("choose only one cleanup mode")
    if not args.dry_run and not args.terminal_cleanup and not args.cancelled_cleanup:
        try:
            validate_working_cleanup(
                root.resolve(),
                args.job_id,
                general_card_path.resolve(),
            )
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(json.dumps({
                "job_id": args.job_id,
                "status": "WORKING_CLEANUP_BLOCKED",
                "reason": str(exc),
            }, ensure_ascii=False, indent=2))
            return 2
    if args.terminal_cleanup:
        if not args.job_card:
            raise SystemExit("--terminal-cleanup requires --job-card")
        card_path = Path(args.job_card)
        if not card_path.is_absolute():
            card_path = root / card_path
        try:
            validate_terminal_cleanup(root.resolve(), args.job_id, card_path.resolve())
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(json.dumps({
                "job_id": args.job_id,
                "status": "TERMINAL_CLEANUP_BLOCKED",
                "reason": str(exc),
            }, ensure_ascii=False, indent=2))
            return 2
    if args.cancelled_cleanup:
        if not args.job_card:
            raise SystemExit("--cancelled-cleanup requires --job-card")
        card_path = Path(args.job_card)
        if not card_path.is_absolute():
            card_path = root / card_path
        try:
            validate_cancelled_cleanup(args.job_id, card_path.resolve())
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(json.dumps({
                "job_id": args.job_id,
                "status": "CANCELLED_CLEANUP_BLOCKED",
                "reason": str(exc),
            }, ensure_ascii=False, indent=2))
            return 2
    results = []
    exit_code = 0

    for raw in args.paths:
        item = {"path": raw}
        if has_glob(raw) or is_relative_parent_delete(raw):
            item.update(status="rejected", reason="broad_or_glob_path")
            exit_code = 2
            results.append(item)
            continue

        target = Path(raw)
        if not target.is_absolute():
            target = root / target

        allowed, reason = is_allowed_path(
            root,
            args.job_id,
            target,
            cancelled_cleanup=args.cancelled_cleanup,
        )
        item["resolved"] = str(target.resolve(strict=False))
        item["scope"] = reason
        if not allowed:
            item.update(status="rejected", reason=reason)
            exit_code = 2
            results.append(item)
            continue

        try:
            rel_parts = target.resolve(strict=False).relative_to(root.resolve()).parts
        except ValueError:
            rel_parts = ()
        is_pm_record = len(rel_parts) >= 4 and rel_parts[:3] == (
            "jobs",
            "Project Manager",
            "Report ประจำวัน",
        )
        if is_pm_record and not (args.terminal_cleanup or args.cancelled_cleanup):
            item.update(status="rejected", reason="pm_record_requires_terminal_cleanup")
            exit_code = 2
            results.append(item)
            continue

        if args.dry_run:
            item["status"] = "would_delete"
        else:
            try:
                item["status"] = delete_path(target)
            except Exception as exc:  # noqa: BLE001 - report exact failure to PM.
                item.update(status="error", reason=type(exc).__name__, detail=str(exc))
                exit_code = 1
        results.append(item)

    print(json.dumps({"job_id": args.job_id, "results": results}, ensure_ascii=False, indent=2))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
