from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.test_review_efficiency import JOB_ID, ReviewFixture, run_script, write_json


def json_sha256(value: dict) -> str:
    import hashlib

    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def configure_pools(fixture: ReviewFixture) -> None:
    fixture.config["review_efficiency"]["max_prompts_per_job"] = 8
    fixture.config["review_pre_qc"].update({
        "per_prompt_packet_path": (
            "jobs/Image Producer/Report/{job_id}/"
            "review-qc-packets/{prompt}.json"
        ),
    })
    fixture.config["language_qc_pool"] = {
        "enabled": True,
        "logical_station": "Agent06",
        "workers": ["Agent06A", "Agent06B", "Agent06C"],
        "maximum_prompts": 8,
        "assignment_policy": "stable_round_robin_balanced",
        "repair_owner_policy": "same_worker_by_prompt_for_job",
        "manifest_path": (
            "jobs/Language QC/Report/{job_id}/"
            "language-qc-pool-{purpose}.json"
        ),
        "assignment_path": (
            "jobs/Language QC/input/{job_id}/workers/{worker}/"
            "{prompt}/{purpose}/worker-assignment.json"
        ),
        "worker_result_path": (
            "jobs/Language QC/Report/{job_id}/workers/{worker}/"
            "{prompt}/{purpose}/worker-result.json"
        ),
        "collector_result_path": (
            "jobs/Language QC/Report/{job_id}/"
            "language-qc-pool-{purpose}-result.json"
        ),
    }
    fixture.config["visual_qc_pool"] = {
        "enabled": True,
        "logical_station": "Agent04",
        "workers": ["Agent04A", "Agent04B"],
        "maximum_prompts": 8,
        "assignment_policy": "stable_round_robin_balanced",
        "repair_owner_policy": "same_worker_by_prompt_for_job",
        "manifest_path": (
            "jobs/QC/Report/{job_id}/visual-qc-pool-{purpose}.json"
        ),
        "assignment_path": (
            "jobs/QC/input/{job_id}/workers/{worker}/"
            "{prompt}/{purpose}/worker-assignment.json"
        ),
        "worker_result_path": (
            "jobs/QC/Report/{job_id}/workers/{worker}/"
            "{prompt}/{purpose}/worker-result.json"
        ),
        "collector_result_path": (
            "jobs/QC/Report/{job_id}/"
            "visual-qc-pool-{purpose}-result.json"
        ),
    }
    for worker in (
        "Agent06A",
        "Agent06B",
        "Agent06C",
        "Agent04A",
        "Agent04B",
    ):
        fixture.config["registered_station_tasks"][worker] = {
            "thread_id": f"thread-{worker}",
        }
    fixture.config["review_qc_rubric"] = {
        "total_max": 10,
        "pass_score": 8.5,
        "required_fact_fields": [
            "score",
            "score_breakdown",
            "score_notes",
            "reference_comparison",
            "broker_identity_check",
        ],
        "dimensions": {
            "reference_fidelity": {"max": 3, "minimum": 2.4},
            "asset_evidence_fidelity": {"max": 2, "minimum": 1.5},
            "text_readability": {"max": 1.5, "minimum": 1},
            "broker_prominence": {"max": 1, "minimum": 0.8},
            "visual_craft": {"max": 1.5, "minimum": 1},
            "safe_zone_technical": {"max": 1, "minimum": 1},
        },
        "reference_comparison_fields": [
            "reference_sha256s",
            "reference_contract_sha256",
            "matched",
            "deviations",
        ],
    }
    fixture.config["logo_safe_zone_policy"][
        "required_visual_status"
    ] = "PASS_NO_VISIBLE_SAFE_ZONE_PLACEHOLDER"
    write_json(fixture.config_path, fixture.config)


def pool_command(
    fixture: ReviewFixture,
    command: str,
    *arguments: str,
    expected: int = 0,
):
    return run_script(
        "wcb_semantic_qc_pool.py",
        command,
        "--job-card",
        str(fixture.card_path),
        "--workspace",
        str(fixture.root),
        "--config",
        str(fixture.config_path),
        *arguments,
        expected=expected,
    )


