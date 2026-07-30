#!/usr/bin/env python3
"""Run deterministic WCB repair stages as one checksum-bound transaction."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from wcb_repair_subset import load_active_subset, sha256_json, subset_identity


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/wcb_factory.json"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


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


def update_card_facts(
    card_path: Path,
    updates: dict[str, Any],
) -> dict[str, Any]:
    lock_path = card_path.with_suffix(".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        card = load_json(card_path)
        card.setdefault("state", {}).setdefault("facts", {}).update(updates)
        atomic_json(card_path, card)
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    return card


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_json(command: list[str]) -> dict[str, Any]:
    result = subprocess.run(
        command,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode not in {0, 1}:
        raise RuntimeError(
            f"command failed ({result.returncode}): {' '.join(command)}\n"
            f"{result.stderr or result.stdout}"
        )
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"command returned invalid JSON: {' '.join(command)}\n"
            f"{result.stdout}"
        ) from exc
    if result.returncode == 1 or str(payload.get("status", "")).upper() in {
        "BLOCKED",
        "STOP",
    }:
        raise RuntimeError(
            f"command reported terminal failure: {' '.join(command)}\n"
            f"{result.stdout}"
        )
    return payload


def workspace_path(raw: str, workspace: Path) -> Path:
    path = Path(raw)
    return path.resolve() if path.is_absolute() else (workspace / path).resolve()


def production_sources(
    production: dict[str, Any],
    prompts: list[str],
    workspace: Path,
) -> list[tuple[str, Path, str]]:
    raw_files = production.get("files", {})
    if not isinstance(raw_files, dict):
        raise ValueError("production manifest files must be an object")
    rows: list[tuple[str, Path, str]] = []
    for prompt in prompts:
        row = raw_files.get(prompt)
        if not isinstance(row, dict):
            raise ValueError(f"{prompt}: production row missing")
        source = workspace_path(str(row.get("path") or ""), workspace)
        expected_sha = str(row.get("sha256") or "")
        if not source.is_file() or sha256_file(source) != expected_sha:
            raise ValueError(f"{prompt}: production source checksum mismatch")
        rows.append((prompt, source, expected_sha))
    return rows


def normalized_fact_rows(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    raw = payload.get("images", payload.get("items"))
    if isinstance(raw, dict):
        return {
            str(prompt): row
            for prompt, row in raw.items()
            if isinstance(row, dict)
        }
    if isinstance(raw, list):
        return {
            str(row.get("prompt")): row
            for row in raw
            if isinstance(row, dict) and row.get("prompt")
        }
    raise ValueError("fact sheet must contain Prompt-indexed images/items")


def validate_subset_snapshot(
    card: dict[str, Any],
    subset: dict[str, Any],
) -> tuple[str, list[str]]:
    items = subset.get("items")
    prompts = subset.get("prompts")
    if (
        not isinstance(items, dict)
        or not isinstance(prompts, list)
        or not prompts
        or set(prompts) != set(items)
    ):
        raise SystemExit("repair subset snapshot is malformed")
    expected = sha256_json(subset_identity(
        str(card.get("job_id") or ""),
        str(card.get("workflow_version") or ""),
        items,
    ))
    if subset.get("subset_sha256") != expected:
        raise SystemExit("repair subset snapshot checksum mismatch")
    return expected, list(prompts)


def complete_transaction(
    card_path: Path,
    workspace: Path,
    agent06_path: Path,
    agent04_path: Path | None,
) -> int:
    card = load_json(card_path)
    facts = card.get("state", {}).get("facts", {})
    subset = load_active_subset(card, workspace)
    if subset is None:
        subset = facts.get("last_repair_subset")
    if not isinstance(subset, dict):
        raise SystemExit("repair subset is missing from job state")
    subset_sha, prompts = validate_subset_snapshot(card, subset)
    transaction_raw = str(facts.get("repair_transaction_path") or "")
    if not transaction_raw:
        raise SystemExit("repair transaction path is missing from job state")
    transaction_path = workspace_path(transaction_raw, workspace)
    if not transaction_path.is_file():
        raise SystemExit("repair transaction manifest is missing")
    transaction = load_json(transaction_path)
    if (
        transaction.get("job_id") != card.get("job_id")
        or transaction.get("workflow_version") != card.get("workflow_version")
        or transaction.get("repair_subset_sha256") != subset_sha
        or set(transaction.get("active_prompt_subset", [])) != set(prompts)
    ):
        raise SystemExit("repair transaction manifest identity mismatch")
    qc_step = transaction.get("steps", {}).get("REVIEW_QC_PACKET", {})
    qc_raw = str(qc_step.get("packet") or "")
    if not qc_raw:
        raise SystemExit("repair transaction QC packet path is missing")
    qc_path = workspace_path(qc_raw, workspace)
    if not qc_path.is_file():
        raise SystemExit("repair transaction QC packet is missing")
    qc_packet = load_json(qc_path)
    expected_items = qc_packet.get("items", {})

    agent06 = load_json(agent06_path)
    if (
        agent06.get("job_id") != card.get("job_id")
        or agent06.get("workflow_version") != card.get("workflow_version")
        or agent06.get("repair_subset_sha256") != subset_sha
    ):
        raise SystemExit("Agent06 repair transaction identity mismatch")
    language_rows = normalized_fact_rows(agent06)
    if set(language_rows) != set(prompts):
        raise SystemExit("Agent06 repair Prompt coverage mismatch")
    for prompt in prompts:
        actual_sha = str(
            language_rows[prompt].get("image_sha256")
            or language_rows[prompt].get("sha256")
            or ""
        )
        expected_sha = str(
            expected_items.get(prompt, {}).get("image_sha256") or ""
        )
        if actual_sha != expected_sha:
            raise SystemExit(f"Agent06 {prompt} image checksum mismatch")
    visual_prompts = [
        prompt
        for prompt in prompts
        if str(
            language_rows[prompt].get("status")
            or language_rows[prompt].get("decision")
            or "LANGUAGE_PASS"
        ) in {"LANGUAGE_PASS", "NO_VISIBLE_TEXT_CONFIRMED"}
    ]
    transaction.setdefault("steps", {})["Agent06"] = {
        "status": "PASS",
        "facts": str(agent06_path),
        "facts_sha256": sha256_file(agent06_path),
        "repair_subset_sha256": subset_sha,
        "visual_handoff_prompts": visual_prompts,
    }

    if visual_prompts:
        if agent04_path is None:
            raise SystemExit(
                "--agent04-facts is required for Language-QC-passed Prompts"
            )
        agent04 = load_json(agent04_path)
        if (
            agent04.get("job_id") != card.get("job_id")
            or agent04.get("workflow_version") != card.get("workflow_version")
            or agent04.get("repair_subset_sha256") != subset_sha
        ):
            raise SystemExit("Agent04 repair transaction identity mismatch")
        visual_rows = normalized_fact_rows(agent04)
        if set(visual_rows) != set(visual_prompts):
            raise SystemExit(
                "Agent04 repair Prompt coverage must exactly match "
                "Language-QC-passed Prompts"
            )
        for prompt in visual_prompts:
            actual_sha = str(
                visual_rows[prompt].get("image_sha256")
                or visual_rows[prompt].get("sha256")
                or ""
            )
            expected_sha = str(
                expected_items.get(prompt, {}).get("image_sha256") or ""
            )
            if actual_sha != expected_sha:
                raise SystemExit(f"Agent04 {prompt} image checksum mismatch")
        transaction["steps"]["Agent04"] = {
            "status": "PASS",
            "facts": str(agent04_path),
            "facts_sha256": sha256_file(agent04_path),
            "repair_subset_sha256": subset_sha,
            "prompt_coverage": visual_prompts,
        }
    else:
        transaction["steps"]["Agent04"] = {
            "status": "SKIPPED_NO_LANGUAGE_PASS",
            "repair_subset_sha256": subset_sha,
            "prompt_coverage": [],
        }

    transaction["status"] = "QC_TERMINAL"
    transaction["updated_at"] = now_iso()
    atomic_json(transaction_path, transaction)
    card = update_card_facts(card_path, {
        "repair_transaction_status": "QC_TERMINAL",
        "repair_transaction_path": str(transaction_path),
    })
    print(json.dumps({
        "status": "PASS",
        "job_id": card["job_id"],
        "repair_subset_sha256": subset_sha,
        "transaction": str(transaction_path),
        "next_station": "MCP_WEBP_EXPORT_OR_NEXT_REPAIR",
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-card", required=True)
    parser.add_argument("--contract")
    parser.add_argument("--agent06-facts")
    parser.add_argument("--agent04-facts")
    parser.add_argument("--workspace", default=str(ROOT))
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    args = parser.parse_args()

    workspace = Path(args.workspace).resolve()
    card_path = Path(args.job_card).resolve()
    config_path = Path(args.config).resolve()
    completing = bool(args.agent06_facts or args.agent04_facts)
    if completing:
        if not args.agent06_facts:
            raise SystemExit("--agent06-facts is required")
        return complete_transaction(
            card_path,
            workspace,
            Path(args.agent06_facts).resolve(),
            (
                Path(args.agent04_facts).resolve()
                if args.agent04_facts
                else None
            ),
        )
    if not args.contract:
        raise SystemExit("--contract is required to start a repair transaction")
    card = load_json(card_path)
    subset = load_active_subset(card, workspace, required=True)
    assert subset is not None
    prompts = list(subset["prompts"])
    subset_sha = str(subset["subset_sha256"])
    job_id = str(card["job_id"])
    transaction_dir = (
        workspace
        / "jobs/Image Producer/Report"
        / job_id
        / "repair-transactions"
        / subset_sha
    )
    transaction_path = transaction_dir / "repair-transaction.json"
    production_path = (
        workspace
        / "jobs/Image Producer/Report"
        / job_id
        / "production-manifest.json"
    )
    production = load_json(production_path)
    if (
        production.get("run_mode") != "DELTA_RUN"
        or production.get("repair_subset_sha256") != subset_sha
        or set(production.get("processing_set", [])) != set(prompts)
    ):
        raise SystemExit("Agent02 production manifest repair transaction mismatch")
    sources = production_sources(production, prompts, workspace)

    transaction: dict[str, Any] = {
        "schema_version": 1,
        "workflow_version": card.get("workflow_version"),
        "job_id": job_id,
        "status": "RUNNING_DETERMINISTIC_STAGES",
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "active_prompt_subset": prompts,
        "repair_subset_sha256": subset_sha,
        "repair_round_by_prompt": {
            prompt: subset["items"][prompt]["repair_round"]
            for prompt in prompts
        },
        "steps": {
            "Agent02": {
                "status": "PASS",
                "manifest": str(production_path),
                "manifest_sha256": sha256_file(production_path),
            }
        },
    }
    atomic_json(transaction_path, transaction)

    run_json([
        sys.executable,
        str(ROOT / "scripts/wcb_job_state.py"),
        "station-start",
        "--job-card",
        str(card_path),
        "--station",
        "RESIZE_SCRIPT",
    ])
    resize_command = [
        sys.executable,
        str(ROOT / "scripts/wcb_resize_reframe.py"),
        "--job-id",
        job_id,
        "--job-card",
        str(card_path),
        "--workspace",
        str(workspace),
        "--config",
        str(config_path),
    ]
    for prompt, source, _ in sources:
        resize_command.extend(["--prompt", prompt, "--source", str(source)])
    resize = run_json(resize_command)
    resize_result = Path(str(resize["result"])).resolve()
    run_json([
        sys.executable,
        str(ROOT / "scripts/wcb_job_state.py"),
        "advance",
        "--job-card",
        str(card_path),
        "--result",
        str(resize_result),
        "--workspace",
        str(workspace),
        "--config",
        str(config_path),
    ])
    resize_manifest = resize_result.with_name("resize-reframe-manifest.json")
    transaction["steps"]["RESIZE_SCRIPT"] = {
        "status": "PASS",
        "manifest": str(resize_manifest),
        "manifest_sha256": sha256_file(resize_manifest),
        "repair_subset_sha256": subset_sha,
    }
    transaction["updated_at"] = now_iso()
    atomic_json(transaction_path, transaction)

    run_json([
        sys.executable,
        str(ROOT / "scripts/wcb_job_state.py"),
        "station-start",
        "--job-card",
        str(card_path),
        "--station",
        "LOGO_SCRIPT",
    ])
    logo = run_json([
        sys.executable,
        str(ROOT / "scripts/wcb_place_logo.py"),
        "--job-id",
        job_id,
        "--job-card",
        str(card_path),
        "--workspace",
        str(workspace),
        "--config",
        str(config_path),
    ])
    logo_result = workspace_path(str(logo["station_result"]), workspace)
    run_json([
        sys.executable,
        str(ROOT / "scripts/wcb_job_state.py"),
        "advance",
        "--job-card",
        str(card_path),
        "--result",
        str(logo_result),
        "--workspace",
        str(workspace),
        "--config",
        str(config_path),
    ])
    logo_manifest = logo_result.with_name("logo-placement-manifest.json")
    transaction["steps"]["LOGO_SCRIPT"] = {
        "status": "PASS",
        "manifest": str(logo_manifest),
        "manifest_sha256": sha256_file(logo_manifest),
        "repair_subset_sha256": subset_sha,
    }
    transaction["updated_at"] = now_iso()
    atomic_json(transaction_path, transaction)

    qc = run_json([
        sys.executable,
        str(ROOT / "scripts/wcb_review_qc_packet.py"),
        "--job-card",
        str(card_path),
        "--contract",
        str(Path(args.contract).resolve()),
        "--workspace",
        str(workspace),
        "--config",
        str(config_path),
    ])
    qc_path = workspace_path(str(qc["packet"]), workspace)
    qc_packet = load_json(qc_path)
    if (
        qc_packet.get("repair_subset_sha256") != subset_sha
        or set(qc_packet.get("processing_set", [])) != set(prompts)
    ):
        raise SystemExit("review QC packet repair transaction mismatch")
    transaction["steps"]["REVIEW_QC_PACKET"] = {
        "status": "PASS",
        "packet": str(qc_path),
        "packet_sha256": sha256_file(qc_path),
        "per_prompt_packets": qc.get("per_prompt_packets", {}),
        "repair_subset_sha256": subset_sha,
    }
    transaction["status"] = "AWAITING_AGENT06"
    transaction["updated_at"] = now_iso()
    atomic_json(transaction_path, transaction)

    update_card_facts(card_path, {
        "repair_transaction_status": "AWAITING_AGENT06",
        "repair_transaction_path": str(transaction_path),
        "repair_subset_sha256": subset_sha,
    })
    print(json.dumps({
        "status": "PASS",
        "job_id": job_id,
        "active_prompt_subset": prompts,
        "repair_subset_sha256": subset_sha,
        "transaction": str(transaction_path),
        "next_station": "Agent06",
        "per_prompt_packets": qc.get("per_prompt_packets", {}),
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
