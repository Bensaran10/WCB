from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image


REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"
JOB_ID = "test_review_job"
WORKFLOW = "2026.test.1"


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_script(name: str, *arguments: str, expected: int = 0) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / name), *arguments],
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != expected:
        raise AssertionError(
            f"{name} returned {result.returncode}, expected {expected}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ReviewFixture:
    def __init__(self, root: Path, prompts: int = 4) -> None:
        self.root = root
        self.required = [f"Prompt{number}" for number in range(1, prompts + 1)]
        self.config_path = root / "config.json"
        self.card_path = (
            root
            / "jobs/Project Manager/Report ประจำวัน"
            / JOB_ID
            / "job-card.json"
        )
        self.agent01_dir = root / "jobs/Prompt checker/output" / JOB_ID
        self.manifest_path = self.agent01_dir / "prompt-checker-manifest.json"
        self.contract_path = self.agent01_dir / "review-generation-contract.json"
        self.logo_asset = root / "assets/Brand Logo/Logo WCB.png"
        self.brief = self.agent01_dir / "brief.md"
        self.style = self.agent01_dir / "batch-style-guide.md"
        self.logo_asset.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (50, 20), (20, 39, 31, 255)).save(self.logo_asset)
        self.brief.parent.mkdir(parents=True, exist_ok=True)
        self.brief.write_text("brief", encoding="utf-8")
        self.style.write_text("style", encoding="utf-8")

        self.config = {
            "workflow_version": WORKFLOW,
            "review_efficiency": {
                "contract_schema_version": 1,
                "contract_path": "jobs/Prompt checker/output/{job_id}/review-generation-contract.json",
                "registered_lanes": ["Agent02A", "Agent02B", "Agent02C"],
                "owner_assignment": "stable_contiguous_balanced",
            },
            "registered_station_tasks": {
                lane: {"thread_id": f"thread-{lane}"}
                for lane in ("Agent02A", "Agent02B", "Agent02C")
            },
            "logo": {
                "asset": "assets/Brand Logo/Logo WCB.png",
                "families": {
                    "Family B": {"x": 801, "y": 19, "width": 207, "height": 51}
                },
            },
            "review_pre_qc": {"contact_sheet_columns": 2, "zoom_scale": 2},
            "delta_reuse_policy": {
                "required_dependency_keys": [
                    "workflow_version",
                    "prompt_sha256",
                    "notes_sha256",
                    "brief_sha256",
                    "style_sha256",
                    "asset_set_sha256",
                    "producer_sha256",
                    "resized_sha256",
                    "logo_asset_sha256",
                    "logo_output_sha256",
                ]
            },
        }
        write_json(self.config_path, self.config)
        write_json(
            self.card_path,
            {
                "job_id": JOB_ID,
                "job_type": "review",
                "workflow_version": WORKFLOW,
                "required_set": self.required,
            },
        )

        maps = {
            "prompt_paths_by_prompt": {},
            "notes_paths_by_prompt": {},
            "asset_paths_by_prompt": {},
            "visible_text_by_prompt": {},
            "on_image_language_by_prompt": {},
            "pii_by_prompt": {},
            "logo_safe_zone_by_prompt": {},
            "locked_filenames": {},
            "family_by_prompt": {},
        }
        for prompt in self.required:
            source_dir = root / "source" / prompt
            source_dir.mkdir(parents=True, exist_ok=True)
            prompt_file = source_dir / "prompt.md"
            notes_file = source_dir / "notes.md"
            asset_file = source_dir / "asset.png"
            prompt_file.write_text(f"prompt {prompt}", encoding="utf-8")
            notes_file.write_text(f"notes {prompt}", encoding="utf-8")
            Image.new("RGB", (20, 20), (200, int(prompt[6:]), 20)).save(asset_file)
            maps["prompt_paths_by_prompt"][prompt] = str(prompt_file.relative_to(root))
            maps["notes_paths_by_prompt"][prompt] = str(notes_file.relative_to(root))
            maps["asset_paths_by_prompt"][prompt] = [str(asset_file.relative_to(root))]
            maps["visible_text_by_prompt"][prompt] = [f"TEXT {prompt}"]
            maps["on_image_language_by_prompt"][prompt] = "English"
            maps["pii_by_prompt"][prompt] = {
                "requires_redaction": False,
                "redaction_verified": False,
            }
            maps["logo_safe_zone_by_prompt"][prompt] = {"text_bbox": [0, 0, 700, 200]}
            maps["locked_filenames"][prompt] = f"{prompt}.png"
            maps["family_by_prompt"][prompt] = "Family B"
        self.manifest = {
            "job_id": JOB_ID,
            "pass_set": self.required,
            "brief_path": str(self.brief.relative_to(root)),
            "style_path": str(self.style.relative_to(root)),
            **maps,
        }
        write_json(self.manifest_path, self.manifest)

    def build_contract(self, expected: int = 0) -> subprocess.CompletedProcess[str]:
        return run_script(
            "wcb_build_review_contract.py",
            "--job-card",
            str(self.card_path),
            "--manifest",
            str(self.manifest_path),
            "--workspace",
            str(self.root),
            "--config",
            str(self.config_path),
            expected=expected,
        )

    def prepare_and_collect(self) -> dict:
        self.build_contract()
        run_script(
            "wcb_review_controller.py",
            "prepare",
            "--job-card",
            str(self.card_path),
            "--contract",
            str(self.contract_path),
            "--workspace",
            str(self.root),
            "--config",
            str(self.config_path),
        )
        contract = json.loads(self.contract_path.read_text(encoding="utf-8"))
        output_dir = self.root / "jobs/Image Producer/output" / JOB_ID
        output_dir.mkdir(parents=True, exist_ok=True)
        accounting = {}
        for prompt in self.required:
            Image.new("RGB", (1200, 700), (30, int(prompt[6:]) * 20, 60)).save(
                output_dir / f"{prompt}.png"
            )
            accounting[prompt] = {
                "owner_lane": contract["owner_by_prompt"][prompt],
                "imagegen_calls": 1,
                "returned_images": 1,
                "preview_created": False,
                "alternate_created": False,
                "multi_candidate_canvas": False,
                "single_full_frame": True,
                "output_file": f"{prompt}.png",
            }
        accounting_path = self.root / "accounting.json"
        write_json(accounting_path, {"generation_accounting": accounting})
        run_script(
            "wcb_review_controller.py",
            "collect",
            "--job-card",
            str(self.card_path),
            "--contract",
            str(self.contract_path),
            "--generation-accounting",
            str(accounting_path),
            "--workspace",
            str(self.root),
            "--config",
            str(self.config_path),
        )
        return contract

    def build_qc_packet(self) -> Path:
        contract = self.prepare_and_collect()
        production_path = (
            self.root
            / "jobs/Image Producer/Report"
            / JOB_ID
            / "production-manifest.json"
        )
        production = json.loads(production_path.read_text(encoding="utf-8"))
        resize_dir = self.root / "jobs/Resize Script/output" / JOB_ID
        logo_dir = self.root / "jobs/Logo Placer/output" / JOB_ID
        resize_rows = []
        logo_rows = []
        for prompt in self.required:
            image = Image.new("RGB", (1024, 576), (35, int(prompt[6:]) * 25, 65))
            resize_png = resize_dir / f"{prompt}.png"
            logo_png = logo_dir / f"{prompt}.png"
            resize_png.parent.mkdir(parents=True, exist_ok=True)
            logo_png.parent.mkdir(parents=True, exist_ok=True)
            image.save(resize_png)
            image.save(logo_png)
            resize_rows.append({"prompt": prompt, "sha256": sha256(resize_png)})
            logo_rows.append({
                "prompt": prompt,
                "output_sha256": sha256(logo_png),
            })
        write_json(
            resize_dir / "resize-reframe-manifest.json",
            {
                "workflow_version": WORKFLOW,
                "job_id": JOB_ID,
                "files": resize_rows,
            },
        )
        write_json(
            logo_dir / "logo-placement-manifest.json",
            {
                "workflow_version": WORKFLOW,
                "job_id": JOB_ID,
                "files": logo_rows,
            },
        )
        packet_path = self.root / "jobs/Image Producer/Report" / JOB_ID / "review-qc-packet.json"
        run_script(
            "wcb_review_qc_packet.py",
            "--job-card",
            str(self.card_path),
            "--contract",
            str(self.contract_path),
            "--workspace",
            str(self.root),
            "--config",
            str(self.config_path),
        )
        self.assert_dependencies(packet_path, production, contract)
        return packet_path

    def assert_dependencies(self, packet_path: Path, production: dict, contract: dict) -> None:
        packet = json.loads(packet_path.read_text(encoding="utf-8"))
        for prompt in self.required:
            dependencies = packet["items"][prompt]["dependencies"]
            self_owner = contract["owner_by_prompt"][prompt]
            if production["owner_by_prompt"][prompt] != self_owner:
                raise AssertionError("owner mismatch in fixture")
            if any(not value for value in dependencies.values()):
                raise AssertionError(f"missing dependency for {prompt}")


