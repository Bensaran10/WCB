#!/usr/bin/env python3
"""Roll up explicit WCB token summaries for one user-request run group."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


TOKEN_KEYS = (
    "input_tokens",
    "cached_input_tokens",
    "uncached_input_tokens",
    "output_tokens",
    "reasoning_output_tokens",
    "total_tokens",
)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON object required: {path}")
    return value


def atomic_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(value)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def atomic_json(path: Path, value: dict[str, Any]) -> None:
    atomic_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def render_markdown(rollup: dict[str, Any]) -> str:
    totals = rollup["totals"]
    lines = [
        f"# Run Group Token Summary - {rollup['run_group_id']}",
        "",
        f"- Jobs: {rollup['job_count']}",
        f"- Delivered images: {rollup['delivered_images']}",
        f"- Model calls: {totals['model_calls']}",
        f"- Total tokens: {totals['total_tokens']:,}",
        f"- Known token cost: {totals['token_cost_thb']:.2f} THB",
        f"- Image generation calls: {totals['imagegen_calls']}",
        f"- Known total cost: {totals['known_total_cost_thb']:.2f} THB",
        f"- Sum of per-job user elapsed time: {totals['job_elapsed_seconds'] / 60:.1f} min",
        f"- Repair cycles: {totals['repair_cycles']}",
        f"- Repair-cycle elapsed: {totals['repair_elapsed_seconds'] / 60:.1f} min",
        f"- System errors: {totals['system_error_events']}",
        f"- Known system-error elapsed: {totals['system_error_elapsed_seconds_known'] / 60:.1f} min",
        "- Image generation cost remains unknown when any job lacks billing evidence.",
        "",
        "| Job | Status | Elapsed min | Repairs | System errors | Calls | Tokens | Known cost THB | Final images |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in rollup["jobs"]:
        lines.append(
            f"| {row['job_id']} | {row['status']} | "
            f"{row['elapsed_seconds'] / 60:.1f} | "
            f"{row['repair_cycles']} | {row['system_error_events']} | "
            f"{row['model_calls']} | "
            f"{row['total_tokens']:,} | {row['known_total_cost_thb']:.2f} | "
            f"{row['final_images']} |"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-group-id", required=True)
    parser.add_argument("--summary-json", action="append", required=True)
    parser.add_argument("--output-md", required=True)
    parser.add_argument("--output-json", required=True)
    args = parser.parse_args()

    summaries: list[dict[str, Any]] = []
    seen_jobs: set[str] = set()
    for raw in args.summary_json:
        summary = load_json(Path(raw).resolve())
        if summary.get("run_group_id") != args.run_group_id:
            raise ValueError(
                f"run_group_id mismatch for {summary.get('job_id')}: "
                f"{summary.get('run_group_id')!r}"
            )
        job_id = str(summary.get("job_id") or "")
        if not job_id or job_id in seen_jobs:
            raise ValueError(f"missing or duplicate job_id: {job_id!r}")
        seen_jobs.add(job_id)
        summaries.append(summary)

    totals = {key: 0 for key in TOKEN_KEYS}
    totals.update({
        "model_calls": 0,
        "token_cost_thb": 0.0,
        "imagegen_calls": 0,
        "known_total_cost_thb": 0.0,
        "job_elapsed_seconds": 0.0,
        "repair_cycles": 0,
        "repair_elapsed_seconds": 0.0,
        "system_error_events": 0,
        "system_error_elapsed_seconds_known": 0.0,
    })
    rows: list[dict[str, Any]] = []
    delivered_images = 0
    image_cost_complete = True
    for summary in summaries:
        tokens = summary.get("tokens", {})
        for key in TOKEN_KEYS:
            totals[key] += int(tokens.get(key) or 0)
        totals["model_calls"] += int(summary.get("model_calls") or 0)
        totals["token_cost_thb"] += float(summary.get("token_cost_thb") or 0)
        image_generation = summary.get("image_generation", {})
        totals["imagegen_calls"] += int(image_generation.get("calls") or 0)
        if image_generation.get("cost_thb") is None:
            image_cost_complete = False
        totals["known_total_cost_thb"] += float(summary.get("known_total_cost_thb") or 0)
        final_images = int(summary.get("final_images") or 0)
        delivered_images += final_images
        timing = summary.get("timing")
        if not isinstance(timing, dict):
            timing = {}
        elapsed_seconds = float(timing.get("elapsed_seconds") or 0)
        repair_cycles = len(timing.get("repair_cycles", []))
        system_error_events = len(timing.get("system_error_events", []))
        totals["job_elapsed_seconds"] += elapsed_seconds
        totals["repair_cycles"] += repair_cycles
        totals["repair_elapsed_seconds"] += float(
            timing.get("repair_elapsed_seconds") or 0
        )
        totals["system_error_events"] += system_error_events
        totals["system_error_elapsed_seconds_known"] += float(
            timing.get("system_error_elapsed_seconds_known") or 0
        )
        rows.append({
            "job_id": summary["job_id"],
            "status": summary.get("status"),
            "model_calls": int(summary.get("model_calls") or 0),
            "total_tokens": int(tokens.get("total_tokens") or 0),
            "known_total_cost_thb": float(summary.get("known_total_cost_thb") or 0),
            "final_images": final_images,
            "elapsed_seconds": elapsed_seconds,
            "repair_cycles": repair_cycles,
            "repair_elapsed_seconds": float(
                timing.get("repair_elapsed_seconds") or 0
            ),
            "system_error_events": system_error_events,
            "system_error_elapsed_seconds_known": float(
                timing.get("system_error_elapsed_seconds_known") or 0
            ),
        })

    for key in ("token_cost_thb", "known_total_cost_thb"):
        totals[key] = round(float(totals[key]), 2)
    for key in (
        "job_elapsed_seconds",
        "repair_elapsed_seconds",
        "system_error_elapsed_seconds_known",
    ):
        totals[key] = round(float(totals[key]), 3)
    rollup = {
        "schema_version": 2,
        "run_group_id": args.run_group_id,
        "created_at": now_iso(),
        "job_count": len(rows),
        "delivered_images": delivered_images,
        "image_generation_cost_status": (
            "RECORDED_ALL_JOBS" if image_cost_complete else "PARTIAL_UNAVAILABLE_NOT_GUESSED"
        ),
        "totals": totals,
        "jobs": rows,
    }
    atomic_json(Path(args.output_json).resolve(), rollup)
    atomic_text(Path(args.output_md).resolve(), render_markdown(rollup))
    print(json.dumps({
        "status": "PASS",
        "run_group_id": args.run_group_id,
        "job_count": len(rows),
        "known_total_cost_thb": totals["known_total_cost_thb"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
