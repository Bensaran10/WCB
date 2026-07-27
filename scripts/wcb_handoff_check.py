#!/usr/bin/env python3
"""Validate compact WCB handoff/control messages before sending them."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


ALLOWED_BY_KIND = {
    "handoff": {"job_id", "job_card", "result_path"},
    "release": {"RELEASE_JOB_CONTEXT", "job_id", "job_card"},
    "reset": {"CONTINUE_SAME_REGISTERED_TASK", "job_id", "job_card", "reason"},
}
PATH_KEYS = {"job_card", "result_path"}
JOB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def parse_message(raw: str) -> dict[str, str]:
    values: dict[str, str] = {}
    flags: list[str] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if ":" in stripped:
            key, value = stripped.split(":", 1)
            key = key.strip()
            value = value.strip()
            if not key or not value:
                raise ValueError(f"invalid key/value line: {line!r}")
            values[key] = value
        else:
            flags.append(stripped)
            values[stripped] = "true"
    if len(flags) > 1:
        raise ValueError("message contains multiple flag/control lines")
    return values


def validate_paths(values: dict[str, str], workspace: Path) -> list[str]:
    problems: list[str] = []
    for key in PATH_KEYS & set(values):
        raw = values[key]
        path = Path(raw)
        resolved = path.resolve() if path.is_absolute() else (workspace / path).resolve()
        try:
            resolved.relative_to(workspace)
        except ValueError:
            problems.append(f"{key} is outside workspace: {resolved}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=sorted(ALLOWED_BY_KIND), default="handoff")
    parser.add_argument("--message")
    parser.add_argument("--message-file")
    parser.add_argument("--workspace", default=str(Path(__file__).resolve().parents[1]))
    args = parser.parse_args()

    if bool(args.message) == bool(args.message_file):
        raise SystemExit("provide exactly one of --message or --message-file")
    raw = args.message if args.message is not None else Path(args.message_file).read_text(encoding="utf-8")
    workspace = Path(args.workspace).resolve()
    problems: list[str] = []
    try:
        values = parse_message(raw)
    except ValueError as exc:
        values = {}
        problems.append(str(exc))

    allowed = ALLOWED_BY_KIND[args.kind]
    actual = set(values)
    missing = sorted(allowed - actual)
    extra = sorted(actual - allowed)
    if missing:
        problems.append(f"missing keys: {', '.join(missing)}")
    if extra:
        problems.append(f"extra keys/content: {', '.join(extra)}")
    job_id = values.get("job_id")
    if job_id and not JOB_ID_RE.fullmatch(job_id):
        problems.append("invalid job_id")
    problems.extend(validate_paths(values, workspace))

    payload = {
        "status": "PASS" if not problems else "HANDOFF_NOT_COMPACT",
        "kind": args.kind,
        "keys": sorted(actual),
        "problems": problems,
    }
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
