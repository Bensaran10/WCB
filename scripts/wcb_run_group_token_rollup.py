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


def unit_costs(
    count: int | None,
    token_cost_thb: float,
    image_generation_cost_thb: float | None,
) -> dict[str, Any]:
    if count is None or count <= 0:
        return {
            "count": count,
            "token_cost_thb": None,
            "image_generation_cost_thb": None,
            "full_cost_thb": None,
            "known_cost_lower_bound_thb": None,
            "full_cost_status": "UNAVAILABLE_NO_UNITS",
        }
    known_cost = token_cost_thb + float(image_generation_cost_thb or 0)
    return {
        "count": count,
        "token_cost_thb": round(token_cost_thb / count, 2),
        "image_generation_cost_thb": (
            round(image_generation_cost_thb / count, 2)
            if image_generation_cost_thb is not None
            else None
        ),
        "full_cost_thb": (
            round(known_cost / count, 2)
            if image_generation_cost_thb is not None
            else None
        ),
        "known_cost_lower_bound_thb": round(known_cost / count, 2),
        "full_cost_status": (
            "RECORDED"
            if image_generation_cost_thb is not None
            else "UNAVAILABLE_IMAGEGEN_NOT_RECORDED"
        ),
    }


def money(value: Any, unavailable: str = "ไม่ทราบ") -> str:
    return f"{float(value):.2f}" if isinstance(value, (int, float)) else unavailable


def minutes(value: Any, unavailable: str = "ไม่ทราบ") -> str:
    return (
        f"{float(value) / 60:.1f}"
        if isinstance(value, (int, float))
        else unavailable
    )


