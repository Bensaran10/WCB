from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image


REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"
sys.path.insert(0, str(SCRIPTS))
from wcb_news_batch_queue import SourcePackage, initialize_job, validate_compatible

JOB_ID = "test_review_job"
WORKFLOW = "2026.test.1"
FIDELITY_INSTRUCTION = (
    "Use every attached source image exactly as provided and preserve it 100% "
    "identical to the original. Do not redraw, recreate, regenerate, stylize, "
    "retouch, reinterpret, replace, or modify any logo, text, number, color, "
    "proportion, UI element, or layout inside the attached image. Only scale "
    "and place the original attached image within the final composition."
)
LOGO_SAFE_ZONE_INSTRUCTION = (
    "Keep the entire website-logo Safe Zone visually indistinguishable from "
    "the surrounding background. Do not draw any dashed, dotted, or solid "
    "outline; corner marks; box; frame; panel; badge; mask; glow; shadow; "
    "highlight; placeholder; guide; label; or other visible boundary in or "
    "around the Safe Zone."
)
SAFE_ZONE_FORBIDDEN_ARTIFACTS = [
    "dashed_outline",
    "dotted_outline",
    "solid_outline",
    "corner_marks",
    "box",
    "frame",
    "panel",
    "badge",
    "mask",
    "glow",
    "shadow",
    "highlight",
    "placeholder",
    "guide",
    "label",
    "other_visible_boundary",
]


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
        self.reference_asset = (
            root
            / "Theme & Reference/รูปภาพรีวิว_จัดหมวดหมู่/ภาพประกอบ 1 รูป/1evidence.png"
        )
        self.brief = self.agent01_dir / "brief.md"
        self.style = self.agent01_dir / "batch-style-guide.md"
        self.logo_asset.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (50, 20), (20, 39, 31, 255)).save(self.logo_asset)
        self.reference_asset.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (1024, 576), (70, 80, 90)).save(self.reference_asset)
        self.brief.parent.mkdir(parents=True, exist_ok=True)
        brief_lines = [
            "Target Language: English | Target Country: America",
            "",
        ]
        for number in range(1, prompts + 1):
            brief_lines.extend([
                f"### Image {number}",
                "",
                f"Content: test image {number}",
                "",
                f"Cover_ALT: Test image {number} with supplied evidence.",
                f"Cover_Caption: Test image {number} with supplied evidence.",
                "",
            ])
        self.brief.write_text("\n".join(brief_lines).rstrip() + "\n", encoding="utf-8")
        self.style.write_text("style", encoding="utf-8")

        self.config = {
            "workflow_version": WORKFLOW,
            "review_efficiency": {
                "contract_schema_version": 1,
                "contract_path": "jobs/Prompt checker/output/{job_id}/review-generation-contract.json",
                "registered_lanes": ["Agent02A", "Agent02B", "Agent02C"],
                "owner_assignment": "stable_contiguous_balanced",
            },
            "review_reference_policy": {
                "enabled": True,
                "library_root": "Theme & Reference/รูปภาพรีวิว_จัดหมวดหมู่",
                "capacity_folder_patterns": {
                    "ภาพประกอบ 1 รูป": 1,
                    "ภาพประกอบ 2 รูป": 2,
                    "ภาพประกอบ 3 รูป": 3,
                },
                "reference_role": "style_layout_composition_quality_only",
                "quality_target": (
                    "generated image must match or exceed reference quality"
                ),
            },
            "asset_fidelity_policy": {
                "imagegen_exact_source_instruction": FIDELITY_INSTRUCTION,
            },
            "logo_safe_zone_policy": {
                "exact_generation_instruction": LOGO_SAFE_ZONE_INSTRUCTION,
                "required_visual_status": (
                    "PASS_NO_VISIBLE_SAFE_ZONE_PLACEHOLDER"
                ),
                "forbidden_visible_artifacts": SAFE_ZONE_FORBIDDEN_ARTIFACTS,
            },
            "pii_policy": {
                "block_only_secret_types": [
                    "password",
                    "api_key",
                    "private_key",
                    "authentication_secret",
                ],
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
                "run_group_id": "test_run_group",
                "target_country": "America",
                "resolved_on_image_language": "English",
                "required_set": self.required,
            },
        )

        maps = {
            "prompt_paths_by_prompt": {},
            "notes_paths_by_prompt": {},
            "asset_paths_by_prompt": {},
            "reference_paths_by_prompt": {},
            "reference_capacity_by_prompt": {},
            "reference_role_by_prompt": {},
            "reference_quality_target_by_prompt": {},
            "reference_status_by_prompt": {},
            "visible_text_by_prompt": {},
            "on_image_language_by_prompt": {},
            "cover_alt_by_prompt": {},
            "cover_caption_by_prompt": {},
            "pii_by_prompt": {},
            "logo_safe_zone_by_prompt": {},
            "locked_filenames": {},
            "final_webp_filenames": {},
            "family_by_prompt": {},
        }
        for prompt in self.required:
            source_dir = root / "source" / prompt
            source_dir.mkdir(parents=True, exist_ok=True)
            prompt_file = source_dir / "prompt.md"
            notes_file = source_dir / "notes.md"
            asset_file = source_dir / "asset.png"
            prompt_file.write_text(
                (
                    f"prompt {prompt}\n\n{FIDELITY_INSTRUCTION}\n\n"
                    f"{LOGO_SAFE_ZONE_INSTRUCTION}\n"
                ),
                encoding="utf-8",
            )
            notes_file.write_text(f"notes {prompt}", encoding="utf-8")
            Image.new("RGB", (20, 20), (200, int(prompt[6:]), 20)).save(asset_file)
            maps["prompt_paths_by_prompt"][prompt] = str(prompt_file.relative_to(root))
            maps["notes_paths_by_prompt"][prompt] = str(notes_file.relative_to(root))
            maps["asset_paths_by_prompt"][prompt] = [str(asset_file.relative_to(root))]
            maps["reference_paths_by_prompt"][prompt] = [
                str(self.reference_asset.relative_to(root))
            ]
            maps["reference_capacity_by_prompt"][prompt] = 1
            maps["reference_role_by_prompt"][prompt] = (
                "style_layout_composition_quality_only"
            )
            maps["reference_quality_target_by_prompt"][prompt] = (
                "generated image must match or exceed reference quality"
            )
            maps["reference_status_by_prompt"][prompt] = "SELECTED"
            maps["visible_text_by_prompt"][prompt] = [f"TEXT {prompt}"]
            maps["on_image_language_by_prompt"][prompt] = "English"
            maps["cover_alt_by_prompt"][prompt] = (
                f"Test image {prompt[6:]} with supplied evidence."
            )
            maps["cover_caption_by_prompt"][prompt] = (
                f"Test image {prompt[6:]} with supplied evidence."
            )
            maps["pii_by_prompt"][prompt] = {
                "requires_redaction": False,
                "redaction_verified": False,
            }
            maps["logo_safe_zone_by_prompt"][prompt] = {
                "text_bbox": [0, 0, 700, 200],
                "instruction": LOGO_SAFE_ZONE_INSTRUCTION,
            }
            maps["locked_filenames"][prompt] = f"{prompt}.png"
            maps["final_webp_filenames"][prompt] = f"{JOB_ID}_{prompt.lower()}_brief.webp"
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
                "generation_tool": "imagegen",
                "other_composition_tools_used": False,
                "attached_asset_sha256s": [
                    asset["sha256"] for asset in contract["items"][prompt]["assets"]
                ],
                "attached_reference_sha256s": [
                    reference["sha256"]
                    for reference in contract["items"][prompt]["references"]
                ],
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
            expected_final = contract["items"][prompt]["final_webp_filename"]
            if packet["items"][prompt]["final_webp_filename"] != expected_final:
                raise AssertionError("final WebP filename missing from QC packet")
            if not packet["items"][prompt]["source_references"]:
                raise AssertionError("reference metadata missing from QC packet")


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

    def test_unverified_pii_is_watch_only_not_contract_blocker(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=1)
            fixture.manifest["pii_by_prompt"]["Prompt1"] = {
                "requires_redaction": True,
                "redaction_verified": False,
            }
            write_json(fixture.manifest_path, fixture.manifest)
            result = fixture.build_contract()
            self.assertEqual(json.loads(result.stdout)["status"], "PASS")
            contract = json.loads(fixture.contract_path.read_text(encoding="utf-8"))
            pii = contract["items"]["Prompt1"]["pii"]
            self.assertEqual(pii["watch_status"], "WATCH_ONLY")
            self.assertEqual(pii["source_asset_action"], "USE_AS_SUPPLIED")

    def test_pii_blocks_only_real_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=1)
            fixture.manifest["pii_by_prompt"]["Prompt1"] = {
                "contains_sensitive_identifiers": True,
                "detected_secret_types": ["api_key"],
                "source_asset_action": "USE_AS_SUPPLIED",
            }
            write_json(fixture.manifest_path, fixture.manifest)
            result = fixture.build_contract(expected=1)
            self.assertIn("PII_PREFLIGHT_BLOCKED", result.stderr)
            self.assertIn("api_key", result.stderr)

    def test_final_webp_filename_is_required_and_not_prompt_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=1)
            del fixture.manifest["final_webp_filenames"]
            write_json(fixture.manifest_path, fixture.manifest)
            result = fixture.build_contract(expected=1)
            self.assertIn("final WebP filename is missing", result.stderr)

        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=1)
            fixture.manifest["final_webp_filenames"]["Prompt1"] = "Prompt1.webp"
            write_json(fixture.manifest_path, fixture.manifest)
            result = fixture.build_contract(expected=1)
            self.assertIn("not Prompt-number fallback", result.stderr)

    def test_asset_prompt_requires_exact_imagegen_fidelity_instruction(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=1)
            prompt_path = fixture.root / fixture.manifest["prompt_paths_by_prompt"]["Prompt1"]
            prompt_path.write_text(
                (
                    "prompt without source fidelity rule\n\n"
                    f"{LOGO_SAFE_ZONE_INSTRUCTION}\n"
                ),
                encoding="utf-8",
            )
            result = fixture.build_contract(expected=1)
            self.assertIn("missing exact imagegen source-fidelity instruction", result.stderr)

    def test_prompt_and_manifest_require_exact_logo_safe_zone_instruction(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=1)
            prompt_path = (
                fixture.root
                / fixture.manifest["prompt_paths_by_prompt"]["Prompt1"]
            )
            prompt_path.write_text(
                f"prompt\n\n{FIDELITY_INSTRUCTION}\n",
                encoding="utf-8",
            )
            result = fixture.build_contract(expected=1)
            self.assertIn(
                "prompt missing exact logo Safe Zone instruction",
                result.stderr,
            )

        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=1)
            fixture.manifest["logo_safe_zone_by_prompt"]["Prompt1"][
                "instruction"
            ] = "Leave the corner empty."
            write_json(fixture.manifest_path, fixture.manifest)
            result = fixture.build_contract(expected=1)
            self.assertIn(
                "manifest must carry the exact configured instruction",
                result.stderr,
            )

    def test_webp_export_requires_checksum_bound_agent04_safe_zone_pass(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = root / "config.json"
            job_card = (
                root
                / "jobs/Project Manager/Report ประจำวัน"
                / JOB_ID
                / "job-card.json"
            )
            qc_report = root / "jobs/QC/Report" / JOB_ID
            qc_output = root / "jobs/QC/output" / JOB_ID
            qc_output.mkdir(parents=True)
            source = qc_output / "Prompt1.png"
            Image.new("RGB", (1024, 576), (20, 39, 31)).save(source)
            digest = sha256(source)
            final_name = "approved-final.webp"
            required_safe_status = "PASS_NO_VISIBLE_SAFE_ZONE_PLACEHOLDER"
            config = {
                "workflow_version": WORKFLOW,
                "station_result_paths": {
                    "Agent04": "jobs/QC/Report/{job_id}/station-result.json",
                },
                "logo_safe_zone_policy": {
                    "required_visual_status": required_safe_status,
                    "forbidden_visible_artifacts": (
                        SAFE_ZONE_FORBIDDEN_ARTIFACTS
                    ),
                },
                "final_output": {
                    "pre_export_guard_path": (
                        "jobs/Project Manager/Report ประจำวัน/{job_id}/"
                        "webp-export-guard.json"
                    ),
                    "agent04_export_gate": {
                        "allowed_result_statuses": [
                            "QC_PASS_READY_FOR_WEBP_EXPORT",
                            "PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT",
                        ],
                        "required_next_station": "MCP_WEBP_EXPORT",
                        "approved_png_dir": "jobs/QC/output/{job_id}",
                        "required_safe_zone_visual_status": (
                            required_safe_status
                        ),
                    },
                },
                "partial_stop_delivery": {"enabled": True},
            }
            write_json(config_path, config)
            write_json(
                job_card,
                {
                    "job_id": JOB_ID,
                    "job_type": "review",
                    "workflow_version": WORKFLOW,
                    "required_set": ["Prompt1"],
                    "state": {"status": "WAITING_MCP_WEBP_EXPORT"},
                },
            )

            missing_result = run_script(
                "wcb_webp_export_guard.py",
                "--job-card",
                str(job_card),
                "--input-dir",
                str(qc_output),
                "--workspace",
                str(root),
                "--config",
                str(config_path),
                expected=1,
            )
            self.assertIn(
                "canonical Agent04 station result is missing",
                missing_result.stderr,
            )

            facts_path = qc_report / "visual-qc-fact-sheet.json"
            manifest_path = qc_report / "qc-pass-manifest.json"
            result_path = qc_report / "station-result.json"
            safe_check = {
                "status": required_safe_status,
                "image_sha256": digest,
                "inspected_full_frame": True,
                "forbidden_artifacts_absent": (
                    SAFE_ZONE_FORBIDDEN_ARTIFACTS
                ),
            }
            write_json(
                facts_path,
                {
                    "workflow_version": WORKFLOW,
                    "job_id": JOB_ID,
                    "station": "Agent04",
                    "status": "QC_PASS_READY_FOR_WEBP_EXPORT",
                    "images": [{
                        "prompt": "Prompt1",
                        "image_sha256": digest,
                        "decision": "PASS",
                        "critical_defects": [],
                        "logo_safe_zone_visual_check": safe_check,
                    }],
                },
            )
            write_json(
                manifest_path,
                {
                    "workflow_version": WORKFLOW,
                    "job_id": JOB_ID,
                    "station": "Agent04",
                    "status": "QC_PASS_READY_FOR_WEBP_EXPORT",
                    "done": ["Prompt1"],
                    "approved_png_output_dir": str(
                        qc_output.relative_to(root)
                    ),
                    "facts_path": str(facts_path.relative_to(root)),
                    "approved_pngs": [{
                        "prompt": "Prompt1",
                        "path": str(source.relative_to(root)),
                        "sha256": digest,
                        "final_webp_filename": final_name,
                        "logo_safe_zone_visual_status": (
                            required_safe_status
                        ),
                    }],
                },
            )
            write_json(
                result_path,
                {
                    "workflow_version": WORKFLOW,
                    "job_id": JOB_ID,
                    "station": "Agent04",
                    "status": "QC_PASS_READY_FOR_WEBP_EXPORT",
                    "required_set": ["Prompt1"],
                    "done": ["Prompt1"],
                    "missing": [],
                    "blocked": [],
                    "manifest_path": str(manifest_path.relative_to(root)),
                    "facts_path": str(facts_path.relative_to(root)),
                    "next_station": "MCP_WEBP_EXPORT",
                },
            )
            guarded = run_script(
                "wcb_webp_export_guard.py",
                "--job-card",
                str(job_card),
                "--input-dir",
                str(qc_output),
                "--workspace",
                str(root),
                "--config",
                str(config_path),
            )
            guard_path = root / json.loads(guarded.stdout)["guard"]
            guard = json.loads(guard_path.read_text(encoding="utf-8"))
            self.assertEqual(guard["status"], "WEBP_EXPORT_GUARD_PASS")
            self.assertEqual(
                guard["approved_items"][0][
                    "logo_safe_zone_visual_status"
                ],
                required_safe_status,
            )

            final_dir = root / "output"
            export_manifest = root / "export-manifest.json"
            exported = run_script(
                "wcb_export_webp.py",
                "--job-id",
                JOB_ID,
                "--job-card",
                str(job_card),
                "--guard",
                str(guard_path),
                "--input-dir",
                str(qc_output),
                "--output-dir",
                str(final_dir),
                "--workspace",
                str(root),
                "--manifest",
                str(export_manifest),
            )
            self.assertEqual(json.loads(exported.stdout)["status"], "PASS")
            self.assertTrue((final_dir / final_name).is_file())

            Image.new("RGB", (1024, 576), (255, 0, 0)).save(source)
            changed = run_script(
                "wcb_export_webp.py",
                "--job-id",
                JOB_ID,
                "--job-card",
                str(job_card),
                "--guard",
                str(guard_path),
                "--input-dir",
                str(qc_output),
                "--output-dir",
                str(final_dir),
                "--workspace",
                str(root),
                "--manifest",
                str(export_manifest),
                expected=1,
            )
            self.assertIn("guarded source checksum changed", changed.stderr)

            Image.new("RGB", (1024, 576), (20, 39, 31)).save(source)
            facts = json.loads(facts_path.read_text(encoding="utf-8"))
            del facts["images"][0]["logo_safe_zone_visual_check"]
            write_json(facts_path, facts)
            missing_visual_pass = run_script(
                "wcb_webp_export_guard.py",
                "--job-card",
                str(job_card),
                "--input-dir",
                str(qc_output),
                "--workspace",
                str(root),
                "--config",
                str(config_path),
                expected=1,
            )
            self.assertIn(
                "checksum-bound Safe Zone visual check is missing",
                missing_visual_pass.stderr,
            )

            write_json(
                job_card,
                {
                    "job_id": JOB_ID,
                    "job_type": "review",
                    "workflow_version": WORKFLOW,
                    "required_set": ["Prompt1", "Prompt2"],
                    "state": {"status": "STOP"},
                },
            )
            facts["status"] = "PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT"
            facts["images"][0]["logo_safe_zone_visual_check"] = safe_check
            write_json(facts_path, facts)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["status"] = "PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT"
            write_json(manifest_path, manifest)
            result = json.loads(result_path.read_text(encoding="utf-8"))
            result.update({
                "status": "PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT",
                "required_set": ["Prompt1", "Prompt2"],
                "done": ["Prompt1"],
                "missing": ["Prompt2"],
                "blocked": [],
            })
            write_json(result_path, result)
            partial_guard_path = guard_path
            partial = run_script(
                "wcb_webp_export_guard.py",
                "--job-card",
                str(job_card),
                "--input-dir",
                str(qc_output),
                "--workspace",
                str(root),
                "--config",
                str(config_path),
            )
            self.assertEqual(
                json.loads(partial.stdout)["status"],
                "WEBP_EXPORT_GUARD_PASS",
            )
            self.assertEqual(
                json.loads(partial_guard_path.read_text(encoding="utf-8"))[
                    "agent04_result_status"
                ],
                "PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT",
            )

            result["status"] = "LANGUAGE_PASS"
            write_json(result_path, result)
            language_only = run_script(
                "wcb_webp_export_guard.py",
                "--job-card",
                str(job_card),
                "--input-dir",
                str(qc_output),
                "--workspace",
                str(root),
                "--config",
                str(config_path),
                expected=1,
            )
            self.assertIn(
                "Agent04 result status is not allowed by export gate",
                language_only.stderr,
            )

    def test_brief_lint_requires_clean_language_and_cover_pair_per_image(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=2)
            result = run_script(
                "wcb_brief_lint.py",
                "--brief",
                str(fixture.brief),
                "--job-card",
                str(fixture.card_path),
            )
            self.assertEqual(json.loads(result.stdout)["status"], "PASS")

            broken = fixture.brief.read_text(encoding="utf-8")
            broken = broken.replace("Target Language: English", "Target Language: Chinese")
            broken = broken.replace(
                "Cover_Caption: Test image 2 with supplied evidence.",
                "โ”",
            )
            fixture.brief.write_text(broken, encoding="utf-8")
            result = run_script(
                "wcb_brief_lint.py",
                "--brief",
                str(fixture.brief),
                "--job-card",
                str(fixture.card_path),
                expected=2,
            )
            codes = {issue["code"] for issue in json.loads(result.stdout)["issues"]}
            self.assertIn("BRIEF_MOJIBAKE", codes)
            self.assertIn("TARGET_LANGUAGE_CONFLICT", codes)
            self.assertIn("COVER_CAPTION_INVALID", codes)

    def test_repair_quota_uses_two_repairs_independent_of_token_cost(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            card_path = root / "job-card.json"
            config_path = root / "config.json"
            write_json(config_path, {"quality": {"max_regenerate_rounds": 2}})
            write_json(
                card_path,
                {
                    "job_id": JOB_ID,
                    "required_set": ["Prompt1"],
                    "state": {
                        "facts": {
                            "token_model_calls": 9999,
                            "token_cost_thb": 9999,
                        }
                    },
                },
            )
            decisions = []
            for generation_round, character in ((0, "a"), (1, "b"), (2, "c")):
                result = run_script(
                    "wcb_repair_quota.py",
                    "fail",
                    "--job-card",
                    str(card_path),
                    "--prompt",
                    "Prompt1",
                    "--generation-round",
                    str(generation_round),
                    "--image-sha256",
                    character * 64,
                    "--config",
                    str(config_path),
                )
                decisions.append(json.loads(result.stdout))
            self.assertEqual(
                [row["status"] for row in decisions],
                ["DELTA_RUN_ALLOWED", "DELTA_RUN_ALLOWED", "STOP_BRIEF_REQUIRED"],
            )
            self.assertEqual(decisions[0]["next_repair_round"], 1)
            self.assertEqual(decisions[1]["next_repair_round"], 2)
            self.assertFalse(decisions[1]["token_or_call_budget_considered"])
            duplicate = run_script(
                "wcb_repair_quota.py",
                "fail",
                "--job-card",
                str(card_path),
                "--prompt",
                "Prompt1",
                "--generation-round",
                "1",
                "--image-sha256",
                "b" * 64,
                "--config",
                str(config_path),
            )
            self.assertEqual(json.loads(duplicate.stdout)["idempotency"], "ALREADY_RECORDED")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            card_path = root / "job-card.json"
            config_path = root / "config.json"
            write_json(config_path, {"quality": {"max_regenerate_rounds": 2}})
            write_json(
                card_path,
                {
                    "job_id": JOB_ID,
                    "required_set": ["Prompt1"],
                    "state": {"facts": {}},
                },
            )
            skipped = run_script(
                "wcb_repair_quota.py",
                "fail",
                "--job-card",
                str(card_path),
                "--prompt",
                "Prompt1",
                "--generation-round",
                "2",
                "--image-sha256",
                "d" * 64,
                "--config",
                str(config_path),
                expected=1,
            )
            self.assertIn("was not authorized", skipped.stderr)

    def test_delta_packager_requires_recorded_authorized_round(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=1)
            fixture.config["station_input_roots"] = {
                "Agent02": "jobs/Image Producer/input"
            }
            fixture.config["quality"] = {"max_regenerate_rounds": 2}
            write_json(fixture.config_path, fixture.config)
            source_result = fixture.root / "latest-result.json"
            write_json(source_result, {"status": "FIX_TEXT"})
            blocked = run_script(
                "wcb_delta_run_packager.py",
                "--job-card",
                str(fixture.card_path),
                "--affected",
                "Prompt1",
                "--target-station",
                "Agent02",
                "--source-result",
                str(source_result),
                "--workspace",
                str(fixture.root),
                "--config",
                str(fixture.config_path),
                expected=1,
            )
            self.assertIn(
                "repair quota entry is missing",
                blocked.stderr,
            )
            run_script(
                "wcb_repair_quota.py",
                "fail",
                "--job-card",
                str(fixture.card_path),
                "--prompt",
                "Prompt1",
                "--generation-round",
                "0",
                "--image-sha256",
                "a" * 64,
                "--config",
                str(fixture.config_path),
            )
            packaged = run_script(
                "wcb_delta_run_packager.py",
                "--job-card",
                str(fixture.card_path),
                "--affected",
                "Prompt1",
                "--target-station",
                "Agent02",
                "--source-result",
                str(source_result),
                "--workspace",
                str(fixture.root),
                "--config",
                str(fixture.config_path),
            )
            manifest = json.loads(
                Path(json.loads(packaged.stdout)["manifest"]).read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(
                manifest["authorized_repair_round_by_prompt"],
                {"Prompt1": 1},
            )

    def test_qc_packet_and_delta_dependency_modes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory))
            packet_path = fixture.build_qc_packet()
            previous = json.loads(packet_path.read_text(encoding="utf-8"))
            for prompt in fixture.required:
                item = previous["items"][prompt]
                crop = fixture.root / item["safe_zone_crop"]
                self.assertTrue(crop.is_file())
                self.assertEqual(item["safe_zone_crop_sha256"], sha256(crop))
                self.assertEqual(item["generation_round"], 0)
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

    def test_safe_zone_warning_requires_agent04_clearance_without_auto_fail(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=2)
            packet_path = fixture.build_qc_packet()
            packet = json.loads(packet_path.read_text(encoding="utf-8"))
            crop_path = (
                fixture.root
                / "jobs/Image Producer/Report"
                / JOB_ID
                / "review-safe-zone-crops"
                / "Prompt1-safe-zone.png"
            )
            crop_path.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (240, 90), (20, 60, 40)).save(crop_path)
            packet["items"]["Prompt1"]["safe_zone"]["warnings"] = [
                "SAFE_ZONE_HIGH_VISUAL_VARIANCE"
            ]
            packet["items"]["Prompt1"]["safe_zone_crop"] = str(
                crop_path.relative_to(fixture.root)
            )
            packet["items"]["Prompt1"]["safe_zone_crop_sha256"] = sha256(crop_path)
            packet["warnings"] = ["Prompt1:SAFE_ZONE_HIGH_VISUAL_VARIANCE"]
            write_json(packet_path, packet)

            status = run_script(
                "wcb_safe_zone_triage.py",
                "status",
                "--job-card",
                str(fixture.card_path),
                "--packet",
                str(packet_path),
                "--workspace",
                str(fixture.root),
                "--config",
                str(fixture.config_path),
            )
            self.assertEqual(json.loads(status.stdout)["status"], "REVIEW_REQUIRED")

            request = run_script(
                "wcb_safe_zone_triage.py",
                "request",
                "--job-card",
                str(fixture.card_path),
                "--packet",
                str(packet_path),
                "--workspace",
                str(fixture.root),
                "--config",
                str(fixture.config_path),
            )
            request_payload = json.loads(request.stdout)
            self.assertEqual(request_payload["status"], "SAFE_ZONE_REVIEW_REQUIRED")
            self.assertEqual(request_payload["suspect_prompts"], ["Prompt1"])

            decision = {
                "Prompt1": {
                    "decision": "CLEAR",
                    "note": "Warning is background texture; logo does not overlap content.",
                    "inspected_full_frame": True,
                    "inspected_safe_zone_crop": True,
                }
            }
            resolved = run_script(
                "wcb_safe_zone_triage.py",
                "resolve",
                "--job-card",
                str(fixture.card_path),
                "--packet",
                str(packet_path),
                "--decisions-json",
                json.dumps(decision),
                "--workspace",
                str(fixture.root),
                "--config",
                str(fixture.config_path),
            )
            self.assertEqual(json.loads(resolved.stdout)["status"], "SAFE_ZONE_CLEAR")

            cleared = run_script(
                "wcb_safe_zone_triage.py",
                "status",
                "--job-card",
                str(fixture.card_path),
                "--packet",
                str(packet_path),
                "--workspace",
                str(fixture.root),
                "--config",
                str(fixture.config_path),
            )
            self.assertEqual(json.loads(cleared.stdout)["status"], "CLEARED")

    def test_safe_zone_conditional_reroute_keeps_configured_route(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = root / "config.json"
            card_path = root / "job-card.json"
            config = {
                "workflow_version": WORKFLOW,
                "station_result_paths": {
                    "Agent06": (
                        "jobs/Language QC/Report/{job_id}/station-result.json"
                    ),
                    "Agent04": "jobs/QC/Report/{job_id}/station-result.json",
                },
                "station_input_roots": {
                    "Agent04": "jobs/QC/input",
                    "Agent06": "jobs/Language QC/input",
                },
                "png_input_stations": ["Agent04", "Agent06"],
            }
            write_json(config_path, config)
            route = [
                "Agent01",
                "Agent02",
                "RESIZE_SCRIPT",
                "LOGO_SCRIPT",
                "Agent06",
                "Agent04",
                "MCP_WEBP_EXPORT",
                "PM_FINAL",
            ]
            write_json(
                card_path,
                {
                    "job_id": JOB_ID,
                    "workflow_version": WORKFLOW,
                    "required_set": ["Prompt1"],
                    "route_plan": route,
                    "state": {
                        "status": "WAITING_AGENT_06_OUTPUT",
                        "current_station": "Agent06",
                        "done": [],
                        "missing": [],
                        "blocked": [],
                        "latest_result": None,
                        "next_action": "Agent06",
                        "facts": {},
                    },
                },
            )
            qc_input = root / "jobs/QC/input" / JOB_ID
            language_input = root / "jobs/Language QC/input" / JOB_ID
            qc_input.mkdir(parents=True)
            language_input.mkdir(parents=True)
            Image.new("RGB", (1024, 576)).save(qc_input / "Prompt1.png")
            Image.new("RGB", (1024, 576)).save(
                language_input / "Prompt1.png"
            )
            agent06_result = (
                root
                / "jobs/Language QC/Report"
                / JOB_ID
                / "station-result.json"
            )
            write_json(
                agent06_result,
                {
                    "schema_version": 1,
                    "workflow_version": WORKFLOW,
                    "status": "SAFE_ZONE_REVIEW_REQUIRED",
                    "job_id": JOB_ID,
                    "station": "Agent06",
                    "required_set": ["Prompt1"],
                    "done": [],
                    "missing": [],
                    "blocked": [],
                    "manifest_path": "safe-zone-request.json",
                    "next_station": "Agent04",
                    "next_action": "safe-zone mini-check",
                    "created_at": "2026-07-01T00:00:00Z",
                },
            )
            first = run_script(
                "wcb_job_state.py",
                "advance",
                "--job-card",
                str(card_path),
                "--result",
                str(agent06_result),
                "--workspace",
                str(root),
                "--config",
                str(config_path),
            )
            self.assertEqual(
                json.loads(first.stdout)["current_station"],
                "Agent04",
            )
            agent04_result = (
                root / "jobs/QC/Report" / JOB_ID / "station-result.json"
            )
            write_json(
                agent04_result,
                {
                    "schema_version": 1,
                    "workflow_version": WORKFLOW,
                    "status": "SAFE_ZONE_CLEAR",
                    "job_id": JOB_ID,
                    "station": "Agent04",
                    "required_set": ["Prompt1"],
                    "done": [],
                    "missing": [],
                    "blocked": [],
                    "manifest_path": "safe-zone-result.json",
                    "next_station": "Agent06",
                    "next_action": "continue language QC",
                    "created_at": "2026-07-01T00:01:00Z",
                },
            )
            second = run_script(
                "wcb_job_state.py",
                "advance",
                "--job-card",
                str(card_path),
                "--result",
                str(agent04_result),
                "--workspace",
                str(root),
                "--config",
                str(config_path),
            )
            self.assertEqual(
                json.loads(second.stdout)["current_station"],
                "Agent06",
            )
            card = json.loads(card_path.read_text(encoding="utf-8"))
            self.assertEqual(card["route_plan"], route)

    def test_language_checkpoint_resumes_only_matching_pass_facts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=2)
            packet_path = fixture.build_qc_packet()
            packet = json.loads(packet_path.read_text(encoding="utf-8"))

            def fact(prompt: str) -> dict:
                item = packet["items"][prompt]
                return {
                    "prompt": prompt,
                    "status": "LANGUAGE_PASS",
                    "image_sha256": item["image_sha256"],
                    "dimensions": item["dimensions"],
                    "visible_text_found": item["approved_visible_text"],
                    "on_image_language": item["on_image_language"],
                    "issues": [],
                }

            run_script(
                "wcb_language_qc_checkpoint.py",
                "record",
                "--job-card",
                str(fixture.card_path),
                "--packet",
                str(packet_path),
                "--prompt",
                "Prompt1",
                "--fact-json",
                json.dumps(fact("Prompt1")),
                "--workspace",
                str(fixture.root),
                "--config",
                str(fixture.config_path),
            )
            partial = run_script(
                "wcb_language_qc_checkpoint.py",
                "status",
                "--job-card",
                str(fixture.card_path),
                "--packet",
                str(packet_path),
                "--expected",
                "Prompt1,Prompt2",
                "--workspace",
                str(fixture.root),
                "--config",
                str(fixture.config_path),
            )
            partial_payload = json.loads(partial.stdout)
            self.assertEqual(partial_payload["completed_prompts"], ["Prompt1"])
            self.assertEqual(partial_payload["pending_prompts"], ["Prompt2"])

            run_script(
                "wcb_language_qc_checkpoint.py",
                "record",
                "--job-card",
                str(fixture.card_path),
                "--packet",
                str(packet_path),
                "--prompt",
                "Prompt2",
                "--fact-json",
                json.dumps(fact("Prompt2")),
                "--workspace",
                str(fixture.root),
                "--config",
                str(fixture.config_path),
            )
            output = (
                fixture.root
                / "jobs/Language QC/Report"
                / JOB_ID
                / "qc-fact-sheet.json"
            )
            run_script(
                "wcb_language_qc_checkpoint.py",
                "finalize",
                "--job-card",
                str(fixture.card_path),
                "--packet",
                str(packet_path),
                "--expected",
                "Prompt1,Prompt2",
                "--output",
                str(output),
                "--workspace",
                str(fixture.root),
                "--config",
                str(fixture.config_path),
            )
            finalized = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(finalized["checkpoint_recovery_mode"], "CHECKSUM_DEPENDENCY_GATED")
            self.assertEqual(
                [row["prompt"] for row in finalized["images"]],
                ["Prompt1", "Prompt2"],
            )

            packet["items"]["Prompt1"]["dependencies"]["prompt_sha256"] = "changed"
            write_json(packet_path, packet)
            invalidated = run_script(
                "wcb_language_qc_checkpoint.py",
                "status",
                "--job-card",
                str(fixture.card_path),
                "--packet",
                str(packet_path),
                "--expected",
                "Prompt1,Prompt2",
                "--workspace",
                str(fixture.root),
                "--config",
                str(fixture.config_path),
            )
            invalidated_payload = json.loads(invalidated.stdout)
            self.assertEqual(invalidated_payload["pending_prompts"], ["Prompt1"])
            self.assertEqual(
                invalidated_payload["invalidated_prompts"]["Prompt1"],
                "dependency_or_image_changed",
            )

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

    def test_rule_update_prefers_sync_and_keeps_thread_hygiene(self) -> None:
        config = json.loads((REPO / "config/wcb_factory.json").read_text(encoding="utf-8"))
        policy = config["context_policy"]
        hygiene = policy["thread_hygiene"]
        self.assertTrue(policy["rule_sync_preferred_when_safe"])
        self.assertEqual(
            policy["thread_rotation"],
            "conditional_on_health_major_change_or_user_command",
        )
        self.assertIn("context_over_threshold", policy["thread_rotation_required_change_classes"])
        self.assertIn("role_ownership_change", policy["thread_rotation_required_change_classes"])
        self.assertTrue(hygiene["archive_replaced_thread_after_new_standby"])
        self.assertTrue(hygiene["archive_mistaken_new_thread_immediately"])
        self.assertTrue(hygiene["rotate_only_affected_stations"])
        self.assertEqual(hygiene["active_thread_authority"], "config/wcb_factory.json")

    def test_ai_slop_policy_covers_middle_dot_and_dash_variants(self) -> None:
        config = json.loads((REPO / "config/wcb_factory.json").read_text(encoding="utf-8"))
        separators = set(
            config["ai_slop_policy"]["forbidden_visible_separators_unless_source_required"]
        )
        self.assertTrue({"+", ";", ":", "·", "-", "–", "—"}.issubset(separators))
        self.assertIn("names/codes", config["ai_slop_policy"]["separator_scope"])

    def test_timing_records_repair_system_error_and_critical_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report_dir = (
                root
                / "jobs/Project Manager/Report ประจำวัน"
                / JOB_ID
            )
            card_path = report_dir / "job-card.json"
            audit_path = report_dir / "audit-events.ndjson"
            config_path = root / "config.json"
            write_json(
                card_path,
                {
                    "job_id": JOB_ID,
                    "job_type": "review",
                    "workflow_version": WORKFLOW,
                    "required_set": ["Prompt1"],
                    "state": {"facts": {}},
                },
            )
            write_json(
                config_path,
                {
                    "latency_diagnostics": {
                        "job_elapsed_warning_minutes": {"review": 10},
                        "repair_cycle_warning_minutes": 4,
                        "system_error_recovery_warning_minutes": 1,
                    }
                },
            )
            run_script(
                "wcb_system_error_event.py",
                "start",
                "--job-card",
                str(card_path),
                "--event-id",
                "agent06-turn-1",
                "--station",
                "Agent06",
                "--at",
                "2026-07-01T00:01:00Z",
            )
            run_script(
                "wcb_system_error_event.py",
                "recover",
                "--job-card",
                str(card_path),
                "--event-id",
                "agent06-turn-1",
                "--at",
                "2026-07-01T00:03:00Z",
            )
            events = [
                {
                    "at": "2026-07-01T00:00:00Z",
                    "event": "JOB_INITIALIZED",
                },
                {
                    "at": "2026-07-01T00:05:00Z",
                    "event": "STATION_RESULT",
                    "station": "Agent06",
                    "status": "FIX_TEXT",
                },
                {
                    "at": "2026-07-01T00:08:00Z",
                    "event": "STATION_RESULT",
                    "station": "Agent02",
                    "status": "PASS_READY",
                },
                {
                    "at": "2026-07-01T00:08:10Z",
                    "event": "STATION_RESULT",
                    "station": "RESIZE_SCRIPT",
                    "status": "PASS_READY",
                },
                {
                    "at": "2026-07-01T00:08:20Z",
                    "event": "STATION_RESULT",
                    "station": "LOGO_SCRIPT",
                    "status": "PASS_READY",
                },
                {
                    "at": "2026-07-01T00:10:00Z",
                    "event": "STATION_RESULT",
                    "station": "Agent06",
                    "status": "LANGUAGE_PASS",
                },
                {
                    "at": "2026-07-01T00:15:00Z",
                    "event": "STATION_RESULT",
                    "station": "Agent04",
                    "status": "QC_PASS_READY_FOR_WEBP_EXPORT",
                },
            ]
            with audit_path.open("a", encoding="utf-8") as handle:
                for event in events:
                    handle.write(json.dumps(event) + "\n")
            output = report_dir / "timing-summary.json"
            run_script(
                "wcb_job_timing.py",
                "--job-card",
                str(card_path),
                "--audit-events",
                str(audit_path),
                "--after",
                "2026-07-01T00:00:00Z",
                "--before",
                "2026-07-01T00:15:00Z",
                "--config",
                str(config_path),
                "--output",
                str(output),
                "--record-job-facts",
            )
            timing = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(timing["elapsed_seconds"], 900)
            self.assertEqual(len(timing["repair_cycles"]), 1)
            self.assertEqual(
                timing["repair_cycles"][0]["trigger_station"],
                "Agent06",
            )
            self.assertEqual(timing["repair_elapsed_seconds"], 300)
            self.assertEqual(
                timing["system_error_elapsed_seconds_known"],
                120,
            )
            self.assertEqual(timing["bottleneck"]["station"], "Agent06")
            recorded_card = json.loads(
                card_path.read_text(encoding="utf-8")
            )
            self.assertEqual(
                recorded_card["state"]["facts"]["repair_cycle_count"],
                1,
            )
            self.assertEqual(
                recorded_card["state"]["facts"][
                    "system_error_event_count"
                ],
                1,
            )
            warning_codes = {
                row["code"]
                for row in timing["soft_budget"]["violations"]
            }
            self.assertEqual(
                warning_codes,
                {
                    "JOB_ELAPSED_SOFT_BUDGET_EXCEEDED",
                    "REPAIR_CYCLE_SOFT_BUDGET_EXCEEDED",
                    "SYSTEM_ERROR_RECOVERY_SOFT_BUDGET_EXCEEDED",
                },
            )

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
            self.assertEqual(discovered["cost_bucket_map"][turn_id], "normal_work")
            self.assertEqual(discovered["deduplicated_turn_ids"], [turn_id])
            explicit_turn_map_path = root / "explicit-turn-map.json"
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
                "--cost-bucket-map",
                json.dumps({turn_id: "delta_repair"}),
                "--output",
                str(explicit_turn_map_path),
            )
            explicit_map = json.loads(explicit_turn_map_path.read_text(encoding="utf-8"))
            self.assertEqual(explicit_map["cost_bucket_map"][turn_id], "delta_repair")
            summary_json = root / "summary.json"
            timing_json = root / "timing.json"
            ledger_config = root / "ledger-config.json"
            write_json(
                ledger_config,
                {
                    "registered_station_tasks": {
                        "AgentA": {"expected_model": "gpt-5.5"}
                    }
                },
            )
            write_json(
                timing_json,
                {
                    "status": "RECORDED",
                    "job_id": JOB_ID,
                    "execution_window": {
                        "after": "2026-07-01T00:00:00Z",
                        "before": "2026-07-01T00:00:03Z",
                    },
                    "elapsed_seconds": 3,
                    "station_elapsed_seconds": {"AgentA": 3},
                    "repair_cycles": [{
                        "cycle": 1,
                        "trigger_station": "Agent06",
                        "elapsed_seconds": 2,
                    }],
                    "repair_elapsed_seconds": 2,
                    "system_error_events": [],
                    "system_error_elapsed_seconds_known": 0,
                    "bottleneck": {
                        "station": "AgentA",
                        "elapsed_seconds": 3,
                    },
                    "soft_budget": {"violations": []},
                },
            )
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
                "--timing-json",
                str(timing_json),
                "--after",
                "2026-07-01T00:00:00Z",
                "--before",
                "2026-07-01T00:00:03Z",
                "--final-images",
                "2",
                "--config",
                str(ledger_config),
            )
            summary = json.loads(summary_json.read_text(encoding="utf-8"))
            self.assertEqual(summary["run_group_id"], JOB_ID)
            self.assertEqual(summary["unique_turn_count"], 1)
            self.assertEqual(summary["deduplicated_turn_ids"], [turn_id])
            self.assertEqual(summary["tokens"]["input_tokens"], 100)
            self.assertEqual(summary["cost_buckets"]["delta_repair"]["turns"], 1)
            self.assertEqual(summary["stations"][0]["model"], "gpt-5.5")
            self.assertEqual(summary["station_wall_time_seconds"], 2.0)
            self.assertEqual(summary["timing_status"], "RECORDED")
            self.assertEqual(summary["timing"]["elapsed_seconds"], 3)
            markdown = (root / "summary.md").read_text(encoding="utf-8")
            self.assertIn("User elapsed time: 0.1 min", markdown)
            self.assertIn("may overlap", markdown)

    def test_job_state_records_every_compatible_batch_source_folder(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = root / "config.json"
            card_path = root / "job-card.json"
            write_json(
                config_path,
                {
                    "workflow_version": WORKFLOW,
                    "workflow_activation": {
                        "status": "ACTIVE",
                        "new_job_dispatch_allowed": True,
                    },
                    "routes": {"news": ["Agent01", "Agent05", "PM_FINAL"]},
                    "token_ledger": {},
                    "context_qc_policy": {},
                },
            )
            run_script(
                "wcb_job_state.py",
                "init",
                "--job-id",
                "compatible-news-batch",
                "--job-type",
                "news",
                "--required-set",
                "Prompt1,Prompt2",
                "--target-country",
                "Japan",
                "--resolved-on-image-language",
                "Japanese (Kanji)",
                "--source-folder",
                "input/article-1",
                "--source-folder",
                "input/article-2",
                "--source-prompt",
                "input/article-1/prompt.md",
                "--source-prompt",
                "input/article-2/prompt.md",
                "--config",
                str(config_path),
                "--output",
                str(card_path),
            )
            card = json.loads(card_path.read_text(encoding="utf-8"))
            self.assertEqual(card["source_folder"], "input/article-1")
            self.assertEqual(
                card["source_folders"],
                ["input/article-1", "input/article-2"],
            )

    def test_news_batch_rejects_mixed_target_language(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = SourcePackage(
                folder=root / "article-1",
                job_id="article-1",
                brief=root / "article-1" / "brief.md",
                prompt=root / "article-1" / "prompt.md",
                notes=None,
                final_webp_filename="article-1.webp",
                target_country="Japan",
                on_image_language="Japanese (Kanji)",
            )
            second = SourcePackage(
                folder=root / "article-2",
                job_id="article-2",
                brief=root / "article-2" / "brief.md",
                prompt=root / "article-2" / "prompt.md",
                notes=None,
                final_webp_filename="article-2.webp",
                target_country="America",
                on_image_language="English",
            )
            with self.assertRaisesRegex(ValueError, "NEWS_BATCH_INCOMPATIBLE"):
                validate_compatible([first, second], "news-batch")

    def test_news_batch_initialize_marks_test_run(self) -> None:
        package = SourcePackage(
            folder=REPO / "input" / "article-1",
            job_id="article-1",
            brief=REPO / "input" / "article-1" / "brief.md",
            prompt=REPO / "input" / "article-1" / "prompt.md",
            notes=None,
            final_webp_filename="article-1.webp",
            target_country="Japan",
            on_image_language="Japanese (Kanji)",
        )
        with patch("wcb_news_batch_queue.subprocess.run") as run:
            initialize_job(
                "news-batch-test",
                "news-batch-test",
                "news",
                [package],
                dry_run=False,
                test_run=True,
            )
        command = run.call_args.args[0]
        self.assertIn("--test-run", command)

    def test_run_group_rollup_includes_blocked_and_successful_jobs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            group = "request-cxm-test"
            paths = []
            for index, values in enumerate(((23, 4_148_205, 132.79, 0), (409, 54_391_226, 1554.86, 8)), 1):
                calls, total_tokens, cost, images = values
                path = root / f"summary-{index}.json"
                write_json(
                    path,
                    {
                        "job_id": f"job-{index}",
                        "run_group_id": group,
                        "status": "BLOCKED" if index == 1 else "FINAL_DONE",
                        "model_calls": calls,
                        "token_cost_thb": cost,
                        "known_total_cost_thb": cost,
                        "final_images": images,
                        "tokens": {
                            "input_tokens": total_tokens,
                            "cached_input_tokens": 0,
                            "uncached_input_tokens": total_tokens,
                            "output_tokens": 0,
                            "reasoning_output_tokens": 0,
                            "total_tokens": total_tokens,
                        },
                        "image_generation": {"calls": images, "cost_thb": None},
                        "timing": {
                            "elapsed_seconds": index * 60,
                            "repair_cycles": (
                                []
                                if index == 1
                                else [{"cycle": 1}, {"cycle": 2}]
                            ),
                            "repair_elapsed_seconds": (
                                0 if index == 1 else 45
                            ),
                            "system_error_events": (
                                [{"event_id": "error-1"}]
                                if index == 1
                                else []
                            ),
                            "system_error_elapsed_seconds_known": (
                                30 if index == 1 else 0
                            ),
                        },
                    },
                )
                paths.append(path)
            output_json = root / "group.json"
            arguments = [
                "--run-group-id",
                group,
                "--output-md",
                str(root / "group.md"),
                "--output-json",
                str(output_json),
            ]
            for path in paths:
                arguments.extend(["--summary-json", str(path)])
            run_script("wcb_run_group_token_rollup.py", *arguments)
            rollup = json.loads(output_json.read_text(encoding="utf-8"))
            self.assertEqual(rollup["job_count"], 2)
            self.assertEqual(rollup["totals"]["model_calls"], 432)
            self.assertEqual(rollup["totals"]["total_tokens"], 58_539_431)
            self.assertEqual(rollup["totals"]["known_total_cost_thb"], 1687.65)
            self.assertEqual(rollup["delivered_images"], 8)
            self.assertEqual(
                rollup["totals"]["job_elapsed_seconds"],
                180,
            )
            self.assertEqual(rollup["totals"]["repair_cycles"], 2)
            self.assertEqual(
                rollup["totals"]["system_error_events"],
                1,
            )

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

    def test_test_run_cleanup_waits_for_user_acceptance(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            card_path = (
                root
                / "jobs/Project Manager/Report ประจำวัน"
                / JOB_ID
                / "job-card.json"
            )
            card = {
                "job_id": JOB_ID,
                "test_run": True,
                "state": {"status": "TEST_DELIVERED_PENDING_USER_REVIEW", "facts": {}},
            }
            write_json(card_path, card)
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
                "--job-card",
                str(card_path),
                expected=2,
            )
            self.assertEqual(json.loads(result.stdout)["status"], "TEST_CLEANUP_BLOCKED")
            self.assertTrue(target.exists())
            final_dir = root / "output" / "20260727" / "test" / JOB_ID
            final_dir.mkdir(parents=True)
            final_webp = final_dir / "final.webp"
            final_brief = final_dir / "brief.md"
            token_archive = root / "โทเคนรายงาน" / JOB_ID / f"{JOB_ID}.md"
            final_webp.write_bytes(b"webp")
            final_brief.write_text("brief", encoding="utf-8")
            token_archive.parent.mkdir(parents=True)
            token_archive.write_text("token", encoding="utf-8")
            card["state"]["status"] = "FINALIZING"
            card["state"]["facts"]["user_test_acceptance"] = True
            card["state"]["facts"].update({
                "final_webp": str(final_webp),
                "final_brief": str(final_brief),
                "token_report_archive_path": str(token_archive),
            })
            write_json(card_path, card)
            run_script(
                "wcb_safe_cleanup.py",
                "--job-id",
                JOB_ID,
                "--root",
                str(root),
                "--paths",
                str(target),
                "--job-card",
                str(card_path),
            )
            self.assertFalse(target.exists())

    def test_pending_config_blocks_and_keeps_routes_unchanged(self) -> None:
        config = json.loads((REPO / "config/wcb_factory.json").read_text(encoding="utf-8"))
        pending_config = copy.deepcopy(config)
        pending_config["workflow_activation"]["status"] = "PENDING_RULE_SYNC"
        pending_config["workflow_activation"]["new_job_dispatch_allowed"] = False
        pending_config["workflow_activation"]["pending_action"] = "USER_RULE_SYNC_REQUIRED"
        pending_config["workflow_activation"]["rule_sync_progress"]["status"] = "PENDING_USER_RULE_SYNC"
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
        blocked_payload = json.loads(result.stdout)
        self.assertEqual(
            blocked_payload["status"],
            "WORKFLOW_ACTIVATION_BLOCKED",
        )
        self.assertEqual(
            blocked_payload["next_action"],
            pending_config["workflow_activation"]["pending_action"],
        )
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
        self.assertEqual(
            config["routes"]["review"],
            [
                "Agent01",
                "Agent02",
                "RESIZE_SCRIPT",
                "LOGO_SCRIPT",
                "Agent06",
                "Agent04",
                "MCP_WEBP_EXPORT",
                "PM_FINAL",
            ],
        )
        self.assertEqual(
            pending_config["workflow_activation"]["status"],
            "PENDING_RULE_SYNC",
        )
        self.assertFalse(pending_config["workflow_activation"]["new_job_dispatch_allowed"])
        self.assertEqual(
            pending_config["workflow_activation"]["pending_action"],
            "USER_RULE_SYNC_REQUIRED",
        )
        self.assertEqual(
            pending_config["workflow_activation"]["rule_sync_progress"]["status"],
            "PENDING_USER_RULE_SYNC",
        )
        agent05 = (REPO / ".codex/agents/05-news-cover-producer.toml").read_text(encoding="utf-8")
        self.assertNotIn("wcb_review_controller", agent05)


if __name__ == "__main__":
    unittest.main()
