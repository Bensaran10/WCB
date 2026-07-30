#!/usr/bin/env python3
"""Create an exact-window, turn-deduplicated WCB token/cost report."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


TOKEN_KEYS = (
    "input_tokens",
    "cached_input_tokens",
    "output_tokens",
    "reasoning_output_tokens",
    "total_tokens",
)
VALID_BUCKETS = {"normal_work", "delta_repair", "incident_overhead"}
DEFAULT_DIAGNOSIS_THRESHOLDS = {
    "normal_cost_thb_max": 480,
    "warning_cost_thb_max": 700,
    "operator_cost_share_warning": 0.15,
    "station_model_calls_warning": 30,
    "avg_input_tokens_per_call_warning": 150000,
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_time(raw: str) -> datetime:
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


def zero_usage() -> dict[str, int]:
    return {key: 0 for key in TOKEN_KEYS}


def add_usage(target: dict[str, int], usage: dict[str, Any]) -> None:
    for key in TOKEN_KEYS:
        target[key] += int(usage.get(key) or 0)


def token_cost_thb(
    input_tokens: int,
    cached_input_tokens: int,
    output_tokens: int,
    input_usd_per_m: float,
    cached_input_usd_per_m: float,
    output_usd_per_m: float,
    usd_thb: float,
) -> float:
    uncached = max(0, input_tokens - cached_input_tokens)
    usd = (
        uncached * input_usd_per_m / 1_000_000
        + cached_input_tokens * cached_input_usd_per_m / 1_000_000
        + output_tokens * output_usd_per_m / 1_000_000
    )
    return round(usd * usd_thb, 2)


def normalize_turn_map(value: Any) -> dict[str, list[str]]:
    if not isinstance(value, dict):
        raise ValueError("--turn-id-map must be a JSON object")
    result: dict[str, list[str]] = {}
    for station, raw_turns in value.items():
        if not isinstance(raw_turns, list):
            raise ValueError(f"turn ID list required for {station}")
        turns: list[str] = []
        for raw in raw_turns:
            if not isinstance(raw, str) or not raw.strip():
                raise ValueError(f"invalid turn ID for {station}")
            if raw not in turns:
                turns.append(raw)
        result[str(station)] = turns
    return result


def collect_turns(
    session_path: Path,
    after: datetime,
    before: datetime,
) -> dict[str, dict[str, Any]]:
    turns: dict[str, dict[str, Any]] = {}
    current_id: str | None = None
    with session_path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            raw_timestamp = event.get("timestamp")
            timestamp = parse_time(str(raw_timestamp)) if raw_timestamp else None
            if timestamp is not None and timestamp > before:
                break
            payload = event.get("payload", {})
            event_type = event.get("type")
            payload_type = payload.get("type")
            if event_type == "event_msg" and payload_type == "task_started":
                turn_id = str(payload.get("turn_id") or "")
                current_id = turn_id if timestamp is not None and after <= timestamp <= before else None
                if current_id:
                    turns[current_id] = {
                        "turn_id": current_id,
                        "started_at": timestamp.isoformat(),
                        "completed_at": None,
                        "duration_ms": None,
                        "usage": zero_usage(),
                        "model_calls": 0,
                        "max_input_tokens_per_call": 0,
                    }
                continue
            if current_id and event_type == "event_msg" and payload_type == "token_count":
                usage = payload.get("info", {}).get("last_token_usage") or {}
                turn = turns[current_id]
                add_usage(turn["usage"], usage)
                turn["model_calls"] += 1
                turn["max_input_tokens_per_call"] = max(
                    int(turn["max_input_tokens_per_call"]),
                    int(usage.get("input_tokens") or 0),
                )
            if event_type == "event_msg" and payload_type == "task_complete":
                turn_id = str(payload.get("turn_id") or current_id or "")
                if turn_id in turns:
                    turn = turns[turn_id]
                    completed_epoch = payload.get("completed_at")
                    if isinstance(completed_epoch, (int, float)):
                        completed = datetime.fromtimestamp(completed_epoch, tz=timezone.utc)
                        turn["completed_at"] = completed.isoformat()
                    elif timestamp is not None:
                        turn["completed_at"] = timestamp.isoformat()
                    if isinstance(payload.get("duration_ms"), (int, float)):
                        turn["duration_ms"] = int(payload["duration_ms"])
                current_id = None
    return turns


def turn_cost(turn: dict[str, Any], args: argparse.Namespace) -> float:
    usage = turn["usage"]
    return token_cost_thb(
        usage["input_tokens"],
        usage["cached_input_tokens"],
        usage["output_tokens"],
        args.input_usd_per_m,
        args.cached_input_usd_per_m,
        args.output_usd_per_m,
        args.usd_thb,
    )


def load_thresholds(config_path: str | None) -> dict[str, Any]:
    thresholds = dict(DEFAULT_DIAGNOSIS_THRESHOLDS)
    if not config_path:
        return thresholds
    path = Path(config_path)
    if not path.is_file():
        return thresholds
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return thresholds
    configured = config.get("token_ledger", {}).get("diagnosis_thresholds", {})
    if isinstance(configured, dict):
        thresholds.update(configured)
    return thresholds


def load_expected_models(config_path: str | None) -> dict[str, str]:
    if not config_path:
        return {}
    path = Path(config_path)
    if not path.is_file():
        return {}
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    stations = config.get("registered_station_tasks", {})
    if not isinstance(stations, dict):
        return {}
    return {
        str(station): str(values["expected_model"])
        for station, values in stations.items()
        if isinstance(values, dict)
        and isinstance(values.get("expected_model"), str)
        and values["expected_model"].strip()
    }


def load_timing(
    path: str | None,
    job_id: str,
    after: datetime,
    before: datetime,
) -> dict[str, Any] | None:
    if not path:
        return None
    timing = json.loads(
        Path(path).resolve().read_text(encoding="utf-8")
    )
    if not isinstance(timing, dict):
        raise ValueError("--timing-json must contain a JSON object")
    if timing.get("status") != "RECORDED":
        raise ValueError("--timing-json status must be RECORDED")
    if timing.get("job_id") != job_id:
        raise ValueError("--timing-json job_id mismatch")
    window = timing.get("execution_window", {})
    timing_after = parse_time(str(window.get("after") or ""))
    timing_before = parse_time(str(window.get("before") or ""))
    if timing_after != after or timing_before != before:
        raise ValueError(
            "--timing-json execution window must exactly match token ledger"
        )
    return timing


def unit_costs(
    count: int | None,
    token_cost_thb_value: float,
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
    image_cost = (
        float(image_generation_cost_thb)
        if image_generation_cost_thb is not None
        else None
    )
    known_cost = token_cost_thb_value + float(image_cost or 0)
    return {
        "count": count,
        "token_cost_thb": round(token_cost_thb_value / count, 2),
        "image_generation_cost_thb": (
            round(image_cost / count, 2)
            if image_cost is not None
            else None
        ),
        "full_cost_thb": (
            round(known_cost / count, 2)
            if image_cost is not None
            else None
        ),
        "known_cost_lower_bound_thb": round(known_cost / count, 2),
        "full_cost_status": (
            "RECORDED"
            if image_cost is not None
            else "UNAVAILABLE_IMAGEGEN_NOT_RECORDED"
        ),
    }


def diagnose(summary: dict[str, Any], thresholds: dict[str, Any]) -> dict[str, Any]:
    cost = float(summary.get("token_cost_thb") or 0)
    normal_max = float(thresholds.get("normal_cost_thb_max") or 480)
    warning_max = float(thresholds.get("warning_cost_thb_max") or 700)
    level = "NORMAL" if cost <= normal_max else "WARNING" if cost <= warning_max else "OUTLIER"
    total_cost = max(cost, 0.01)
    operator_rows = [
        row
        for row in summary["stations"]
        if str(row.get("station", "")).startswith("OperatorSource")
    ]
    operator_cost = round(sum(float(row.get("token_cost_thb") or 0) for row in operator_rows), 2)
    operator_share = operator_cost / total_cost
    reasons: list[str] = []
    if operator_share > float(thresholds.get("operator_cost_share_warning") or 0.15):
        reasons.append(f"OperatorSource cost share {operator_share:.1%} is high")
    max_calls = int(thresholds.get("station_model_calls_warning") or 30)
    heavy = [
        f"{row['station']}={row['model_calls']}"
        for row in summary["stations"]
        if int(row.get("model_calls") or 0) > max_calls
    ]
    if heavy:
        reasons.append(f"high station model calls: {', '.join(heavy)}")
    job_call_target = int(
        thresholds.get("job_model_calls_target_max") or 150
    )
    if int(summary.get("model_calls") or 0) > job_call_target:
        reasons.append(
            "job model-call target exceeded: "
            f"{summary.get('model_calls')} > {job_call_target}"
        )
    max_average = int(thresholds.get("avg_input_tokens_per_call_warning") or 150000)
    long_context = [
        f"{row['station']}~{int(row['avg_input_tokens_per_call']):,}/call"
        for row in summary["stations"]
        if int(row.get("avg_input_tokens_per_call") or 0) > max_average
    ]
    if long_context:
        reasons.append(f"long-context calls: {', '.join(long_context)}")
    timing = summary.get("timing")
    if isinstance(timing, dict):
        repair_cycles = timing.get("repair_cycles", [])
        if isinstance(repair_cycles, list) and repair_cycles:
            reasons.append(
                "repair amplification: "
                f"{len(repair_cycles)} cycle(s), "
                f"{float(timing.get('repair_elapsed_seconds') or 0) / 60:.1f} min"
            )
        system_errors = timing.get("system_error_events", [])
        if isinstance(system_errors, list) and system_errors:
            reasons.append(
                "system-error overhead: "
                f"{len(system_errors)} event(s), "
                f"{float(timing.get('system_error_elapsed_seconds_known') or 0) / 60:.1f} "
                "known min"
            )
        violations = timing.get("soft_budget", {}).get(
            "violations",
            [],
        )
        if isinstance(violations, list) and violations:
            codes = sorted({
                str(row.get("code"))
                for row in violations
                if isinstance(row, dict) and row.get("code")
            })
            if codes:
                reasons.append(
                    "latency soft-budget warnings: " + ", ".join(codes)
                )
    if not reasons:
        reasons.append("within configured post-job diagnosis thresholds")
    return {
        "level": level,
        "operator_cost_thb": operator_cost,
        "operator_cost_share": operator_share,
        "thresholds": thresholds,
        "reasons": reasons,
    }


def render_markdown(summary: dict[str, Any]) -> str:
    tokens = summary["tokens"]
    per_image = summary["per_image"]
    image_cost = summary["image_generation"]["cost_thb"]
    image_cost_text = f"{image_cost:.2f} THB" if image_cost is not None else "ไม่ทราบ (ไม่เดา)"
    full_cost = summary["costs"]["full_cost_thb"]
    full_cost_text = (
        f"{full_cost:.2f} THB"
        if full_cost is not None
        else "คำนวณไม่ได้ (ไม่มีหลักฐานค่า ImageGen)"
    )
    lines = [
        f"# Token Summary - {summary['job_id']}",
        "",
        f"- Run group: {summary['run_group_id']}",
        f"- Status: {summary['status']}",
        f"- Ledger mode: {summary['ledger_mode']}",
        f"- Execution window: {summary['execution_window']['after']} → {summary['execution_window']['before']}",
        f"- Requested Prompts: {summary['requested_prompts'] if summary['requested_prompts'] is not None else 'ไม่ระบุ'}",
        f"- Exported images: {summary['final_images']}",
        f"- Models: {', '.join(summary['models']) or 'unknown'}",
        f"- Model calls: {summary['model_calls']}",
        f"- Token cost: {summary['token_cost_thb']:.2f} THB",
        f"- Image generation calls: {summary['image_generation']['calls']}",
        f"- Image generation cost: {image_cost_text}",
        f"- Full cost: {full_cost_text}",
        f"- Known cost lower bound: {summary['known_total_cost_thb']:.2f} THB",
        f"- Diagnosis: {summary['diagnosis']['level']}",
        (
            "- Efficiency target: "
            f"{summary['efficiency_targets']['status']} "
            f"(calls {summary['model_calls']}/"
            f"{summary['efficiency_targets']['model_calls_target_max']}, "
            f"avg input {summary['efficiency_targets']['avg_input_tokens_per_call']:,}/"
            f"{summary['efficiency_targets']['avg_input_tokens_per_call_target_max']:,})"
        ),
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
        row = summary["unit_costs"][key]
        count_text = str(row["count"]) if row["count"] is not None else "ไม่ระบุ"
        token_text = (
            f"{row['token_cost_thb']:.2f}"
            if row["token_cost_thb"] is not None
            else "คำนวณไม่ได้"
        )
        image_text = (
            f"{row['image_generation_cost_thb']:.2f}"
            if row["image_generation_cost_thb"] is not None
            else "ไม่ทราบ"
        )
        full_text = (
            f"{row['full_cost_thb']:.2f}"
            if row["full_cost_thb"] is not None
            else "คำนวณไม่ได้"
        )
        lines.append(
            f"| {label} | {count_text} | {token_text} | {image_text} | {full_text} |"
        )
    lines.extend([
        "",
        (
            "ต้นทุนต่อภาพที่ส่งออกให้ดูแถว `ภาพที่ผ่านและส่งออก`; "
            "หากค่า ImageGen ยังไม่ถูกบันทึก ตัวเลข Token เป็นเพียงต้นทุนขั้นต่ำ "
            "ไม่ใช่ต้นทุนเต็มต่อภาพ"
        ),
        "",
        "## Token Totals",
        "",
        f"- Input tokens: {tokens['input_tokens']:,}",
        f"- Cached input tokens: {tokens['cached_input_tokens']:,}",
        f"- Uncached input tokens: {tokens['uncached_input_tokens']:,}",
        f"- Output tokens: {tokens['output_tokens']:,}",
        f"- Reasoning output tokens: {tokens['reasoning_output_tokens']:,}",
        f"- Total tokens: {tokens['total_tokens']:,}",
        "",
        "## Per Image",
        "",
        "- Basis: exported image (compatibility section)",
        f"- Model calls/image: {per_image['model_calls']}",
        f"- Tokens/image: {per_image['total_tokens']}",
        f"- Token cost/image: {per_image['token_cost_thb']}",
        f"- ImageGen cost/image: {per_image['image_generation_cost_thb']}",
        f"- Full cost/image: {per_image['full_cost_thb']}",
        f"- Known cost lower bound/image: {per_image['known_cost_thb']}",
        "",
        "## Cost By Station",
        "",
        "| Station | Model | Turns | Calls | Wall sec | Input | Cached | Output | Token cost THB |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    timing = summary.get("timing")
    if isinstance(timing, dict):
        bottleneck = timing.get("bottleneck", {})
        time_lines = [
            "## Time And Bottleneck",
            "",
            f"- Total wall time from queue: {float(timing.get('elapsed_seconds') or 0) / 60:.1f} min",
            (
                "- Queue wait: "
                + (
                    f"{float(timing['queue_wait_seconds']) / 60:.1f} min"
                    if isinstance(
                        timing.get("queue_wait_seconds"),
                        (int, float),
                    )
                    else "unavailable for legacy result-only events"
                )
            ),
            (
                "- Execution time: "
                + (
                    f"{float(timing['execution_time_seconds']) / 60:.1f} min"
                    if isinstance(
                        timing.get("execution_time_seconds"),
                        (int, float),
                    )
                    else "unavailable for legacy result-only events"
                )
            ),
            f"- Timing mode: {timing.get('timing_mode') or 'legacy'}",
            (
                "- Summed station active time: "
                f"{float(summary.get('station_active_time_seconds_summed') or 0) / 60:.1f} min "
                "(may overlap; do not treat as user elapsed time)"
            ),
            (
                "- Critical-path bottleneck: "
                f"{bottleneck.get('station') or 'ไม่ทราบ'} "
                f"({float(bottleneck.get('elapsed_seconds') or 0) / 60:.1f} min)"
            ),
            f"- Repair cycles: {len(timing.get('repair_cycles', []))}",
            f"- Repair-cycle elapsed: {float(timing.get('repair_elapsed_seconds') or 0) / 60:.1f} min",
            f"- System errors: {len(timing.get('system_error_events', []))}",
            (
                "- Known system-error elapsed: "
                f"{float(timing.get('system_error_elapsed_seconds_known') or 0) / 60:.1f} min"
            ),
            "",
            "| Critical-path station | Elapsed min |",
            "| --- | ---: |",
        ]
        for station, duration in timing.get(
            "station_elapsed_seconds",
            {},
        ).items():
            time_lines.append(
                f"| {station} | {float(duration) / 60:.1f} |"
            )
        time_lines.append("")
        cost_heading = lines.index("## Cost By Station")
        lines[cost_heading:cost_heading] = time_lines
    for row in summary["stations"]:
        lines.append(
            f"| {row['station']} | {row['model']} | {len(row['turn_ids'])} | "
            f"{row['model_calls']} | {row['wall_time_seconds']:.1f} | "
            f"{row['input_tokens']:,} | {row['cached_input_tokens']:,} | "
            f"{row['output_tokens']:,} | {row['token_cost_thb']:.2f} |"
        )
    lines.extend([
        "",
        "## Cost Buckets",
        "",
        "| Bucket | Turns | Calls | Tokens | Token cost THB |",
        "| --- | ---: | ---: | ---: | ---: |",
    ])
    for bucket in ("normal_work", "delta_repair", "incident_overhead"):
        row = summary["cost_buckets"][bucket]
        lines.append(
            f"| {bucket} | {row['turns']} | {row['model_calls']} | "
            f"{row['total_tokens']:,} | {row['token_cost_thb']:.2f} |"
        )
    lines.extend([
        "",
        "## Deduplication",
        "",
        f"- Unique turn IDs: {summary['unique_turn_count']}",
        f"- Duplicate turn references removed: {len(summary['deduplicated_turn_ids'])}",
        "",
        "## Diagnosis",
        "",
        f"- Level: {summary['diagnosis']['level']}",
    ])
    lines.extend(f"- {reason}" for reason in summary["diagnosis"]["reasons"])
    lines.extend(["", summary["note"], ""])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--run-group-id")
    parser.add_argument("--session-map", required=True)
    parser.add_argument("--turn-id-map", required=True)
    parser.add_argument("--cost-bucket-map", default="{}")
    parser.add_argument("--summary-md", required=True)
    parser.add_argument("--summary-json")
    parser.add_argument("--model-map", default="{}")
    parser.add_argument("--job-type", default="unknown")
    parser.add_argument("--run-mode", default="NORMAL_RUN")
    parser.add_argument("--status", default="FINAL_DONE")
    parser.add_argument("--requested-prompts", type=int)
    parser.add_argument("--final-images", type=int, default=0)
    parser.add_argument("--imagegen-calls", type=int, default=0)
    parser.add_argument("--image-generation-cost-thb", type=float)
    parser.add_argument(
        "--timing-json",
        help=(
            "Canonical wcb_job_timing.py JSON for the exact same "
            "execution window"
        ),
    )
    parser.add_argument("--usd-thb", type=float, default=33.631)
    parser.add_argument("--input-usd-per-m", type=float, default=5.0)
    parser.add_argument("--cached-input-usd-per-m", type=float, default=0.5)
    parser.add_argument("--output-usd-per-m", type=float, default=30.0)
    parser.add_argument("--after", required=True, help="Inclusive ISO job start timestamp")
    parser.add_argument("--before", required=True, help="Inclusive ISO job end timestamp")
    parser.add_argument(
        "--config",
        default=str(Path(__file__).resolve().parents[1] / "config/wcb_factory.json"),
    )
    args = parser.parse_args()

    after = parse_time(args.after)
    before = parse_time(args.before)
    if after > before:
        raise SystemExit("--after must be at or before --before")
    for label, value in (
        ("--requested-prompts", args.requested_prompts),
        ("--final-images", args.final_images),
        ("--imagegen-calls", args.imagegen_calls),
        ("--image-generation-cost-thb", args.image_generation_cost_thb),
    ):
        if value is not None and value < 0:
            raise SystemExit(f"{label} must be non-negative")
    timing = load_timing(
        args.timing_json,
        args.job_id,
        after,
        before,
    )
    session_map = json.loads(args.session_map)
    if not isinstance(session_map, dict):
        raise ValueError("--session-map must be a JSON object")
    turn_map = normalize_turn_map(json.loads(args.turn_id_map))
    model_map = json.loads(args.model_map)
    bucket_map = json.loads(args.cost_bucket_map)
    if not isinstance(model_map, dict) or not isinstance(bucket_map, dict):
        raise ValueError("--model-map and --cost-bucket-map must be JSON objects")
    resolved_model_map = {
        **load_expected_models(args.config),
        **{str(station): str(model) for station, model in model_map.items()},
    }
    if set(turn_map) != set(session_map):
        raise ValueError(
            "--turn-id-map keys must exactly match --session-map keys: "
            f"turn_only={sorted(set(turn_map) - set(session_map))}, "
            f"session_only={sorted(set(session_map) - set(turn_map))}"
        )
    unknown_buckets = sorted(
        {str(value) for value in bucket_map.values()} - VALID_BUCKETS
    )
    if unknown_buckets:
        raise ValueError(f"invalid cost buckets: {unknown_buckets}")

    rows = []
    selected_turns: list[dict[str, Any]] = []
    seen_turn_ids: set[str] = set()
    duplicate_turn_ids: list[str] = []
    missing_turn_ids: dict[str, list[str]] = {}
    incomplete_turn_ids: dict[str, list[str]] = {}
    for station, raw_path in session_map.items():
        path = Path(str(raw_path)).expanduser()
        requested = turn_map.get(str(station), [])
        available = collect_turns(path, after, before) if path.is_file() else {}
        station_turns = []
        for turn_id in requested:
            if turn_id not in available:
                missing_turn_ids.setdefault(str(station), []).append(turn_id)
                continue
            if turn_id in seen_turn_ids:
                duplicate_turn_ids.append(turn_id)
                continue
            turn = available[turn_id]
            if turn.get("completed_at") is None or turn.get("duration_ms") is None:
                incomplete_turn_ids.setdefault(str(station), []).append(turn_id)
                continue
            seen_turn_ids.add(turn_id)
            turn["station"] = str(station)
            turn["bucket"] = str(bucket_map.get(turn_id, "normal_work"))
            turn["token_cost_thb"] = turn_cost(turn, args)
            station_turns.append(turn)
            selected_turns.append(turn)

        usage = zero_usage()
        calls = 0
        wall_ms = 0
        max_input = 0
        for turn in station_turns:
            add_usage(usage, turn["usage"])
            calls += int(turn["model_calls"])
            wall_ms += int(turn.get("duration_ms") or 0)
            max_input = max(max_input, int(turn["max_input_tokens_per_call"]))
        rows.append({
            "job_id": args.job_id,
            "station": str(station),
            "model": str(resolved_model_map.get(station, "unknown")),
            "status": (
                "PASS"
                if str(station) not in missing_turn_ids
                and str(station) not in incomplete_turn_ids
                else "TURN_ID_MISSING"
                if str(station) in missing_turn_ids
                else "TURN_INCOMPLETE"
            ),
            "session_path": str(path),
            "turn_ids": [turn["turn_id"] for turn in station_turns],
            "model_calls": calls,
            "wall_time_seconds": round(wall_ms / 1000, 3),
            "avg_input_tokens_per_call": round(usage["input_tokens"] / calls) if calls else 0,
            "max_input_tokens_per_call": max_input,
            "token_cost_thb": round(sum(float(turn["token_cost_thb"]) for turn in station_turns), 2),
            **usage,
        })

    totals = zero_usage()
    total_calls = 0
    total_cost = 0.0
    total_wall = 0.0
    buckets = {
        bucket: {
            "turns": 0,
            "model_calls": 0,
            "total_tokens": 0,
            "token_cost_thb": 0.0,
        }
        for bucket in VALID_BUCKETS
    }
    for row in rows:
        add_usage(totals, row)
        total_calls += int(row["model_calls"])
        total_cost += float(row["token_cost_thb"])
        total_wall += float(row["wall_time_seconds"])
    for turn in selected_turns:
        bucket = buckets[turn["bucket"]]
        bucket["turns"] += 1
        bucket["model_calls"] += int(turn["model_calls"])
        bucket["total_tokens"] += int(turn["usage"]["total_tokens"])
        bucket["token_cost_thb"] = round(
            float(bucket["token_cost_thb"]) + float(turn["token_cost_thb"]),
            2,
        )

    token_cost = round(total_cost, 2)
    image_generation_cost = args.image_generation_cost_thb
    known_total = token_cost + float(image_generation_cost or 0)
    full_cost = known_total if image_generation_cost is not None else None
    images = args.final_images
    unit_cost_summary = {
        "per_requested_prompt": unit_costs(
            args.requested_prompts,
            token_cost,
            image_generation_cost,
        ),
        "per_imagegen_call": unit_costs(
            args.imagegen_calls,
            token_cost,
            image_generation_cost,
        ),
        "per_exported_image": unit_costs(
            images,
            token_cost,
            image_generation_cost,
        ),
    }
    exported_costs = unit_cost_summary["per_exported_image"]
    per_image = {
        "model_calls": round(total_calls / images, 2) if images else None,
        "total_tokens": round(totals["total_tokens"] / images) if images else None,
        "token_cost_thb": exported_costs["token_cost_thb"],
        "image_generation_cost_thb": exported_costs[
            "image_generation_cost_thb"
        ],
        "full_cost_thb": exported_costs["full_cost_thb"],
        "full_cost_status": exported_costs["full_cost_status"],
        "known_cost_thb": exported_costs["known_cost_lower_bound_thb"],
        "basis": "exported_image",
    }
    complete = not missing_turn_ids and not incomplete_turn_ids
    thresholds = load_thresholds(args.config)
    average_input_tokens = (
        round(totals["input_tokens"] / total_calls)
        if total_calls
        else 0
    )
    call_target = int(
        thresholds.get("job_model_calls_target_max") or 150
    )
    average_input_target = int(
        thresholds.get("avg_input_tokens_per_call_target_max") or 100000
    )
    summary = {
        "schema_version": 5,
        "job_id": args.job_id,
        "run_group_id": args.run_group_id or args.job_id,
        "status": args.status,
        "token_ledger_status": "RECORDED" if complete else "INCOMPLETE_TURN_MAP",
        "job_type": args.job_type,
        "run_mode": args.run_mode,
        "requested_prompts": args.requested_prompts,
        "final_images": images,
        "ledger_mode": "execution_window_deduplicated",
        "created_at": now_iso(),
        "execution_window": {"after": args.after, "before": args.before},
        "pricing_assumption": {
            "usd_thb": args.usd_thb,
            "input_usd_per_m": args.input_usd_per_m,
            "cached_input_usd_per_m": args.cached_input_usd_per_m,
            "output_usd_per_m": args.output_usd_per_m,
        },
        "model_calls": total_calls,
        "efficiency_targets": {
            "status": (
                "PASS"
                if total_calls <= call_target
                and average_input_tokens <= average_input_target
                else "TARGET_EXCEEDED"
            ),
            "warning_only": True,
            "model_calls_target_max": call_target,
            "avg_input_tokens_per_call_target_max": average_input_target,
            "avg_input_tokens_per_call": average_input_tokens,
        },
        "models": sorted({
            str(row["model"])
            for row in rows
            if str(row["model"]) != "unknown"
        }),
        "station_wall_time_seconds": round(total_wall, 3),
        "station_active_time_seconds_summed": round(total_wall, 3),
        "timing_status": (
            "RECORDED" if timing is not None else "NOT_SUPPLIED"
        ),
        "timing": timing,
        "tokens": {
            **totals,
            "uncached_input_tokens": max(
                0,
                totals["input_tokens"] - totals["cached_input_tokens"],
            ),
        },
        "token_cost_thb": token_cost,
        "image_generation": {
            "calls": args.imagegen_calls,
            "cost_thb": image_generation_cost,
            "cost_status": "RECORDED" if image_generation_cost is not None else "UNAVAILABLE_NOT_GUESSED",
        },
        "costs": {
            "token_cost_thb": token_cost,
            "image_generation_cost_thb": image_generation_cost,
            "full_cost_thb": round(full_cost, 2) if full_cost is not None else None,
            "full_cost_status": (
                "RECORDED"
                if full_cost is not None
                else "UNAVAILABLE_IMAGEGEN_NOT_RECORDED"
            ),
            "known_cost_lower_bound_thb": round(known_total, 2),
        },
        "known_total_cost_thb": round(known_total, 2),
        "unit_costs": unit_cost_summary,
        "per_image": per_image,
        "cost_buckets": buckets,
        "unique_turn_count": len(seen_turn_ids),
        "deduplicated_turn_ids": sorted(set(duplicate_turn_ids)),
        "missing_turn_ids": missing_turn_ids,
        "incomplete_turn_ids": incomplete_turn_ids,
        "stations": rows,
        "note": (
            "Exact-window ledger from explicitly recorded turn IDs. Duplicate "
            "copied turn references are counted once. Per-unit costs use separate "
            "denominators for requested Prompts, ImageGen calls, and exported "
            "images. Full cost is reported only when ImageGen billing evidence "
            "is supplied."
        ),
    }
    summary["diagnosis"] = diagnose(summary, thresholds)
    summary_md = Path(args.summary_md)
    summary_md.parent.mkdir(parents=True, exist_ok=True)
    summary_md.write_text(render_markdown(summary), encoding="utf-8")
    if args.summary_json:
        output_json = Path(args.summary_json)
        output_json.parent.mkdir(parents=True, exist_ok=True)
        output_json.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    print(json.dumps({
        "status": "PASS" if complete else "INCOMPLETE_TURN_MAP",
        "job_id": args.job_id,
        "summary_md": str(summary_md),
        "unique_turn_count": len(seen_turn_ids),
        "deduplicated_turn_count": len(set(duplicate_turn_ids)),
        "missing_turn_ids": missing_turn_ids,
        "incomplete_turn_ids": incomplete_turn_ids,
    }, ensure_ascii=False))
    return 0 if complete else 1


if __name__ == "__main__":
    raise SystemExit(main())