class ReviewEfficiencyTests(unittest.TestCase):
    def test_contract_balances_and_controller_isolates_lane_packets(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory))
            contract = fixture.prepare_and_collect()
            contract_bytes = fixture.contract_path.read_bytes()
            rerun = fixture.build_contract()
            self.assertEqual(json.loads(rerun.stdout)["status"], "ALREADY_DONE")
            self.assertEqual(contract_bytes, fixture.contract_path.read_bytes())
            self.assertEqual(
                contract["owner_by_prompt"],
                {
                    "Prompt1": "Agent02A",
                    "Prompt2": "Agent02A",
                    "Prompt3": "Agent02B",
                    "Prompt4": "Agent02C",
                },
            )
            for lane in ("Agent02A", "Agent02B", "Agent02C"):
                packet_path = (
                    fixture.root
                    / "jobs/Image Producer/input"
                    / JOB_ID
                    / "lanes"
                    / lane
                    / "lane-packet.json"
                )
                packet = json.loads(packet_path.read_text(encoding="utf-8"))
                self.assertEqual(
                    set(packet["assigned_prompts"]),
                    {
                        prompt
                        for prompt, owner in contract["owner_by_prompt"].items()
                        if owner == lane
                    },
                )
                self.assertFalse((packet_path.parent / "job-card.json").exists())

    def test_unverified_pii_blocks_contract(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=1)
            fixture.manifest["pii_by_prompt"]["Prompt1"] = {
                "requires_redaction": True,
                "redaction_verified": False,
            }
            write_json(fixture.manifest_path, fixture.manifest)
            result = fixture.build_contract(expected=1)
            self.assertIn("PII_PREFLIGHT_BLOCKED", result.stderr)
            self.assertFalse(fixture.contract_path.exists())

    def test_qc_packet_and_delta_dependency_modes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory))
            packet_path = fixture.build_qc_packet()
            previous = json.loads(packet_path.read_text(encoding="utf-8"))
            current = copy.deepcopy(previous)
            current["items"]["Prompt2"]["dependencies"]["producer_sha256"] = "changed"
            current_path = fixture.root / "current-qc-packet.json"
            previous_path = fixture.root / "previous-qc-packet.json"
            write_json(previous_path, previous)
            write_json(current_path, current)
            result = run_script(
                "wcb_delta_dependency_check.py",
                "--previous",
                str(previous_path),
                "--current",
                str(current_path),
                "--affected",
                "Prompt2",
                "--config",
                str(fixture.config_path),
            )
            payload = json.loads(result.stdout)
            self.assertEqual(payload["status"], "DELTA_REVIEW")
            self.assertEqual(payload["inspect_prompts"], ["Prompt2"])
            self.assertEqual(set(payload["reusable_prompts"]), {"Prompt1", "Prompt3", "Prompt4"})

            for prompt in fixture.required:
                current["items"][prompt]["dependencies"]["style_sha256"] = "global-change"
            write_json(current_path, current)
            result = run_script(
                "wcb_delta_dependency_check.py",
                "--previous",
                str(previous_path),
                "--current",
                str(current_path),
                "--affected",
                "Prompt2",
                "--config",
                str(fixture.config_path),
            )
            payload = json.loads(result.stdout)
            self.assertEqual(payload["status"], "FULL_RECHECK")
            self.assertEqual(payload["inspect_prompts"], fixture.required)

    def test_fact_merge_reuses_only_checksum_matching_pass(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=2)
            packet_path = fixture.build_qc_packet()
            packet = json.loads(packet_path.read_text(encoding="utf-8"))
            previous = {
                "job_id": JOB_ID,
                "images": [
                    {
                        "file": f"{prompt}.png",
                        "sha256": packet["items"][prompt]["image_sha256"],
                        "decision": "LANGUAGE_PASS",
                    }
                    for prompt in fixture.required
                ],
            }
            delta = {
                "job_id": JOB_ID,
                "station": "Agent06",
                "images": [{
                    "file": "Prompt2.png",
                    "sha256": packet["items"]["Prompt2"]["image_sha256"],
                    "decision": "LANGUAGE_PASS",
                }],
            }
            eligibility = {
                "job_id": JOB_ID,
                "status": "DELTA_REVIEW",
                "reusable_prompts": ["Prompt1"],
                "inspect_prompts": ["Prompt2"],
            }
            previous_path = fixture.root / "prior.json"
            delta_path = fixture.root / "delta.json"
            eligibility_path = fixture.root / "eligibility.json"
            output_path = fixture.root / "merged.json"
            write_json(previous_path, previous)
            write_json(delta_path, delta)
            write_json(eligibility_path, eligibility)
            run_script(
                "wcb_delta_fact_merge.py",
                "--previous",
                str(previous_path),
                "--delta",
                str(delta_path),
                "--eligibility",
                str(eligibility_path),
                "--current-packet",
                str(packet_path),
                "--output",
                str(output_path),
            )
            merged = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(merged["fact_sources"], {"Prompt1": "previous", "Prompt2": "delta"})

    def test_thread_health_is_recommendation_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sessions = root / "sessions/2026/07/01"
            sessions.mkdir(parents=True)
            thread_id = "thread-health-test"
            session = sessions / f"rollout-{thread_id}.jsonl"
            events = [
                {
                    "timestamp": "2026-07-01T00:00:00Z",
                    "type": "event_msg",
                    "payload": {"type": "task_started", "turn_id": "turn-health"},
                },
                {
                    "timestamp": "2026-07-01T00:00:01Z",
                    "type": "event_msg",
                    "payload": {
                        "type": "token_count",
                        "info": {
                            "last_token_usage": {"input_tokens": 120000},
                            "note": "the words system_error in ordinary text are not an event",
                        },
                    },
                },
            ]
            session.write_text("\n".join(json.dumps(event) for event in events) + "\n")
            config_path = root / "config.json"
            config = {
                "thread_health": {
                    "recommendation_only": True,
                    "status": "ROTATION_RECOMMENDED",
                    "input_token_threshold": 100000,
                    "age_days_threshold": 7,
                    "system_error_recommends_rotation": True,
                },
                "registered_station_tasks": {
                    "Agent02": {"thread_id": thread_id}
                },
            }
            write_json(config_path, config)
            before = config_path.read_bytes()
            result = run_script(
                "wcb_thread_health.py",
                "--config",
                str(config_path),
                "--sessions-root",
                str(root / "sessions"),
                "--now",
                "2026-07-10T00:00:00Z",
            )
            payload = json.loads(result.stdout)
            self.assertEqual(payload["status"], "ROTATION_RECOMMENDED")
            self.assertEqual(payload["mutations_performed"], [])
            self.assertEqual(payload["stations"][0]["system_error_events"], 0)
            self.assertEqual(before, config_path.read_bytes())

    def test_token_ledger_deduplicates_turns_and_uses_exact_window(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            turn_id = "turn-1"
            events = [
                {
                    "timestamp": "2026-07-01T00:00:00Z",
                    "type": "event_msg",
                    "payload": {"type": "task_started", "turn_id": turn_id},
                },
                {
                    "timestamp": "2026-07-01T00:00:01Z",
                    "type": "response_item",
                    "payload": {"text": f"{JOB_ID} DELTA_RUN"},
                },
                {
                    "timestamp": "2026-07-01T00:00:01.500000Z",
                    "type": "event_msg",
                    "payload": {
                        "type": "token_count",
                        "info": {
                            "last_token_usage": {
                                "input_tokens": 100,
                                "cached_input_tokens": 40,
                                "output_tokens": 10,
                                "reasoning_output_tokens": 2,
                                "total_tokens": 110,
                            }
                        },
                    },
                },
                {
                    "timestamp": "2026-07-01T00:00:02Z",
                    "type": "event_msg",
                    "payload": {
                        "type": "task_complete",
                        "turn_id": turn_id,
                        "duration_ms": 2000,
                    },
                },
            ]
            session_a = root / "a.jsonl"
            session_b = root / "b.jsonl"
            text = "\n".join(json.dumps(event) for event in events) + "\n"
            session_a.write_text(text)
            session_b.write_text(text)
            turn_map_path = root / "turn-map.json"
            run_script(
                "wcb_session_turn_map.py",
                "--job-id",
                JOB_ID,
                "--session-map",
                json.dumps({"AgentA": str(session_a), "AgentB": str(session_b)}),
                "--after",
                "2026-07-01T00:00:00Z",
                "--before",
                "2026-07-01T00:00:03Z",
                "--output",
                str(turn_map_path),
            )
            discovered = json.loads(turn_map_path.read_text(encoding="utf-8"))
            self.assertEqual(discovered["turn_id_map"]["AgentA"], [turn_id])
            self.assertEqual(discovered["turn_id_map"]["AgentB"], [])
            self.assertEqual(discovered["cost_bucket_map"][turn_id], "delta_repair")
            self.assertEqual(discovered["deduplicated_turn_ids"], [turn_id])
            summary_json = root / "summary.json"
            run_script(
                "wcb_session_token_ledger.py",
                "--job-id",
                JOB_ID,
                "--session-map",
                json.dumps({"AgentA": str(session_a), "AgentB": str(session_b)}),
                "--turn-id-map",
                json.dumps({"AgentA": [turn_id], "AgentB": [turn_id]}),
                "--cost-bucket-map",
                json.dumps({turn_id: "delta_repair"}),
                "--summary-md",
                str(root / "summary.md"),
                "--summary-json",
                str(summary_json),
                "--after",
                "2026-07-01T00:00:00Z",
                "--before",
                "2026-07-01T00:00:03Z",
                "--final-images",
                "2",
            )
            summary = json.loads(summary_json.read_text(encoding="utf-8"))
            self.assertEqual(summary["unique_turn_count"], 1)
            self.assertEqual(summary["deduplicated_turn_ids"], [turn_id])
            self.assertEqual(summary["tokens"]["input_tokens"], 100)
            self.assertEqual(summary["cost_buckets"]["delta_repair"]["turns"], 1)
            self.assertEqual(summary["station_wall_time_seconds"], 2.0)

    def test_cancelled_cleanup_accepts_exact_job_path_and_rejects_parent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            card_path = (
                root
                / "jobs/Project Manager/Report ประจำวัน"
                / JOB_ID
                / "job-card.json"
            )
            write_json(
                card_path,
                {
                    "job_id": JOB_ID,
                    "state": {
                        "status": "CANCELLED_USER_DELETE",
                        "facts": {"user_override_cancellation_cleanup": True},
                    },
                },
            )
            target = root / "jobs/Image Producer/output" / JOB_ID
            target.mkdir(parents=True)
            result = run_script(
                "wcb_safe_cleanup.py",
                "--job-id",
                JOB_ID,
                "--root",
                str(root),
                "--paths",
                str(target),
                "--cancelled-cleanup",
                "--job-card",
                str(card_path),
                "--dry-run",
            )
            self.assertEqual(json.loads(result.stdout)["results"][0]["status"], "would_delete")
            result = run_script(
                "wcb_safe_cleanup.py",
                "--job-id",
                JOB_ID,
                "--root",
                str(root),
                "--paths",
                str(root / "jobs"),
                "--cancelled-cleanup",
                "--job-card",
                str(card_path),
                "--dry-run",
                expected=2,
            )
            self.assertEqual(json.loads(result.stdout)["results"][0]["status"], "rejected")

    def test_pending_activation_blocks_new_dispatch_and_news_route_is_unchanged(self) -> None:
        config = json.loads((REPO / "config/wcb_factory.json").read_text(encoding="utf-8"))
        pending_config = copy.deepcopy(config)
        pending_config["workflow_activation"]["status"] = "PENDING_USER_STATION_ROTATION"
        pending_config["workflow_activation"]["new_job_dispatch_allowed"] = False
        with tempfile.TemporaryDirectory() as temp_dir:
            pending_config_path = Path(temp_dir) / "pending-config.json"
            write_json(pending_config_path, pending_config)
            result = run_script(
                "wcb_station_model_preflight.py",
                "--config",
                str(pending_config_path),
                "--job-type",
                "review",
                expected=1,
            )
        self.assertEqual(json.loads(result.stdout)["status"], "WORKFLOW_ACTIVATION_BLOCKED")
        self.assertEqual(
            config["routes"]["news"],
            [
                "Agent01",
                "Agent05",
                "RESIZE_SCRIPT",
                "Agent06",
                "Agent07",
                "Agent04",
                "MCP_WEBP_EXPORT",
                "PM_FINAL",
            ],
        )
        self.assertNotIn("news", config["review_efficiency"]["job_types"])
        agent05 = (REPO / ".codex/agents/05-news-cover-producer.toml").read_text(encoding="utf-8")
        self.assertNotIn("wcb_review_controller", agent05)


if __name__ == "__main__":
    unittest.main()