def render_markdown(rollup: dict[str, Any]) -> str:
    totals = rollup["totals"]
    lines = [
        f"# Run Group Token Summary - {rollup['run_group_id']}",
        "",
        f"- Jobs: {rollup['job_count']}",
        f"- Requested Prompts: {rollup['requested_prompts'] if rollup['requested_prompts'] is not None else 'ไม่ระบุครบ'}",
        f"- Delivered images: {rollup['delivered_images']}",
        f"- Model calls: {totals['model_calls']}",
        f"- Total tokens: {totals['total_tokens']:,}",
        f"- Token cost: {totals['token_cost_thb']:.2f} THB",
        f"- Image generation calls: {totals['imagegen_calls']}",
        (
            "- Image generation cost: "
            f"{money(totals['image_generation_cost_thb'])} THB"
            if totals["image_generation_cost_thb"] is not None
            else "- Image generation cost: ไม่ทราบ (ไม่เดา)"
        ),
        (
            f"- Full cost: {totals['full_cost_thb']:.2f} THB"
            if totals["full_cost_thb"] is not None
            else "- Full cost: คำนวณไม่ได้ (มีงานที่ไม่มีหลักฐานค่า ImageGen)"
        ),
        f"- Known cost lower bound: {totals['known_total_cost_thb']:.2f} THB",
        f"- Sum of per-job total wall time from queue: {totals['job_elapsed_seconds'] / 60:.1f} min",
        f"- Sum of Queue Wait: {minutes(totals['queue_wait_seconds'])} min",
        f"- Sum of Execution Time: {minutes(totals['execution_time_seconds'])} min",
        f"- Queue/Execution split: {totals['timing_split_status']}",
        f"- Repair cycles: {totals['repair_cycles']}",
        f"- Repair-cycle elapsed: {totals['repair_elapsed_seconds'] / 60:.1f} min",
        f"- System errors: {totals['system_error_events']}",
        f"- Known system-error elapsed: {totals['system_error_elapsed_seconds_known'] / 60:.1f} min",
        "",
        "## Cost Per Unit",
        "",
        "| Basis | Count | Token cost/unit THB | ImageGen cost/unit THB | Full cost/unit THB |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for label, key in (
        ("Prompt ที่สั่ง", "per_requested_prompt"),
        ("ครั้งที่สร้างภาพจริง", "per_imagegen_call"),
        ("ภาพที่ผ่านและส่งออก", "per_exported_image"),
    ):
        row = rollup["unit_costs"][key]
        lines.append(
            f"| {label} | {row['count'] if row['count'] is not None else 'ไม่ระบุครบ'} | "
            f"{money(row['token_cost_thb'], 'คำนวณไม่ได้')} | "
            f"{money(row['image_generation_cost_thb'])} | "
            f"{money(row['full_cost_thb'], 'คำนวณไม่ได้')} |"
        )
    lines.extend([
        "",
        (
            "ต้นทุนต่อภาพที่ส่งออกให้ดูแถว `ภาพที่ผ่านและส่งออก`; "
            "ถ้าค่า ImageGen ไม่ครบ ตัวเลข Token เป็นเพียงต้นทุนขั้นต่ำ"
        ),
        "",
        "## Cost By Job",
        "",
        "| Job | Status | Wall min | Queue min | Execution min | Requested | ImageGen calls | Exported | Token total THB | ImageGen total THB | Token/request THB | Token/export THB | Full/export THB |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for row in rollup["jobs"]:
        requested = row["unit_costs"]["per_requested_prompt"]
        exported = row["unit_costs"]["per_exported_image"]
        lines.append(
            f"| {row['job_id']} | {row['status']} | "
            f"{row['elapsed_seconds'] / 60:.1f} | "
            f"{minutes(row['queue_wait_seconds'])} | "
            f"{minutes(row['execution_time_seconds'])} | "
            f"{row['requested_prompts'] if row['requested_prompts'] is not None else 'ไม่ระบุ'} | "
            f"{row['imagegen_calls']} | {row['final_images']} | "
            f"{row['token_cost_thb']:.2f} | "
            f"{money(row['image_generation_cost_thb'])} | "
            f"{money(requested['token_cost_thb'], 'คำนวณไม่ได้')} | "
            f"{money(exported['token_cost_thb'], 'คำนวณไม่ได้')} | "
            f"{money(exported['full_cost_thb'], 'คำนวณไม่ได้')} |"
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
        "image_generation_cost_thb_recorded": 0.0,
        "image_generation_cost_thb": None,
        "full_cost_thb": None,
        "known_total_cost_thb": 0.0,
        "job_elapsed_seconds": 0.0,
        "queue_wait_seconds_recorded": 0.0,
        "execution_time_seconds_recorded": 0.0,
        "queue_wait_seconds": None,
        "execution_time_seconds": None,
        "timing_split_status": "RECORDED_ALL_JOBS",
        "repair_cycles": 0,
        "repair_elapsed_seconds": 0.0,
        "system_error_events": 0,
        "system_error_elapsed_seconds_known": 0.0,
    })
    rows: list[dict[str, Any]] = []
    delivered_images = 0
    image_cost_complete = True
    requested_prompts = 0
    requested_prompts_complete = True
    timing_split_complete = True
    for summary in summaries:
        tokens = summary.get("tokens", {})
        for key in TOKEN_KEYS:
            totals[key] += int(tokens.get(key) or 0)
        totals["model_calls"] += int(summary.get("model_calls") or 0)
        totals["token_cost_thb"] += float(summary.get("token_cost_thb") or 0)
        image_generation = summary.get("image_generation", {})
        imagegen_calls = int(image_generation.get("calls") or 0)
        image_generation_cost = image_generation.get("cost_thb")
        totals["imagegen_calls"] += imagegen_calls
        if image_generation_cost is None:
            image_cost_complete = False
        else:
            totals["image_generation_cost_thb_recorded"] += float(
                image_generation_cost
            )
        job_requested_prompts = summary.get("requested_prompts")
        if not isinstance(job_requested_prompts, int):
            requested_prompts_complete = False
            job_requested_prompts = None
        else:
            requested_prompts += job_requested_prompts
        final_images = int(summary.get("final_images") or 0)
        delivered_images += final_images
        timing = summary.get("timing")
        if not isinstance(timing, dict):
            timing = {}
        elapsed_seconds = float(timing.get("elapsed_seconds") or 0)
        queue_wait_seconds = timing.get("queue_wait_seconds")
        execution_time_seconds = timing.get("execution_time_seconds")
        if not isinstance(queue_wait_seconds, (int, float)) or not isinstance(
            execution_time_seconds,
            (int, float),
        ):
            timing_split_complete = False
            queue_wait_seconds = None
            execution_time_seconds = None
        else:
            totals["queue_wait_seconds_recorded"] += float(
                queue_wait_seconds
            )
            totals["execution_time_seconds_recorded"] += float(
                execution_time_seconds
            )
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
        job_token_cost = float(summary.get("token_cost_thb") or 0)
        rows.append({
            "job_id": summary["job_id"],
            "status": summary.get("status"),
            "model_calls": int(summary.get("model_calls") or 0),
            "total_tokens": int(tokens.get("total_tokens") or 0),
            "token_cost_thb": job_token_cost,
            "image_generation_cost_thb": image_generation_cost,
            "known_total_cost_thb": (
                job_token_cost + float(image_generation_cost or 0)
            ),
            "requested_prompts": job_requested_prompts,
            "imagegen_calls": imagegen_calls,
            "final_images": final_images,
            "unit_costs": {
                "per_requested_prompt": unit_costs(
                    job_requested_prompts,
                    job_token_cost,
                    image_generation_cost,
                ),
                "per_imagegen_call": unit_costs(
                    imagegen_calls,
                    job_token_cost,
                    image_generation_cost,
                ),
                "per_exported_image": unit_costs(
                    final_images,
                    job_token_cost,
                    image_generation_cost,
                ),
            },
            "elapsed_seconds": elapsed_seconds,
            "queue_wait_seconds": queue_wait_seconds,
            "execution_time_seconds": execution_time_seconds,
            "timing_mode": timing.get("timing_mode"),
            "repair_cycles": repair_cycles,
            "repair_elapsed_seconds": float(
                timing.get("repair_elapsed_seconds") or 0
            ),
            "system_error_events": system_error_events,
            "system_error_elapsed_seconds_known": float(
                timing.get("system_error_elapsed_seconds_known") or 0
            ),
        })

    totals["token_cost_thb"] = round(float(totals["token_cost_thb"]), 2)
    totals["image_generation_cost_thb_recorded"] = round(
        float(totals["image_generation_cost_thb_recorded"]),
        2,
    )
    totals["image_generation_cost_thb"] = (
        totals["image_generation_cost_thb_recorded"]
        if image_cost_complete
        else None
    )
    totals["known_total_cost_thb"] = round(
        totals["token_cost_thb"]
        + totals["image_generation_cost_thb_recorded"],
        2,
    )
    totals["full_cost_thb"] = (
        totals["known_total_cost_thb"]
        if image_cost_complete
        else None
    )
    for key in (
        "job_elapsed_seconds",
        "queue_wait_seconds_recorded",
        "execution_time_seconds_recorded",
        "repair_elapsed_seconds",
        "system_error_elapsed_seconds_known",
    ):
        totals[key] = round(float(totals[key]), 3)
    totals["queue_wait_seconds"] = (
        totals["queue_wait_seconds_recorded"]
        if timing_split_complete
        else None
    )
    totals["execution_time_seconds"] = (
        totals["execution_time_seconds_recorded"]
        if timing_split_complete
        else None
    )
    totals["timing_split_status"] = (
        "RECORDED_ALL_JOBS"
        if timing_split_complete
        else "PARTIAL_UNAVAILABLE_NOT_GUESSED"
    )
    rollup = {
        "schema_version": 4,
        "run_group_id": args.run_group_id,
        "created_at": now_iso(),
        "job_count": len(rows),
        "requested_prompts": (
            requested_prompts if requested_prompts_complete else None
        ),
        "requested_prompts_status": (
            "RECORDED_ALL_JOBS"
            if requested_prompts_complete
            else "PARTIAL_UNAVAILABLE_NOT_GUESSED"
        ),
        "delivered_images": delivered_images,
        "image_generation_cost_status": (
            "RECORDED_ALL_JOBS" if image_cost_complete else "PARTIAL_UNAVAILABLE_NOT_GUESSED"
        ),
        "totals": totals,
        "unit_costs": {
            "per_requested_prompt": unit_costs(
                requested_prompts if requested_prompts_complete else None,
                totals["token_cost_thb"],
                totals["image_generation_cost_thb"],
            ),
            "per_imagegen_call": unit_costs(
                totals["imagegen_calls"],
                totals["token_cost_thb"],
                totals["image_generation_cost_thb"],
            ),
            "per_exported_image": unit_costs(
                delivered_images,
                totals["token_cost_thb"],
                totals["image_generation_cost_thb"],
            ),
        },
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
