#!/usr/bin/env python3
"""Build stable WCB cost KPIs without mixing WIP into baht-per-image."""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any


REQUIRED = {
    "job_id",
    "status",
    "job_type",
    "run_mode",
    "final_images",
    "input_tokens",
    "cached_input_tokens",
    "output_tokens",
    "token_cost_thb",
}


def read_records(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return []
    if text.startswith("["):
        value = json.loads(text)
        if not isinstance(value, list):
            raise ValueError("ledger JSON must be an array")
        return value
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def validate(record: dict[str, Any]) -> None:
    missing = sorted(REQUIRED - record.keys())
    if missing:
        raise ValueError(f"{record.get('job_id', '<unknown>')}: missing {', '.join(missing)}")
    if record["cached_input_tokens"] > record["input_tokens"]:
        raise ValueError(f"{record['job_id']}: cached_input_tokens exceeds input_tokens")
    if record["run_mode"] not in {"NORMAL_RUN", "DELTA_RUN", "INCIDENT_RUN"}:
        raise ValueError(f"{record['job_id']}: invalid run_mode")
    for key in ("final_images", "input_tokens", "cached_input_tokens", "output_tokens", "token_cost_thb"):
        if record[key] < 0:
            raise ValueError(f"{record['job_id']}: {key} must be non-negative")


def percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(fraction * len(ordered)))
    return ordered[rank - 1]


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    completed = [item for item in records if item["status"] == "FINAL_DONE" and item["final_images"] > 0]
    wip = [item for item in records if item not in completed]
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in completed:
        groups[(item["job_type"], item["run_mode"])].append(item)

    group_rows = []
    for (job_type, run_mode), items in sorted(groups.items()):
        per_image = [item["token_cost_thb"] / item["final_images"] for item in items]
        p50 = percentile(per_image, 0.50)
        p90 = percentile(per_image, 0.90)
        group_rows.append({
            "job_type": job_type,
            "run_mode": run_mode,
            "completed_jobs": len(items),
            "final_images": sum(item["final_images"] for item in items),
            "token_cost_thb": round(sum(item["token_cost_thb"] for item in items), 2),
            "p50_token_cost_thb_per_image": round(p50, 2) if p50 is not None else None,
            "p90_token_cost_thb_per_image": round(p90, 2) if p90 is not None else None,
            "p90_div_p50": round(p90 / p50, 3) if p50 and p90 is not None else None,
        })

    total_input = sum(item["input_tokens"] for item in records)
    total_cached = sum(item["cached_input_tokens"] for item in records)
    imagegen_known = [item.get("image_generation_cost_thb") for item in records if item.get("image_generation_cost_thb") is not None]
    return {
        "accounting_rule": "baht_per_image_uses_FINAL_DONE_only; WIP_is_never_in_the_denominator_or_completed_numerator",
        "records": len(records),
        "completed_jobs": len(completed),
        "wip_or_terminal_without_images": len(wip),
        "completed_job_ids": [item["job_id"] for item in completed],
        "wip_job_ids": [item["job_id"] for item in wip],
        "tokens": {
            "input": total_input,
            "cached_input": total_cached,
            "uncached_input": total_input - total_cached,
            "output": sum(item["output_tokens"] for item in records),
            "cache_ratio": round(total_cached / total_input, 4) if total_input else 0,
        },
        "costs": {
            "token_cost_thb_all_records": round(sum(item["token_cost_thb"] for item in records), 2),
            "token_cost_thb_completed_only": round(sum(item["token_cost_thb"] for item in completed), 2),
            "token_cost_thb_wip_separate": round(sum(item["token_cost_thb"] for item in wip), 2),
            "image_generation_cost_thb_known": round(sum(imagegen_known), 2) if imagegen_known else None,
            "image_generation_missing_records": sum(item.get("image_generation_cost_thb") is None for item in records),
        },
        "groups": group_rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", required=True, help="JSON array or NDJSON ledger")
    parser.add_argument("--output", help="Optional output summary JSON")
    args = parser.parse_args()

    records = read_records(Path(args.ledger))
    for record in records:
        validate(record)
    summary = summarize(records)
    rendered = json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
