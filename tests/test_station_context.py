from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/wcb_station_context.py"


class StationContextTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / "config").mkdir()
        (self.root / ".codex/agents").mkdir(parents=True)
        (self.root / ".codex/skills/example").mkdir(parents=True)
        (self.root / "jobs/Project Manager/Report ประจำวัน/job-1").mkdir(
            parents=True
        )
        (self.root / "AGENTS.md").write_text("shared rules\n", encoding="utf-8")
        (self.root / ".codex/skills/example/SKILL.md").write_text(
            "station procedure\n",
            encoding="utf-8",
        )
        (self.root / ".codex/agents/example.toml").write_text(
            "\n".join(
                [
                    'name = "Agent01"',
                    "[instructions]",
                    'policy_source = "AGENTS.md"',
                    'procedure_source = ".codex/skills/example/SKILL.md"',
                    "",
                ]
            ),
            encoding="utf-8",
        )
        self.config = {
            "workflow_version": "2026.07.29.5",
            "registered_station_tasks": {
                "Agent01": {
                    "thread_id": "thread-01",
                    "expected_model": "gpt-5.5",
                    "agent_config": ".codex/agents/example.toml",
                }
            },
            "context_policy": {
                "persistent_station_rule_cache": {
                    "schema_version": 1,
                    "receipt_root": "jobs/Project Manager/Station Rule Cache",
                }
            },
        }
        self.config_path = self.root / "config/wcb_factory.json"
        self.write_json(self.config_path, self.config)
        self.card_path = (
            self.root
            / "jobs/Project Manager/Report ประจำวัน/job-1/job-card.json"
        )
        self.card = {
            "job_id": "job-1",
            "job_type": "review",
            "workflow_version": "2026.07.29.5",
            "run_group_id": "group-1",
            "resolved_on_image_language": "Spanish",
            "state": {
                "status": "ROUTED",
                "current_station": "Agent01",
                "events": [{"large": "history must not enter compact context"}],
            },
            "large_private_section": {"must_not": "appear"},
        }
        self.write_json(self.card_path, self.card)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    @staticmethod
    def write_json(path: Path, value: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(value, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def run_script(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--workspace",
                str(self.root),
                "--config",
                str(self.config_path),
                *arguments,
            ],
            check=False,
            capture_output=True,
            text=True,
        )

    def sync(self) -> dict:
        result = self.run_script(
            "sync",
            "--station",
            "Agent01",
            "--thread-id",
            "thread-01",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_cache_hit_returns_compact_context_only(self) -> None:
        self.sync()
        result = self.run_script(
            "check",
            "--station",
            "Agent01",
            "--job-card",
            str(self.card_path),
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], "RULE_CACHE_HIT")
        self.assertEqual(payload["work_context"]["job_id"], "job-1")
        self.assertNotIn("events", payload["work_context"]["state"])
        self.assertNotIn("large_private_section", payload["work_context"])
        self.assertEqual(
            payload["model_read_policy"]["rule_sources"],
            "DO_NOT_REREAD_ON_CACHE_HIT",
        )

    def test_changed_skill_requires_only_changed_source_refresh(self) -> None:
        self.sync()
        (self.root / ".codex/skills/example/SKILL.md").write_text(
            "updated station procedure\n",
            encoding="utf-8",
        )
        result = self.run_script(
            "check",
            "--station",
            "Agent01",
            "--job-card",
            str(self.card_path),
        )

        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], "RULE_CACHE_REFRESH_REQUIRED")
        self.assertEqual(
            payload["sources_to_refresh"],
            [".codex/skills/example/SKILL.md"],
        )

    def test_workflow_version_mismatch_blocks_before_work(self) -> None:
        self.sync()
        self.card["workflow_version"] = "2026.07.29.4"
        self.write_json(self.card_path, self.card)
        result = self.run_script(
            "check",
            "--station",
            "Agent01",
            "--job-card",
            str(self.card_path),
        )

        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], "RULE_VERSION_MISMATCH")

    def test_packet_can_resolve_card_without_model_reading_it(self) -> None:
        self.sync()
        packet_path = self.root / "jobs/lane-packet.json"
        self.write_json(
            packet_path,
            {
                "job_id": "job-1",
                "workflow_version": "2026.07.29.5",
                "prompt_ids": ["Prompt1"],
            },
        )
        result = self.run_script(
            "check",
            "--station",
            "Agent01",
            "--packet",
            str(packet_path),
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], "RULE_CACHE_HIT")
        self.assertEqual(payload["work_context"]["job_id"], "job-1")
        self.assertEqual(
            payload["model_read_policy"]["job_card"],
            "PASS_TO_SCRIPTS; USE_COMPACT_WORK_CONTEXT",
        )


if __name__ == "__main__":
    unittest.main()