def visual_pass_fact() -> dict:
    breakdown = {
        "reference_fidelity": 3,
        "asset_evidence_fidelity": 2,
        "text_readability": 1.5,
        "broker_prominence": 1,
        "visual_craft": 1.5,
        "safe_zone_technical": 1,
    }
    return {
        "score": 10,
        "score_breakdown": breakdown,
        "score_notes": {"summary": "publishable"},
        "reference_comparison": {
            "matched": True,
            "reference_sha256s": ["reference"],
            "reference_contract_sha256": "contract",
            "deviations": [],
        },
        "broker_identity_check": {
            "status": "PASS_PROMINENT_AND_ACCURATE",
        },
        "critical_defects": [],
        "safe_zone_visual_status": (
            "PASS_NO_VISIBLE_SAFE_ZONE_PLACEHOLDER"
        ),
    }


class SemanticQcPoolTests(unittest.TestCase):
    def test_language_pass_can_stream_one_prompt_to_visual_qc(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=2)
            configure_pools(fixture)
            fixture.build_qc_packet()
            pool_command(fixture, "prepare", "--stage", "language")
            pool_command(
                fixture,
                "start",
                "--stage",
                "language",
                "--worker",
                "Agent06A",
                "--prompt",
                "Prompt1",
            )
            recorded = pool_command(
                fixture,
                "record",
                "--stage",
                "language",
                "--worker",
                "Agent06A",
                "--prompt",
                "Prompt1",
                "--status",
                "LANGUAGE_PASS",
                "--fact-json",
                "{}",
                "--stream-next",
            )
            dispatches = json.loads(recorded.stdout)["downstream_dispatches"]
            self.assertEqual(len(dispatches), 1)
            self.assertEqual(dispatches[0]["worker"], "Agent04A")
            self.assertEqual(dispatches[0]["prompts"], ["Prompt1"])

    def test_worker_lease_blocks_second_prompt_until_result(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=4)
            configure_pools(fixture)
            fixture.build_qc_packet()
            pool_command(fixture, "prepare", "--stage", "language")

            pool_command(
                fixture,
                "start",
                "--stage",
                "language",
                "--worker",
                "Agent06A",
                "--prompt",
                "Prompt1",
            )
            blocked = pool_command(
                fixture,
                "start",
                "--stage",
                "language",
                "--worker",
                "Agent06A",
                "--prompt",
                "Prompt4",
                expected=1,
            )
            self.assertIn("WORKER_ACTIVE_ASSIGNMENT_BLOCKED", blocked.stderr)
            pool_command(
                fixture,
                "record",
                "--stage",
                "language",
                "--worker",
                "Agent06A",
                "--prompt",
                "Prompt1",
                "--status",
                "LANGUAGE_PASS",
                "--fact-json",
                "{}",
            )
            started = pool_command(
                fixture,
                "start",
                "--stage",
                "language",
                "--worker",
                "Agent06A",
                "--prompt",
                "Prompt4",
            )
            self.assertEqual(json.loads(started.stdout)["status"], "STARTED")

    def test_repair_result_requires_specific_brief_and_collector_keeps_it(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=1)
            configure_pools(fixture)
            fixture.build_qc_packet()
            pool_command(fixture, "prepare", "--stage", "language")
            pool_command(
                fixture,
                "start",
                "--stage",
                "language",
                "--worker",
                "Agent06A",
                "--prompt",
                "Prompt1",
            )
            assignment_path = (
                fixture.root
                / "jobs/Language QC/input"
                / JOB_ID
                / "workers/Agent06A/Prompt1/final/"
                / "worker-assignment.json"
            )
            assignment = json.loads(
                assignment_path.read_text(encoding="utf-8")
            )
            repair_row = {
                "prompt": "Prompt1",
                "delta_brief": "fix it",
                "defects": [{
                    "code": "VISIBLE_TEXT_MISMATCH",
                    "actual": "The image says Old",
                    "expected": "Replace only Old with New",
                    "bbox": [100, 120, 240, 80],
                }],
                "rejected_image_path": assignment["image_path"],
                "rejected_image_sha256": assignment["image_sha256"],
                "preserve_passed_elements": [
                    "logo",
                    "evidence",
                    "background",
                ],
                "repair_scope": "Visible headline text only",
            }
            generic = pool_command(
                fixture,
                "record",
                "--stage",
                "language",
                "--worker",
                "Agent06A",
                "--prompt",
                "Prompt1",
                "--status",
                "FIX_TEXT",
                "--fact-json",
                json.dumps({"repair_row": repair_row}),
                expected=1,
            )
            self.assertIn(
                "DEFECT_SPECIFIC_REPAIR_BRIEF_REQUIRED",
                generic.stderr,
            )

            repair_row["delta_brief"] = (
                "Replace the headline word Old with New inside the marked "
                "headline box only; preserve all other pixels."
            )
            pool_command(
                fixture,
                "record",
                "--stage",
                "language",
                "--worker",
                "Agent06A",
                "--prompt",
                "Prompt1",
                "--status",
                "FIX_TEXT",
                "--fact-json",
                json.dumps({"repair_row": repair_row}),
            )
            collected = pool_command(
                fixture,
                "collect",
                "--stage",
                "language",
                "--prompts",
                "Prompt1",
            )
            payload = json.loads(collected.stdout)
            self.assertEqual(payload["repair_prompts"], ["Prompt1"])
            result_path = fixture.root / payload["result"]
            result = json.loads(result_path.read_text(encoding="utf-8"))
            self.assertEqual(result["repair_rows"], [repair_row])

    def test_eight_prompts_balance_language_three_three_two(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=8)
            configure_pools(fixture)
            fixture.build_qc_packet()

            result = pool_command(
                fixture,
                "prepare",
                "--stage",
                "language",
            )
            payload = json.loads(result.stdout)
            assignments = {
                row["worker"]: row["prompts"]
                for row in payload["dispatches"]
            }
            self.assertEqual(
                assignments,
                {
                    "Agent06A": ["Prompt1", "Prompt4", "Prompt7"],
                    "Agent06B": ["Prompt2", "Prompt5", "Prompt8"],
                    "Agent06C": ["Prompt3", "Prompt6"],
                },
            )
            manifest = json.loads(
                (
                    fixture.root
                    / "jobs/Language QC/Report"
                    / JOB_ID
                    / "language-qc-pool-final.json"
                ).read_text(encoding="utf-8")
            )
            self.assertEqual(
                manifest["owner_by_prompt"],
                {
                    "Prompt1": "Agent06A",
                    "Prompt2": "Agent06B",
                    "Prompt3": "Agent06C",
                    "Prompt4": "Agent06A",
                    "Prompt5": "Agent06B",
                    "Prompt6": "Agent06C",
                    "Prompt7": "Agent06A",
                    "Prompt8": "Agent06B",
                },
            )

    def test_language_pass_streams_to_visual_and_visual_pass_exports(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=8)
            configure_pools(fixture)
            fixture.build_qc_packet()
            pool_command(fixture, "prepare", "--stage", "language")

            pool_command(
                fixture,
                "start",
                "--stage",
                "language",
                "--worker",
                "Agent06A",
                "--prompt",
                "Prompt1",
            )
            pool_command(
                fixture,
                "record",
                "--stage",
                "language",
                "--worker",
                "Agent06A",
                "--prompt",
                "Prompt1",
                "--status",
                "LANGUAGE_PASS",
                "--fact-json",
                "{}",
            )
            language = pool_command(
                fixture,
                "collect",
                "--stage",
                "language",
                "--prompts",
                "Prompt1",
            )
            language_payload = json.loads(language.stdout)
            self.assertEqual(
                language_payload["downstream_dispatches"][0]["worker"],
                "Agent04A",
            )

            pool_command(
                fixture,
                "start",
                "--stage",
                "visual",
                "--worker",
                "Agent04A",
                "--prompt",
                "Prompt1",
            )
            pool_command(
                fixture,
                "record",
                "--stage",
                "visual",
                "--worker",
                "Agent04A",
                "--prompt",
                "Prompt1",
                "--status",
                "QC_PASS_READY_FOR_WEBP_EXPORT",
                "--fact-json",
                json.dumps(visual_pass_fact()),
            )
            visual = pool_command(
                fixture,
                "collect",
                "--stage",
                "visual",
                "--prompts",
                "Prompt1",
            )
            self.assertEqual(
                json.loads(visual.stdout)["ready_for_export"],
                ["Prompt1"],
            )
            audit_path = fixture.card_path.with_name("audit-events.ndjson")
            timing = run_script(
                "wcb_job_timing.py",
                "--job-card",
                str(fixture.card_path),
                "--audit-events",
                str(audit_path),
                "--after",
                "2020-01-01T00:00:00Z",
                "--before",
                "2030-01-01T00:00:00Z",
                "--config",
                str(fixture.config_path),
            )
            worker_timing = json.loads(timing.stdout)["worker_lifecycle"]
            self.assertEqual(worker_timing["assignment_count"], 9)
            self.assertIn(
                "Agent06A",
                worker_timing["execution_seconds_by_worker"],
            )
            self.assertIn(
                "Agent04A",
                worker_timing["execution_seconds_by_worker"],
            )

    def test_eight_language_passes_balance_visual_four_four(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=8)
            configure_pools(fixture)
            fixture.build_qc_packet()
            pool_command(fixture, "prepare", "--stage", "language")
            language_owners = {
                "Prompt1": "Agent06A",
                "Prompt2": "Agent06B",
                "Prompt3": "Agent06C",
                "Prompt4": "Agent06A",
                "Prompt5": "Agent06B",
                "Prompt6": "Agent06C",
                "Prompt7": "Agent06A",
                "Prompt8": "Agent06B",
            }
            for prompt, worker in language_owners.items():
                pool_command(
                    fixture,
                    "start",
                    "--stage",
                    "language",
                    "--worker",
                    worker,
                    "--prompt",
                    prompt,
                )
                pool_command(
                    fixture,
                    "record",
                    "--stage",
                    "language",
                    "--worker",
                    worker,
                    "--prompt",
                    prompt,
                    "--status",
                    "LANGUAGE_PASS",
                    "--fact-json",
                    "{}",
                )
            collected = pool_command(
                fixture,
                "collect",
                "--stage",
                "language",
            )
            visual_assignments = {
                row["worker"]: row["prompts"]
                for row in json.loads(collected.stdout)[
                    "downstream_dispatches"
                ]
            }
            self.assertEqual(
                visual_assignments,
                {
                    "Agent04A": [
                        "Prompt1",
                        "Prompt3",
                        "Prompt5",
                        "Prompt7",
                    ],
                    "Agent04B": [
                        "Prompt2",
                        "Prompt4",
                        "Prompt6",
                        "Prompt8",
                    ],
                },
            )

    def test_safe_zone_warning_routes_visual_owner_before_language(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=8)
            configure_pools(fixture)
            fixture.build_qc_packet()
            packet_path = (
                fixture.root
                / "jobs/Image Producer/Report"
                / JOB_ID
                / "review-qc-packets"
                / "Prompt2.json"
            )
            packet = json.loads(packet_path.read_text(encoding="utf-8"))
            packet["safe_zone_triage"] = {
                "status": "REVIEW_REQUIRED",
                "automatic_fail": False,
                "authority": "Agent04",
                "suspect_prompts": ["Prompt2"],
            }
            packet["packet_sha256"] = json_sha256({
                key: value
                for key, value in packet.items()
                if key != "packet_sha256"
            })
            write_json(packet_path, packet)

            result = pool_command(
                fixture,
                "prepare",
                "--stage",
                "language",
                "--prompts",
                "Prompt2",
            )
            dispatch = json.loads(result.stdout)["dispatches"][0]
            self.assertEqual(dispatch["worker"], "Agent04B")
            self.assertEqual(dispatch["purpose"], "safe_zone")
            self.assertFalse(
                (
                    fixture.root
                    / "jobs/Language QC/input"
                    / JOB_ID
                    / "workers/Agent06B/Prompt2/final/worker-assignment.json"
                ).exists()
            )

            pool_command(
                fixture,
                "start",
                "--stage",
                "visual",
                "--purpose",
                "safe_zone",
                "--worker",
                "Agent04B",
                "--prompt",
                "Prompt2",
            )
            pool_command(
                fixture,
                "record",
                "--stage",
                "visual",
                "--purpose",
                "safe_zone",
                "--worker",
                "Agent04B",
                "--prompt",
                "Prompt2",
                "--status",
                "SAFE_ZONE_CLEAR",
                "--fact-json",
                json.dumps({
                    "inspected_full_frame": True,
                    "inspected_safe_zone_crop": True,
                    "safe_zone_visual_status": (
                        "PASS_NO_VISIBLE_SAFE_ZONE_PLACEHOLDER"
                    ),
                }),
            )
            collected = pool_command(
                fixture,
                "collect",
                "--stage",
                "visual",
                "--purpose",
                "safe_zone",
                "--prompts",
                "Prompt2",
            )
            next_dispatch = json.loads(
                collected.stdout
            )["downstream_dispatches"][0]
            self.assertEqual(next_dispatch["worker"], "Agent06B")

    def test_tampered_image_blocks_worker_start(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=1)
            configure_pools(fixture)
            fixture.build_qc_packet()
            pool_command(fixture, "prepare", "--stage", "language")
            packet = json.loads(
                (
                    fixture.root
                    / "jobs/Image Producer/Report"
                    / JOB_ID
                    / "review-qc-packets/Prompt1.json"
                ).read_text(encoding="utf-8")
            )
            image_path = fixture.root / packet["item"]["image_path"]
            image_path.write_bytes(b"tampered")
            blocked = pool_command(
                fixture,
                "start",
                "--stage",
                "language",
                "--worker",
                "Agent06A",
                "--prompt",
                "Prompt1",
                expected=1,
            )
            self.assertIn("QC image checksum mismatch", blocked.stderr)

    def test_review_more_than_eight_prompts_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=9)
            fixture.config["review_efficiency"]["max_prompts_per_job"] = 8
            write_json(fixture.config_path, fixture.config)
            blocked = fixture.build_contract(expected=1)
            self.assertIn("REVIEW_PROMPT_LIMIT_BLOCKED", blocked.stderr)

    def test_review_model_preflight_includes_all_qc_workers(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stations = {
                "Agent00": ".codex/agents/00-project-manager.toml",
                "Agent04": ".codex/agents/04-image-qc.toml",
                "Agent04A": ".codex/agents/04a-image-qc.toml",
                "Agent04B": ".codex/agents/04b-image-qc.toml",
                "Agent06": ".codex/agents/06-language-qc.toml",
                "Agent06A": ".codex/agents/06a-language-qc.toml",
                "Agent06B": ".codex/agents/06b-language-qc.toml",
                "Agent06C": ".codex/agents/06c-language-qc.toml",
            }
            registry = {}
            sessions_root = root / "sessions"
            sessions_root.mkdir()
            for station, agent_config in stations.items():
                thread_id = f"thread-{station}"
                registry[station] = {
                    "thread_id": thread_id,
                    "agent_config": agent_config,
                    "expected_model": "gpt-5.5",
                }
                (
                    sessions_root / f"rollout-{thread_id}.jsonl"
                ).write_text(
                    json.dumps({
                        "type": "turn_context",
                        "payload": {"model": "gpt-5.5"},
                    })
                    + "\n",
                    encoding="utf-8",
                )
            config_path = root / "preflight-config.json"
            write_json(config_path, {
                "workflow_version": "test",
                "workflow_activation": {
                    "status": "ACTIVE",
                    "new_job_dispatch_allowed": True,
                    "rule_sync_progress": {"status": "CONFIRMED"},
                },
                "routes": {
                    "review": ["Agent06", "Agent04"],
                },
                "review_efficiency": {
                    "job_types": ["review"],
                    "registered_lanes": [],
                },
                "language_qc_pool": {
                    "workers": ["Agent06A", "Agent06B", "Agent06C"],
                },
                "visual_qc_pool": {
                    "workers": ["Agent04A", "Agent04B"],
                },
                "registered_station_tasks": registry,
            })
            result = run_script(
                "wcb_station_model_preflight.py",
                "--job-type",
                "review",
                "--sessions-root",
                str(sessions_root),
                "--config",
                str(config_path),
                "--json",
            )
            payload = json.loads(result.stdout)
            self.assertEqual(payload["status"], "PASS")
            self.assertEqual(payload["checked"], 8)
            self.assertEqual(
                {row["station"] for row in payload["stations"]},
                set(stations),
            )


if __name__ == "__main__":
    unittest.main()
