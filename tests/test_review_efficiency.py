from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from PIL import Image


REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"
sys.path.insert(0, str(SCRIPTS))
from wcb_news_batch_queue import SourcePackage, initialize_job, validate_compatible
from wcb_repair_subset import build_active_subset, remove_stale_prompt_pngs
from wcb_session_token_ledger import unit_costs as ledger_unit_costs
from wcb_build_review_contract import validated_reference_contract
from wcb_station_queue import recover_timeout, reserve_next, wake_timeout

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
REFERENCE_INSTRUCTION = (
    "Use every attached review Reference as the strict visual composition target. "
    "Preserve its image count, layout proportions, spatial hierarchy, information "
    "density, background treatment, and overall polish unless the Reference "
    "Contract explicitly allows a change. Adapt only the current Brief facts, "
    "approved text, supplied evidence, broker identity, and Safe Zone. Do not "
    "replace the Reference structure with a generic WCB layout."
)
BROKER_INSTRUCTION = (
    "Use the attached broker logo exactly as supplied and make the broker identity "
    "clearly recognizable at normal full-frame viewing size. Preserve the logo "
    "shape, text, colors, and proportions. Do not redraw, stylize, substitute, or "
    "invent it. Keep it outside the website-logo Safe Zone and do not let the WCB "
    "website logo overpower it."
)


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
                "reference_role": "style_count_quality_only",
                "quality_target": (
                    "generated image must match or exceed reference quality"
                ),
                "imagegen_reference_instruction": REFERENCE_INSTRUCTION,
                "reference_contract_fields": [
                    "image_count",
                    "visual_hierarchy",
                    "palette",
                    "background",
                    "spacing_density",
                    "text_zones",
                    "broker_identity_region",
                    "safe_zone_adaptation",
                    "must_match",
                    "allowed_adaptations",
                ],
                "layout_regions_required": False,
            },
            "asset_fidelity_policy": {
                "imagegen_exact_source_instruction": FIDELITY_INSTRUCTION,
            },
            "broker_identity_policy": {
                "imagegen_instruction": BROKER_INSTRUCTION,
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
            "station_input_roots": {
                "Agent02": "jobs/Image Producer/input",
            },
            "repair_delta_brief_policy": {
                "defect_specific_required_for_agent02_delta": True,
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
                    "reference_set_sha256",
                    "reference_contract_sha256",
                    "broker_asset_sha256",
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
            "reference_safe_zone_compatibility_by_prompt": {},
            "reference_composition_adjustment_by_prompt": {},
            "reference_contract_by_prompt": {},
            "broker_identity_by_prompt": {},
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
                    f"{LOGO_SAFE_ZONE_INSTRUCTION}\n\n"
                    f"{REFERENCE_INSTRUCTION}\n\n"
                    f"{BROKER_INSTRUCTION}\n"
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
            maps["reference_role_by_prompt"][prompt] = "style_count_quality_only"
            maps["reference_quality_target_by_prompt"][prompt] = (
                "generated image must match or exceed reference quality"
            )
            maps["reference_status_by_prompt"][prompt] = "SELECTED"
            maps["reference_safe_zone_compatibility_by_prompt"][
                prompt
            ] = "COMPATIBLE"
            maps["reference_composition_adjustment_by_prompt"][
                prompt
            ] = ""
            maps["reference_contract_by_prompt"][prompt] = {
                "image_count": 1,
                "layout_regions": [{
                    "role": "evidence",
                    "x": 0.08,
                    "y": 0.2,
                    "width": 0.5,
                    "height": 0.65,
                }],
                "visual_hierarchy": [
                    "broker identity",
                    "headline",
                    "evidence",
                ],
                "palette": "match scoped Reference",
                "background": "match scoped Reference",
                "spacing_density": "match scoped Reference",
                "text_zones": "headline above evidence",
                "broker_identity_region": "prominent upper-left region",
                "safe_zone_adaptation": "keep top-right exclusion clear",
                "must_match": ["layout", "hierarchy", "image count"],
                "allowed_adaptations": ["current Brief facts"],
            }
            maps["broker_identity_by_prompt"][prompt] = {
                "broker_name": "Test Broker",
                "asset_path": str(asset_file.relative_to(root)),
                "placement": "prominent upper-left region",
                "minimum_prominence": "clearly recognizable at full-frame size",
            }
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
                "attached_broker_logo_sha256": (
                    contract["items"][prompt]["broker_identity"][
                        "asset_sha256"
                    ]
                ),
                "reference_contract_sha256": (
                    contract["items"][prompt]["reference_contract_sha256"]
                ),
                "attached_rejected_image_sha256": None,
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
            if not packet["items"][prompt]["reference_contract_sha256"]:
                raise AssertionError("reference contract missing from QC packet")
            if not packet["items"][prompt]["broker_identity"]["asset_sha256"]:
                raise AssertionError("broker identity missing from QC packet")


class ReviewEfficiencyTests(unittest.TestCase):
    def test_controller_collects_one_prompt_for_streaming_postprocess(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=2)
            fixture.config["prompt_flow"] = {
                "normal_run_producer_collect": "PER_PROMPT",
                "postprocess_station": "POSTPROCESS_SCRIPT",
            }
            write_json(fixture.config_path, fixture.config)
            fixture.prepare_and_collect()
            accounting = json.loads(
                (fixture.root / "accounting.json").read_text(encoding="utf-8")
            )["generation_accounting"]
            prompt_accounting = fixture.root / "prompt1-accounting.json"
            write_json(prompt_accounting, {
                "generation_accounting": {"Prompt1": accounting["Prompt1"]}
            })
            streamed = run_script(
                "wcb_review_controller.py",
                "collect",
                "--job-card",
                str(fixture.card_path),
                "--contract",
                str(fixture.contract_path),
                "--generation-accounting",
                str(prompt_accounting),
                "--prompts",
                "Prompt1",
                "--workspace",
                str(fixture.root),
                "--config",
                str(fixture.config_path),
            )
            payload = json.loads(streamed.stdout)
            self.assertEqual(payload["done"], ["Prompt1"])
            self.assertEqual(payload["next_station"], "POSTPROCESS_SCRIPT")
            self.assertEqual(
                payload["postprocess_dispatches"][0]["prompt"], "Prompt1"
            )
            self.assertTrue(
                (fixture.root / payload["production_manifest"]).is_file()
            )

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

    def test_reference_safe_zone_adjustment_must_be_in_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=1)
            adjustment = (
                "Move every card, phone, badge, and focal object below the "
                "top-right generation exclusion."
            )
            fixture.manifest[
                "reference_safe_zone_compatibility_by_prompt"
            ]["Prompt1"] = "ADJUST_REQUIRED"
            fixture.manifest[
                "reference_composition_adjustment_by_prompt"
            ]["Prompt1"] = adjustment
            write_json(fixture.manifest_path, fixture.manifest)
            blocked = fixture.build_contract(expected=1)
            self.assertIn(
                "prompt missing Reference Safe Zone adjustment",
                blocked.stderr,
            )

            prompt_path = (
                fixture.root
                / fixture.manifest["prompt_paths_by_prompt"]["Prompt1"]
            )
            prompt_path.write_text(
                prompt_path.read_text(encoding="utf-8")
                + f"\n{adjustment}\n",
                encoding="utf-8",
            )
            accepted = fixture.build_contract()
            self.assertEqual(json.loads(accepted.stdout)["status"], "PASS")
            contract = json.loads(
                fixture.contract_path.read_text(encoding="utf-8")
            )
            self.assertEqual(
                contract["items"]["Prompt1"][
                    "reference_safe_zone_compatibility"
                ],
                "ADJUST_REQUIRED",
            )

    def test_contract_requires_reference_contract_and_broker_asset(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=1)
            del fixture.manifest["reference_contract_by_prompt"]
            write_json(fixture.manifest_path, fixture.manifest)
            missing_contract = fixture.build_contract(expected=1)
            self.assertIn(
                "manifest missing object: reference_contract_by_prompt",
                missing_contract.stderr,
            )

        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=1)
            fixture.manifest["broker_identity_by_prompt"]["Prompt1"][
                "asset_path"
            ] = str(fixture.reference_asset.relative_to(fixture.root))
            write_json(fixture.manifest_path, fixture.manifest)
            missing_broker_asset = fixture.build_contract(expected=1)
            self.assertIn(
                "broker logo asset must be in asset_paths_by_prompt",
                missing_broker_asset.stderr,
            )

    def test_reference_page_system_and_evidence_frame_fit_are_hard_bound(self) -> None:
        required_fields = [
            "image_count",
            "visual_hierarchy",
            "palette",
            "background",
            "spacing_density",
            "text_zones",
            "broker_identity_region",
            "safe_zone_adaptation",
            "must_match",
            "forbidden_style_drift",
            "reference_visual_audit",
            "reference_page_system",
            "reference_nontransferable_content",
            "evidence_frame_fit",
            "allowed_adaptations",
        ]
        config = {
            "review_reference_policy": {
                "reference_contract_fields": required_fields,
                "layout_regions_required": False,
            },
        }
        reference_sha = "1" * 64
        evidence_sha = "2" * 64
        broker_sha = "3" * 64
        contract = {
            "image_count": 1,
            "visual_hierarchy": ["headline", "evidence", "caption"],
            "palette": "Reference-controlled palette",
            "background": "Reference-controlled background",
            "spacing_density": "Reference-controlled spacing",
            "text_zones": "Reference-controlled text hierarchy",
            "broker_identity_region": "upper-left",
            "safe_zone_adaptation": "top-right remains background only",
            "must_match": ["Layout", "Mood & Tone", "color"],
            "forbidden_style_drift": ["generic replacement layout"],
            "reference_visual_audit": {
                "inspected_by": "Agent01",
                "reference_sha256s": [reference_sha],
                "layout_summary": "Reference macro layout inspected",
                "card_treatment": "Reference card style inspected",
                "typography_hierarchy": "Reference hierarchy inspected",
                "palette_background": "Reference Mood & Tone inspected",
                "template_fidelity_decision": "PASS",
            },
            "reference_page_system": {
                "inspected_by": "Agent01",
                "controls_page_visuals_only": True,
                "style_summary": "match Reference style and image count",
                "mood_tone": "match Reference",
                "top_band": "match Reference",
                "bottom_band": "match Reference",
                "background": "match Reference",
                "palette": "match Reference",
                "border_card_treatment": "match Reference",
                "typography_hierarchy": "match Reference",
                "spacing_composition": "match Reference",
                "evidence_image_count": "one evidence image",
            },
            "reference_nontransferable_content": [
                "sample media",
                "placeholder illustration",
                "scenic or synthetic filler",
            ],
            "evidence_frame_fit": {
                "inspected_by": "Agent01",
                "evidence_present": True,
                "fit_authority": "SOURCE_EVIDENCE_ASPECT_RATIO",
                "fit_mode": (
                    "FRAME_HUGS_SOURCE_ASPECT_RATIO_NO_CROP_NO_DISTORTION"
                ),
                "source_asset_sha256s": [evidence_sha],
                "frame_adaptation_instruction": (
                    "Use the Reference evidence region as a placement envelope "
                    "and fit a fresh frame to the source evidence ratio."
                ),
                "reference_placeholder_reuse_forbidden": True,
                "synthetic_fill_inside_evidence_frame_forbidden": True,
            },
            "allowed_adaptations": ["current evidence"],
        }
        reference_rows = [{"sha256": reference_sha}]
        asset_rows = [
            {
                "path": "evidence.png",
                "sha256": evidence_sha,
                "width": 480,
                "height": 960,
                "aspect_ratio": 0.5,
            },
            {
                "path": "broker.png",
                "sha256": broker_sha,
                "width": 100,
                "height": 100,
                "aspect_ratio": 1.0,
            },
        ]

        normalized = validated_reference_contract(
            contract,
            "Prompt1",
            1,
            config,
            reference_rows,
            asset_rows,
            {broker_sha},
        )
        self.assertEqual(
            normalized["evidence_frame_fit"]["evidence_assets"],
            [asset_rows[0]],
        )

        wrong_fit = copy.deepcopy(contract)
        wrong_fit["evidence_frame_fit"]["fit_mode"] = "CONTAIN_IN_REFERENCE_CARD"
        with self.assertRaisesRegex(ValueError, "source-fitted uncropped frame"):
            validated_reference_contract(
                wrong_fit,
                "Prompt1",
                1,
                config,
                reference_rows,
                asset_rows,
                {broker_sha},
            )

        placeholder_allowed = copy.deepcopy(contract)
        placeholder_allowed["evidence_frame_fit"][
            "reference_placeholder_reuse_forbidden"
        ] = False
        with self.assertRaisesRegex(ValueError, "forbid Reference placeholder reuse"):
            validated_reference_contract(
                placeholder_allowed,
                "Prompt1",
                1,
                config,
                reference_rows,
                asset_rows,
                {broker_sha},
            )

    def test_generation_safe_zone_structure_is_checksum_bound(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=1)
            generation_exclusion = {
                "coordinate_mode": "normalized_plus_planning_fallback",
                "normalized_region": {
                    "right_fraction": 0.25,
                    "top_fraction": 0.2,
                },
                "planning_canvas": [1024, 576],
                "planning_fallback": {"x_min": 760, "y_max": 110},
                "forbid_all_objects": True,
            }
            fixture.config["logo_safe_zone_policy"][
                "generation_exclusion"
            ] = generation_exclusion
            write_json(fixture.config_path, fixture.config)
            blocked = fixture.build_contract(expected=1)
            self.assertIn(
                "logo Safe Zone generation exclusion mismatch",
                blocked.stderr,
            )
            fixture.manifest["logo_safe_zone_by_prompt"]["Prompt1"][
                "generation_exclusion"
            ] = generation_exclusion
            write_json(fixture.manifest_path, fixture.manifest)
            accepted = fixture.build_contract()
            self.assertEqual(json.loads(accepted.stdout)["status"], "PASS")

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
            extra_source = qc_output / "Prompt2.png"
            Image.new("RGB", (1024, 576), (90, 80, 70)).save(extra_source)
            digest = sha256(source)
            final_name = "approved-final.webp"
            required_safe_status = "PASS_NO_VISIBLE_SAFE_ZONE_PLACEHOLDER"
            reference_sha = "a" * 64
            reference_contract_sha = "c" * 64
            broker_sha = "b" * 64
            rubric_dimensions = {
                "reference_fidelity": {"max": 3, "minimum": 2.4},
                "asset_evidence_fidelity": {"max": 2, "minimum": 1.5},
                "text_readability": {"max": 1.5, "minimum": 1},
                "broker_prominence": {"max": 1, "minimum": 0.8},
                "visual_craft": {"max": 1.5, "minimum": 1},
                "safe_zone_technical": {"max": 1, "minimum": 1},
            }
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
                        "webp-export-permits/{export_batch_id}.json"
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
                "review_pre_qc": {
                    "agent04_staged_packet_path": (
                        "jobs/QC/input/{job_id}/prompts/{prompt}/"
                        "review-qc-packet.json"
                    ),
                },
                "review_qc_rubric": {
                    "enabled": True,
                    "job_types": ["review", "article_image"],
                    "total_max": 10,
                    "pass_score": 8.5,
                    "dimensions": rubric_dimensions,
                    "required_fact_fields": [
                        "score",
                        "score_breakdown",
                        "score_notes",
                        "reference_comparison",
                        "broker_identity_check",
                    ],
                    "reference_comparison_fields": [
                        "reference_sha256s",
                        "reference_contract_sha256",
                        "matched",
                        "deviations",
                    ],
                    "broker_pass_status": (
                        "PASS_PROMINENT_AND_ACCURATE"
                    ),
                },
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
            qc_packet = (
                root
                / "jobs/QC/input"
                / JOB_ID
                / "prompts/Prompt1/review-qc-packet.json"
            )
            write_json(
                qc_packet,
                {
                    "workflow_version": WORKFLOW,
                    "job_id": JOB_ID,
                    "prompt": "Prompt1",
                    "item": {
                        "image_sha256": digest,
                        "source_references": [{
                            "sha256": reference_sha,
                        }],
                        "reference_contract_sha256": (
                            reference_contract_sha
                        ),
                        "broker_identity": {
                            "asset_sha256": broker_sha,
                        },
                    },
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
                        "score": 9,
                        "score_breakdown": {
                            "reference_fidelity": 2.5,
                            "asset_evidence_fidelity": 2,
                            "text_readability": 1.5,
                            "broker_prominence": 1,
                            "visual_craft": 1,
                            "safe_zone_technical": 1,
                        },
                        "score_notes": {
                            name: f"{name} passes"
                            for name in rubric_dimensions
                        },
                        "reference_comparison": {
                            "reference_sha256s": [reference_sha],
                            "reference_contract_sha256": (
                                reference_contract_sha
                            ),
                            "matched": ["layout", "hierarchy"],
                            "deviations": [],
                        },
                        "broker_identity_check": {
                            "status": "PASS_PROMINENT_AND_ACCURATE",
                            "asset_sha256": broker_sha,
                            "score": 1,
                        },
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
            low_reference = json.loads(
                facts_path.read_text(encoding="utf-8")
            )
            low_reference["images"][0]["score_breakdown"][
                "reference_fidelity"
            ] = 2.3
            low_reference["images"][0]["score"] = 8.8
            write_json(facts_path, low_reference)
            rubric_blocked = run_script(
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
                "reference_fidelity score 2.3 is outside PASS range",
                rubric_blocked.stderr,
            )
            low_reference["images"][0]["score_breakdown"][
                "reference_fidelity"
            ] = 2.5
            low_reference["images"][0]["score"] = 9
            write_json(facts_path, low_reference)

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
            self.assertFalse((final_dir / "Prompt2.webp").exists())
            exported_card = json.loads(job_card.read_text(encoding="utf-8"))
            self.assertEqual(
                exported_card["state"]["facts"]["prompt_delivery"]["items"][
                    "Prompt1"
                ]["status"],
                "EXPORTED",
            )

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
            partial_guard_path = (
                root / json.loads(partial.stdout)["guard"]
            )
            self.assertEqual(
                json.loads(partial_guard_path.read_text(encoding="utf-8"))[
                    "agent04_result_status"
                ],
                "PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT",
            )

            snapshot_root = (
                job_card.parent / "station-results" / "Agent04"
            )
            snapshot_root.mkdir(parents=True, exist_ok=True)
            snapshot_result = snapshot_root / f"{sha256(result_path)}.json"
            snapshot_manifest = snapshot_result.with_suffix(".manifest.json")
            snapshot_facts = snapshot_result.with_suffix(".facts.json")
            snapshot_result.write_bytes(result_path.read_bytes())
            snapshot_manifest.write_bytes(manifest_path.read_bytes())
            snapshot_facts.write_bytes(facts_path.read_bytes())
            snapshot_card = json.loads(job_card.read_text(encoding="utf-8"))
            snapshot_card.setdefault("state", {}).setdefault(
                "facts", {}
            )["prompt_delivery"] = {
                "latest_export_result_snapshot": str(snapshot_result),
                "manifest_snapshot": str(snapshot_manifest),
                "manifest_sha256": sha256(snapshot_manifest),
                "facts_snapshot": str(snapshot_facts),
                "facts_sha256": sha256(snapshot_facts),
            }
            write_json(job_card, snapshot_card)
            result["status"] = "LANGUAGE_PASS"
            write_json(result_path, result)
            immutable_pass = run_script(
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
                json.loads(immutable_pass.stdout)["status"],
                "WEBP_EXPORT_GUARD_PASS",
            )
            language_only = run_script(
                "wcb_webp_export_guard.py",
                "--job-card",
                str(job_card),
                "--agent04-result",
                str(result_path),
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
                rejected_image = root / f"round-{generation_round}.png"
                rejected_image.write_bytes(character.encode("ascii"))
                rejected_sha = sha256(rejected_image)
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
                    rejected_sha,
                    "--image-path",
                    str(rejected_image),
                    "--workspace",
                    str(root),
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
            stopped_card = json.loads(card_path.read_text(encoding="utf-8"))
            stopped_delivery = stopped_card["state"]["facts"]["prompt_delivery"]
            self.assertEqual(
                stopped_delivery["items"]["Prompt1"]["status"],
                "STOP_BRIEF_REQUIRED",
            )
            self.assertEqual(stopped_delivery["repair_pending_prompts"], [])
            self.assertEqual(stopped_delivery["stopped_prompts"], ["Prompt1"])
            blocked_delta = run_script(
                "wcb_delta_run_packager.py",
                "--job-card", str(card_path),
                "--affected", "Prompt1",
                "--target-station", "Agent02",
                "--source-result", str(root / "unused-result.json"),
                "--workspace", str(root),
                "--config", str(config_path),
                expected=1,
            )
            self.assertIn(
                "does not authorize DELTA_RUN",
                blocked_delta.stderr,
            )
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
                sha256(root / "round-1.png"),
                "--image-path",
                str(root / "round-1.png"),
                "--workspace",
                str(root),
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
            skipped_image = root / "round-2.png"
            skipped_image.write_bytes(b"d")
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
                sha256(skipped_image),
                "--image-path",
                str(skipped_image),
                "--workspace",
                str(root),
                "--config",
                str(config_path),
                expected=1,
            )
            self.assertIn("was not authorized", skipped.stderr)

    def test_delta_packager_sets_active_subset_independent_of_done(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = ReviewFixture(Path(directory), prompts=2)
            fixture.config["station_input_roots"] = {
                "Agent02": "jobs/Image Producer/input"
            }
            fixture.config["quality"] = {"max_regenerate_rounds": 2}
            write_json(fixture.config_path, fixture.config)
            card = json.loads(fixture.card_path.read_text(encoding="utf-8"))
            card["state"] = {
                "done": ["Prompt2"],
                "facts": {},
            }
            write_json(fixture.card_path, card)
            source_result = fixture.root / "latest-result.json"
            write_json(
                source_result,
                {
                    "status": "REGENERATE",
                    "repair_rows": [
                        {
                            "prompt": "Prompt1",
                            "delta_brief": (
                                "Fix only the visible text defect in the rejected "
                                "Prompt1 image. Replace the incorrect headline with "
                                "the approved headline and preserve broker logo, "
                                "evidence frame, Safe Zone, and all passed styling."
                            ),
                            "critical_defects": [
                                {
                                    "code": "VISIBLE_TEXT_MISMATCH",
                                    "bbox": [80, 120, 760, 210],
                                    "actual": "wrong headline",
                                    "expected": "approved headline",
                                }
                            ],
                            "rejected_image_path": "rejected-Prompt1.png",
                            "image_sha256": "0" * 64,
                            "preserve_passed_elements": [
                                "broker logo",
                                "evidence frame",
                                "Safe Zone",
                                "all passed styling",
                            ],
                            "repair_scope": (
                                "Replace only the rejected headline inside the "
                                "declared bbox."
                            ),
                        }
                    ],
                },
            )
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
            rejected_image = fixture.root / "rejected-Prompt1.png"
            rejected_image.write_bytes(b"rejected Prompt1")
            rejected_sha = sha256(rejected_image)
            source_payload = json.loads(source_result.read_text(encoding="utf-8"))
            source_payload["repair_rows"][0]["image_sha256"] = rejected_sha
            write_json(source_result, source_payload)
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
                rejected_sha,
                "--image-path",
                str(rejected_image),
                "--workspace",
                str(fixture.root),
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
            self.assertEqual(manifest["active_prompt_subset"], ["Prompt1"])
            self.assertEqual(
                manifest["items"]["Prompt1"],
                {
                    "repair_round": 1,
                    "rejected_image_path": "rejected-Prompt1.png",
                    "rejected_image_sha256": rejected_sha,
                },
            )
            card = json.loads(fixture.card_path.read_text(encoding="utf-8"))
            self.assertEqual(card["state"]["done"], ["Prompt2"])
            subset = card["state"]["active_prompt_subset"]
            self.assertEqual(subset["prompts"], ["Prompt1"])
            self.assertEqual(
                subset["subset_sha256"],
                manifest["active_prompt_subset_sha256"],
            )

            fixture.build_contract()
            run_script(
                "wcb_review_controller.py",
                "prepare",
                "--job-card",
                str(fixture.card_path),
                "--contract",
                str(fixture.contract_path),
                "--workspace",
                str(fixture.root),
                "--config",
                str(fixture.config_path),
            )
            controller = json.loads(
                (
                    fixture.root
                    / "jobs/Image Producer/Report"
                    / JOB_ID
                    / "review-controller-manifest.json"
                ).read_text(encoding="utf-8")
            )
            self.assertEqual(controller["processing_set"], ["Prompt1"])
            self.assertEqual(
                controller["repair_subset_sha256"],
                subset["subset_sha256"],
            )
            contract = json.loads(
                fixture.contract_path.read_text(encoding="utf-8")
            )
            repair_lane = contract["owner_by_prompt"]["Prompt1"]
            repair_packet_path = (
                fixture.root
                / "jobs/Image Producer/input"
                / JOB_ID
                / "repairs"
                / subset["subset_sha256"]
                / "lanes"
                / repair_lane
                / "lane-packet.json"
            )
            repair_packet = json.loads(
                repair_packet_path.read_text(encoding="utf-8")
            )
            repair_item = repair_packet["items"]["Prompt1"]
            self.assertEqual(
                repair_item["repair_input"]["sha256"],
                rejected_sha,
            )
            self.assertIn(
                "Fix only the visible text defect",
                repair_item["repair_input"]["repair_brief"],
            )
            self.assertEqual(
                repair_item["repair_input"]["defects"][0]["code"],
                "VISIBLE_TEXT_MISMATCH",
            )
            self.assertEqual(
                repair_item["imagegen_contract"][
                    "required_attached_rejected_image_sha256"
                ],
                rejected_sha,
            )
            self.assertIn(
                "approved headline",
                repair_item["imagegen_contract"]["defect_specific_repair_brief"],
            )

            output_dir = (
                fixture.root / "jobs/Image Producer/output" / JOB_ID
            )
            output_dir.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (1024, 576), (30, 40, 50)).save(
                output_dir / "Prompt1.png"
            )
            item = contract["items"]["Prompt1"]
            accounting = {
                "generation_accounting": {
                    "Prompt1": {
                        "owner_lane": contract["owner_by_prompt"]["Prompt1"],
                        "imagegen_calls": 1,
                        "returned_images": 1,
                        "preview_created": False,
                        "alternate_created": False,
                        "multi_candidate_canvas": False,
                        "single_full_frame": True,
                        "generation_tool": "imagegen",
                        "other_composition_tools_used": False,
                        "attached_asset_sha256s": [
                            row["sha256"] for row in item["assets"]
                        ],
                        "attached_reference_sha256s": [
                            row["sha256"] for row in item["references"]
                        ],
                        "attached_broker_logo_sha256": item[
                            "broker_identity"
                        ]["asset_sha256"],
                        "reference_contract_sha256": item[
                            "reference_contract_sha256"
                        ],
                        "attached_rejected_image_sha256": rejected_sha,
                        "output_file": "Prompt1.png",
                        "run_mode": "DELTA_RUN",
                        "repair_round": 1,
                    }
                }
            }
            accounting_path = fixture.root / "delta-accounting.json"
            write_json(accounting_path, accounting)
            rejected = run_script(
                "wcb_review_controller.py",
                "collect",
                "--job-card",
                str(fixture.card_path),
                "--contract",
                str(fixture.contract_path),
                "--generation-accounting",
                str(accounting_path),
                "--workspace",
                str(fixture.root),
                "--config",
                str(fixture.config_path),
                expected=1,
            )
            self.assertIn(
                "repair_subset_sha256 mismatch",
                rejected.stderr,
            )
            accounting["generation_accounting"]["Prompt1"][
                "repair_subset_sha256"
            ] = subset["subset_sha256"]
            write_json(accounting_path, accounting)
            accepted = run_script(
                "wcb_review_controller.py",
                "collect",
                "--job-card",
                str(fixture.card_path),
                "--contract",
                str(fixture.contract_path),
                "--generation-accounting",
                str(accounting_path),
                "--workspace",
                str(fixture.root),
                "--config",
                str(fixture.config_path),
            )
            self.assertEqual(json.loads(accepted.stdout)["status"], "PASS")
            production = json.loads(
                (
                    fixture.root
                    / "jobs/Image Producer/Report"
                    / JOB_ID
                    / "production-manifest.json"
                ).read_text(encoding="utf-8")
            )
            self.assertEqual(production["processing_set"], ["Prompt1"])
            self.assertEqual(
                production["repair_subset_sha256"],
                subset["subset_sha256"],
            )

    def test_delta_packager_blocks_agent02_without_defect_specific_brief(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fixture = ReviewFixture(Path(tmp))
            fixture.build_contract()
            source_result = fixture.root / "latest-result.json"
            write_json(source_result, {"status": "REGENERATE", "repair_rows": []})
            rejected_image = fixture.root / "rejected-Prompt1.png"
            rejected_image.write_bytes(b"rejected Prompt1")
            rejected_sha = sha256(rejected_image)
            card = json.loads(fixture.card_path.read_text(encoding="utf-8"))
            card.setdefault("state", {})["done"] = ["Prompt2"]
            card["state"].setdefault("facts", {})["repair_quota_by_prompt"] = {
                "Prompt1": {
                    "repair_rounds_authorized": [1],
                    "latest_decision": {
                        "status": "DELTA_RUN_ALLOWED",
                        "next_repair_round": 1,
                    },
                    "failures": [
                        {
                            "generation_round": 0,
                            "image_path": str(
                                rejected_image.relative_to(fixture.root)
                            ),
                            "image_sha256": rejected_sha,
                        }
                    ],
                }
            }
            write_json(fixture.card_path, card)

            result = run_script(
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
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(
                "DEFECT_SPECIFIC_REPAIR_BRIEF_REQUIRED",
                result.stderr,
            )

            valid_base = {
                "prompt": "Prompt1",
                "delta_brief": (
                    "Replace only the wrong headline inside the declared bbox."
                ),
                "defects": [{
                    "code": "VISIBLE_TEXT_MISMATCH",
                    "bbox": [80, 120, 760, 210],
                    "actual": "wrong headline",
                    "expected": "approved headline",
                }],
                "rejected_image_path": str(
                    rejected_image.relative_to(fixture.root)
                ),
                "rejected_image_sha256": rejected_sha,
                "preserve_passed_elements": [
                    "broker logo",
                    "evidence frame",
                    "Safe Zone",
                ],
                "repair_scope": "Replace only the headline in the bbox.",
            }
            invalid_rows = [
                ({**valid_base, "delta_brief": "fix it"}, "generic"),
                (
                    {
                        **valid_base,
                        "defects": [{
                            "code": "VISIBLE_TEXT_MISMATCH",
                            "actual": "wrong headline",
                            "expected": "approved headline",
                        }],
                    },
                    "bbox/area",
                ),
                (
                    {**valid_base, "preserve_passed_elements": []},
                    "preserve_passed_elements",
                ),
            ]
            for invalid_row, expected_message in invalid_rows:
                with self.subTest(expected_message=expected_message):
                    write_json(
                        source_result,
                        {
                            "status": "REGENERATE",
                            "repair_rows": [invalid_row],
                        },
                    )
                    invalid = run_script(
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
                        "DEFECT_SPECIFIC_REPAIR_BRIEF_REQUIRED",
                        invalid.stderr,
                    )
                    self.assertIn(expected_message, invalid.stderr)

    def test_repair_transaction_completion_rejects_mixed_subset(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            card_path = (
                root
                / "jobs/Project Manager/Report ประจำวัน"
                / JOB_ID
                / "job-card.json"
            )
            delta_path = (
                root
                / "jobs/Image Producer/input"
                / JOB_ID
                / "delta-run-manifest.json"
            )
            rejected_image = root / "rejected-Prompt1.png"
            rejected_image.write_bytes(b"rejected")
            items = {
                "Prompt1": {
                    "repair_round": 1,
                    "rejected_image_path": str(
                        rejected_image.relative_to(root)
                    ),
                    "rejected_image_sha256": sha256(rejected_image),
                }
            }
            subset = build_active_subset(
                JOB_ID,
                WORKFLOW,
                str(delta_path.relative_to(root)),
                items,
            )
            write_json(
                delta_path,
                {
                    "job_id": JOB_ID,
                    "active_prompt_subset": ["Prompt1"],
                    "active_prompt_subset_sha256": subset["subset_sha256"],
                    "items": subset["items"],
                },
            )
            transaction_path = (
                root
                / "jobs/Image Producer/Report"
                / JOB_ID
                / "repair-transactions"
                / subset["subset_sha256"]
                / "repair-transaction.json"
            )
            qc_path = transaction_path.parent / "review-qc-packet.json"
            image_sha = "b" * 64
            write_json(
                qc_path,
                {
                    "items": {
                        "Prompt1": {"image_sha256": image_sha}
                    }
                },
            )
            write_json(
                transaction_path,
                {
                    "workflow_version": WORKFLOW,
                    "job_id": JOB_ID,
                    "status": "AWAITING_AGENT06",
                    "active_prompt_subset": ["Prompt1"],
                    "repair_subset_sha256": subset["subset_sha256"],
                    "steps": {
                        "REVIEW_QC_PACKET": {"packet": str(qc_path)}
                    },
                },
            )
            write_json(
                card_path,
                {
                    "job_id": JOB_ID,
                    "workflow_version": WORKFLOW,
                    "required_set": ["Prompt1"],
                    "state": {
                        "active_prompt_subset": subset,
                        "facts": {
                            "repair_transaction_path": str(
                                transaction_path
                            )
                        },
                    },
                },
            )
            agent06 = root / "agent06.json"
            agent04 = root / "agent04.json"
            common = {
                "job_id": JOB_ID,
                "workflow_version": WORKFLOW,
                "repair_subset_sha256": subset["subset_sha256"],
                "images": [{
                    "prompt": "Prompt1",
                    "image_sha256": image_sha,
                }],
            }
            write_json(agent06, common)
            write_json(
                agent04,
                {
                    **common,
                    "repair_subset_sha256": "c" * 64,
                },
            )
            blocked = run_script(
                "wcb_repair_transaction.py",
                "--job-card",
                str(card_path),
                "--agent06-facts",
                str(agent06),
                "--agent04-facts",
                str(agent04),
                "--workspace",
                str(root),
                expected=1,
            )
            self.assertIn(
                "Agent04 repair transaction identity mismatch",
                blocked.stderr,
            )
            write_json(agent04, common)
            accepted = run_script(
                "wcb_repair_transaction.py",
                "--job-card",
                str(card_path),
                "--agent06-facts",
                str(agent06),
                "--agent04-facts",
                str(agent04),
                "--workspace",
                str(root),
            )
            self.assertEqual(json.loads(accepted.stdout)["status"], "PASS")
            completed = json.loads(
                transaction_path.read_text(encoding="utf-8")
            )
            self.assertEqual(completed["status"], "QC_TERMINAL")
            write_json(
                agent06,
                {
                    **common,
                    "images": [{
                        "prompt": "Prompt1",
                        "image_sha256": image_sha,
                        "status": "FIX_TEXT",
                    }],
                },
            )
            language_repair = run_script(
                "wcb_repair_transaction.py",
                "--job-card",
                str(card_path),
                "--agent06-facts",
                str(agent06),
                "--workspace",
                str(root),
            )
            self.assertEqual(
                json.loads(language_repair.stdout)["status"],
                "PASS",
            )
            completed = json.loads(
                transaction_path.read_text(encoding="utf-8")
            )
            self.assertEqual(
                completed["steps"]["Agent04"]["status"],
                "SKIPPED_NO_LANGUAGE_PASS",
            )

    def test_repair_staging_removes_only_prompt_pngs_outside_subset(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            staging = Path(directory)
            for name in (
                "Prompt1.png",
                "Prompt2.png",
                "candidate-old.png",
                "notes.json",
            ):
                (staging / name).write_bytes(b"test")
            removed = remove_stale_prompt_pngs(staging, {"Prompt1"})
            self.assertEqual(
                [path.name for path in removed],
                ["Prompt2.png"],
            )
            self.assertTrue((staging / "Prompt1.png").is_file())
            self.assertTrue((staging / "candidate-old.png").is_file())
            self.assertTrue((staging / "notes.json").is_file())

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
                prompt_packet_path = (
                    fixture.root
                    / previous["per_prompt_packets"][prompt]["canonical"]
                )
                prompt_packet = json.loads(
                    prompt_packet_path.read_text(encoding="utf-8")
                )
                self.assertEqual(prompt_packet["prompt"], prompt)
                self.assertEqual(prompt_packet["processing_set"], [prompt])
                self.assertEqual(set(prompt_packet), {
                    "schema_version",
                    "workflow_version",
                    "job_id",
                    "job_type",
                    "status",
                    "created_at",
                    "prompt",
                    "processing_set",
                    "run_mode",
                    "repair_subset_sha256",
                    "repair_round",
                    "authority",
                    "language_translation_qc_rubric",
                    "warnings",
                    "safe_zone_triage",
                    "item",
                    "packet_sha256",
                })
                staged = (
                    fixture.root
                    / previous["per_prompt_packets"][prompt][
                        "agent06_staged"
                    ]
                )
                self.assertEqual(
                    staged.read_bytes(),
                    prompt_packet_path.read_bytes(),
                )
                staged_agent04 = (
                    fixture.root
                    / previous["per_prompt_packets"][prompt][
                        "agent04_staged"
                    ]
                )
                self.assertEqual(
                    staged_agent04.read_bytes(),
                    prompt_packet_path.read_bytes(),
                )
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
            "automatic_on_health_threshold_when_idle",
        )
        self.assertTrue(policy["thread_rotation_auto_allowed"])
        self.assertTrue(policy["thread_rotation_requires_idle_confirmation"])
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

    def test_review_imagegen_reference_qc_policy_is_enforced(self) -> None:
        config = json.loads(
            (REPO / "config/wcb_factory.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            config["asset_fidelity_policy"]["generation_tool"],
            "imagegen",
        )
        self.assertFalse(
            config["asset_fidelity_policy"][
                "other_composition_tools_allowed"
            ]
        )
        reference = config["review_reference_policy"]
        self.assertEqual(reference["reference_role"], "style_count_quality_only")
        self.assertFalse(reference["layout_regions_required"])
        self.assertNotIn("layout_regions", reference["reference_contract_fields"])
        self.assertIn(
            "style_summary",
            reference["reference_page_system_fields"],
        )
        self.assertIn(
            "evidence_image_count",
            reference["reference_page_system_fields"],
        )
        self.assertIn(
            "Do not copy the Reference evidence frame geometry",
            reference["imagegen_reference_instruction"],
        )
        self.assertIn(
            "reference evidence frame geometry copied",
            config["asset_fidelity_policy"]["blocked_transforms"],
        )
        self.assertTrue(reference["attachment_required_every_imagegen_call"])
        self.assertTrue(reference["attachment_required_on_repair"])
        self.assertTrue(reference["reference_contract_required"])
        self.assertTrue(config["broker_identity_policy"]["asset_required"])
        self.assertEqual(
            config["review_efficiency"]["producer_dispatch_mode"],
            "parallel_single_wave",
        )
        self.assertIn(
            "items.{prompt}.rejected_image_path",
            config["repair_transaction"]["authority_fields"],
        )
        self.assertEqual(
            config["latency_diagnostics"]["review_target_minutes"],
            45,
        )
        rubric = config["review_qc_rubric"]
        self.assertEqual(rubric["pass_score"], 8.5)
        self.assertEqual(
            rubric["dimensions"]["reference_fidelity"]["minimum"],
            2.4,
        )
        self.assertEqual(
            rubric["dimensions"]["broker_prominence"]["minimum"],
            0.8,
        )
        self.assertTrue(
            config["token_ledger"]["separate_token_and_image_generation_cost"]
        )
        self.assertEqual(
            config["handoff_policy"]["routine_coordination_owner"],
            "DETERMINISTIC_DISPATCH_ENVELOPE",
        )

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
                    "event": "JOB_QUEUED",
                    "station": "Agent06",
                },
                {
                    "at": "2026-07-01T00:00:30Z",
                    "event": "STATION_DISPATCHED",
                    "station": "Agent06",
                },
                {
                    "at": "2026-07-01T00:02:00Z",
                    "event": "STATION_STARTED",
                    "station": "Agent06",
                },
                {
                    "at": "2026-07-01T00:05:00Z",
                    "event": "STATION_RESULT",
                    "station": "Agent06",
                    "status": "FIX_TEXT",
                },
                {
                    "at": "2026-07-01T00:05:00Z",
                    "event": "STATION_DISPATCHED",
                    "station": "Agent02",
                },
                {
                    "at": "2026-07-01T00:05:30Z",
                    "event": "STATION_STARTED",
                    "station": "Agent02",
                },
                {
                    "at": "2026-07-01T00:08:00Z",
                    "event": "STATION_RESULT",
                    "station": "Agent02",
                    "status": "PASS_READY",
                },
                {
                    "at": "2026-07-01T00:08:00Z",
                    "event": "STATION_DISPATCHED",
                    "station": "RESIZE_SCRIPT",
                },
                {
                    "at": "2026-07-01T00:08:02Z",
                    "event": "STATION_STARTED",
                    "station": "RESIZE_SCRIPT",
                },
                {
                    "at": "2026-07-01T00:08:10Z",
                    "event": "STATION_RESULT",
                    "station": "RESIZE_SCRIPT",
                    "status": "PASS_READY",
                },
                {
                    "at": "2026-07-01T00:08:10Z",
                    "event": "STATION_DISPATCHED",
                    "station": "LOGO_SCRIPT",
                },
                {
                    "at": "2026-07-01T00:08:12Z",
                    "event": "STATION_STARTED",
                    "station": "LOGO_SCRIPT",
                },
                {
                    "at": "2026-07-01T00:08:20Z",
                    "event": "STATION_RESULT",
                    "station": "LOGO_SCRIPT",
                    "status": "PASS_READY",
                },
                {
                    "at": "2026-07-01T00:08:20Z",
                    "event": "STATION_DISPATCHED",
                    "station": "Agent06",
                },
                {
                    "at": "2026-07-01T00:08:30Z",
                    "event": "STATION_STARTED",
                    "station": "Agent06",
                },
                {
                    "at": "2026-07-01T00:10:00Z",
                    "event": "STATION_RESULT",
                    "station": "Agent06",
                    "status": "LANGUAGE_PASS",
                },
                {
                    "at": "2026-07-01T00:10:00Z",
                    "event": "STATION_DISPATCHED",
                    "station": "Agent04",
                },
                {
                    "at": "2026-07-01T00:10:30Z",
                    "event": "STATION_STARTED",
                    "station": "Agent04",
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
            self.assertEqual(timing["timing_mode"], "LIFECYCLE_EVENTS")
            self.assertEqual(timing["queue_wait_seconds"], 194)
            self.assertEqual(timing["execution_time_seconds"], 706)
            self.assertEqual(timing["production_elapsed_seconds"], 780)
            self.assertEqual(
                timing["soft_budget"]["elapsed_basis"],
                "execution_time",
            )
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
            self.assertEqual(
                recorded_card["state"]["facts"]["queue_wait_seconds"],
                194,
            )
            self.assertEqual(
                recorded_card["state"]["facts"]["execution_time_seconds"],
                706,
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

    def test_job_timing_does_not_guess_incomplete_lifecycle_durations(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            card_path = root / "job-card.json"
            audit_path = root / "audit-events.ndjson"
            output = root / "timing-summary.json"
            write_json(
                card_path,
                {
                    "job_id": JOB_ID,
                    "job_type": "review",
                    "workflow_version": WORKFLOW,
                    "state": {"facts": {}},
                },
            )
            events = [
                {
                    "at": "2026-07-01T00:00:00Z",
                    "event": "JOB_QUEUED",
                    "station": "Agent01",
                },
                {
                    "at": "2026-07-01T00:00:00Z",
                    "event": "STATION_DISPATCHED",
                    "station": "Agent01",
                },
                {
                    "at": "2026-07-01T00:01:00Z",
                    "event": "STATION_STARTED",
                    "station": "Agent01",
                },
                {
                    "at": "2026-07-01T00:02:00Z",
                    "event": "STATION_RESULT",
                    "station": "Agent01",
                    "status": "PASS",
                },
                {
                    "at": "2026-07-01T00:02:00Z",
                    "event": "STATION_DISPATCHED",
                    "station": "RESIZE_SCRIPT",
                },
                {
                    "at": "2026-07-01T00:02:10Z",
                    "event": "STATION_RESULT",
                    "station": "RESIZE_SCRIPT",
                    "status": "PASS_READY",
                },
                {
                    "at": "2026-07-01T00:02:20Z",
                    "event": "STATION_DISPATCHED",
                    "station": "Agent06",
                },
                {
                    "at": "2026-07-01T00:02:30Z",
                    "event": "STATION_STARTED",
                    "station": "Agent06",
                },
                {
                    "at": "2026-07-01T00:02:40Z",
                    "event": "STATION_DISPATCHED",
                    "station": "MCP_WEBP_EXPORT",
                },
            ]
            with audit_path.open("w", encoding="utf-8") as handle:
                for event in events:
                    handle.write(json.dumps(event) + "\n")
            run_script(
                "wcb_job_timing.py",
                "--job-card",
                str(card_path),
                "--audit-events",
                str(audit_path),
                "--after",
                "2026-07-01T00:00:00Z",
                "--before",
                "2026-07-01T00:05:00Z",
                "--output",
                str(output),
            )
            timing = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(timing["queue_wait_seconds"], 70)
            self.assertEqual(timing["execution_time_seconds"], 60)
            self.assertEqual(
                timing["lifecycle"]["unclassified_elapsed_seconds"],
                170,
            )
            rows = {
                row["station"]: row
                for row in timing["lifecycle"]["occurrences"]
            }
            self.assertIsNone(rows["RESIZE_SCRIPT"]["queue_wait_seconds"])
            self.assertEqual(
                rows["RESIZE_SCRIPT"]["deterministic_elapsed_seconds"],
                10,
            )
            self.assertIsNone(rows["Agent06"]["execution_seconds"])
            self.assertIsNone(rows["MCP_WEBP_EXPORT"]["queue_wait_seconds"])
            self.assertNotIn("LIFECYCLE_INTERVALS_OVERLAP", timing["warnings"])

    def test_job_timing_counts_prompt_level_partial_repair_cycles(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            card_path = root / "job-card.json"
            audit_path = root / "audit-events.ndjson"
            output = root / "timing-summary.json"
            write_json(
                card_path,
                {
                    "job_id": JOB_ID,
                    "job_type": "review",
                    "workflow_version": WORKFLOW,
                    "state": {
                        "facts": {
                            "repair_quota_by_prompt": {
                                "Prompt1": {"repair_rounds_authorized": [1]}
                            }
                        }
                    },
                },
            )
            events = [
                {
                    "at": "2026-07-01T00:00:00Z",
                    "event": "JOB_QUEUED",
                    "station": "Agent04",
                },
                {
                    "at": "2026-07-01T00:00:00Z",
                    "event": "STATION_DISPATCHED",
                    "station": "Agent04",
                },
                {
                    "at": "2026-07-01T00:00:10Z",
                    "event": "STATION_STARTED",
                    "station": "Agent04",
                },
                {
                    "at": "2026-07-01T00:01:00Z",
                    "event": "STATION_RESULT",
                    "station": "Agent04",
                    "status": "PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT",
                },
                {
                    "at": "2026-07-01T00:01:10Z",
                    "event": "STATION_STARTED",
                    "station": "Agent02",
                },
                {
                    "at": "2026-07-01T00:02:00Z",
                    "event": "STATION_RESULT",
                    "station": "Agent02",
                    "status": "PASS",
                },
                {
                    "at": "2026-07-01T00:02:00Z",
                    "event": "STATION_DISPATCHED",
                    "station": "Agent04",
                },
                {
                    "at": "2026-07-01T00:02:10Z",
                    "event": "STATION_STARTED",
                    "station": "Agent04",
                },
                {
                    "at": "2026-07-01T00:03:00Z",
                    "event": "STATION_RESULT",
                    "station": "Agent04",
                    "status": "QC_PASS_READY_FOR_WEBP_EXPORT",
                },
            ]
            with audit_path.open("w", encoding="utf-8") as handle:
                for event in events:
                    handle.write(json.dumps(event) + "\n")
            run_script(
                "wcb_job_timing.py",
                "--job-card",
                str(card_path),
                "--audit-events",
                str(audit_path),
                "--after",
                "2026-07-01T00:00:00Z",
                "--before",
                "2026-07-01T00:03:00Z",
                "--output",
                str(output),
            )
            timing = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(len(timing["repair_cycles"]), 1)
            self.assertEqual(timing["repair_elapsed_seconds"], 120)
            self.assertEqual(
                timing["repair_cycles"][0]["source"],
                "AGENT04_PARTIAL_TO_NEXT_RESULT_WITH_AGENT02_REPAIR",
            )

    def test_station_start_is_required_and_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            card_path = (
                root
                / "jobs/Project Manager/Report ประจำวัน"
                / JOB_ID
                / "job-card.json"
            )
            audit_path = card_path.parent / "audit-events.ndjson"
            write_json(
                card_path,
                {
                    "job_id": JOB_ID,
                    "route_plan": ["Agent01", "Agent02"],
                    "state": {"current_station": "Agent01"},
                },
            )
            audit_path.parent.mkdir(parents=True, exist_ok=True)
            audit_path.write_text(
                json.dumps({
                    "at": "2026-07-01T00:00:00Z",
                    "event": "STATION_DISPATCHED",
                    "station": "Agent01",
                }) + "\n",
                encoding="utf-8",
            )
            started = run_script(
                "wcb_job_state.py",
                "station-start",
                "--job-card",
                str(card_path),
                "--station",
                "Agent01",
                "--at",
                "2026-07-01T00:01:00Z",
            )
            self.assertEqual(json.loads(started.stdout)["status"], "PASS")
            duplicate = run_script(
                "wcb_job_state.py",
                "station-start",
                "--job-card",
                str(card_path),
                "--station",
                "Agent01",
                "--at",
                "2026-07-01T00:02:00Z",
            )
            self.assertEqual(
                json.loads(duplicate.stdout)["status"],
                "ALREADY_STARTED",
            )
            events = [
                json.loads(line)
                for line in audit_path.read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual(
                sum(
                    event["event"] == "STATION_STARTED"
                    for event in events
                ),
                1,
            )
            invalid = run_script(
                "wcb_job_state.py",
                "station-start",
                "--job-card",
                str(card_path),
                "--station",
                "Agent01",
                "--at",
                "2026-07-01T00:03:00",
                expected=1,
            )
            self.assertIn("must include a timezone", invalid.stderr)

    def test_registered_station_queue_reserves_fifo_and_blocks_overlap(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = {
                "registered_station_tasks": {
                    "Agent01": {"thread_id": "thread-agent01"}
                },
                "station_result_paths": {
                    "Agent01": (
                        "jobs/Prompt checker/output/{job_id}/"
                        "station-result.json"
                    )
                },
            }
            cards = []
            for number in (1, 2):
                job_id = f"queue_job_{number}"
                card_path = (
                    root
                    / "jobs/Project Manager/Report ประจำวัน"
                    / job_id
                    / "job-card.json"
                )
                write_json(card_path, {
                    "job_id": job_id,
                    "route_plan": ["Agent01"],
                    "state": {
                        "status": "READY",
                        "current_station": "Agent01",
                        "latest_result": None,
                    },
                })
                audit_path = card_path.with_name("audit-events.ndjson")
                audit_path.write_text(
                    json.dumps({
                        "at": f"2026-07-01T00:00:0{number}Z",
                        "event": "STATION_DISPATCHED",
                        "station": "Agent01",
                    }) + "\n",
                    encoding="utf-8",
                )
                cards.append(card_path)

            first = reserve_next(
                workspace=root,
                config=config,
                station="Agent01",
            )
            self.assertEqual(first["status"], "RESERVED")
            self.assertEqual(first["dispatch"]["job_id"], "queue_job_1")
            busy = reserve_next(
                workspace=root,
                config=config,
                station="Agent01",
            )
            self.assertEqual(busy["status"], "BUSY")

            blocked = run_script(
                "wcb_job_state.py",
                "station-start",
                "--job-card",
                str(cards[1]),
                "--station",
                "Agent01",
                expected=1,
            )
            self.assertIn("station already has an active", blocked.stderr)
            run_script(
                "wcb_job_state.py",
                "station-start",
                "--job-card",
                str(cards[0]),
                "--station",
                "Agent01",
                "--wake-id",
                str(first["dispatch"]["wake_id"]),
            )
            with cards[0].with_name("audit-events.ndjson").open(
                "a", encoding="utf-8"
            ) as handle:
                handle.write(json.dumps({
                    "at": "2026-07-01T00:01:00Z",
                    "event": "STATION_RESULT",
                    "station": "Agent01",
                    "status": "PASS",
                }) + "\n")
            second = reserve_next(
                workspace=root,
                config=config,
                station="Agent01",
            )
            self.assertEqual(second["status"], "RESERVED")
            self.assertEqual(second["dispatch"]["job_id"], "queue_job_2")

    def test_station_queue_timeout_requires_pm_verification_before_requeue(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = {
                "station_queue": {"wake_ack_timeout_seconds": 300},
                "registered_station_tasks": {
                    "Agent01": {"thread_id": "thread-agent01"}
                },
                "station_result_paths": {
                    "Agent01": "jobs/Prompt checker/output/{job_id}/station-result.json"
                },
            }
            cards = []
            for number in (1, 2):
                card_path = (
                    root
                    / "jobs/Project Manager/Report ประจำวัน"
                    / f"timeout_job_{number}"
                    / "job-card.json"
                )
                write_json(card_path, {
                    "job_id": f"timeout_job_{number}",
                    "state": {
                        "status": "READY",
                        "current_station": "Agent01",
                        "latest_result": None,
                    },
                })
                card_path.with_name("audit-events.ndjson").write_text(
                    json.dumps({
                        "at": f"2026-07-01T00:00:0{number}Z",
                        "event": "STATION_DISPATCHED",
                        "station": "Agent01",
                    }) + "\n",
                    encoding="utf-8",
                )
                cards.append(card_path)

            first = reserve_next(
                workspace=root,
                config=config,
                station="Agent01",
            )
            wake_event = json.loads(
                cards[0].with_name("audit-events.ndjson")
                .read_text(encoding="utf-8")
                .splitlines()[-1]
            )
            wake_at = datetime.fromisoformat(
                wake_event["at"].replace("Z", "+00:00")
            )
            timed_out_at = wake_at + timedelta(seconds=301)
            busy = {
                "mode": "WAKE_RESERVED",
                "station": "Agent01",
                "job_id": "timeout_job_1",
                "card_path": str(cards[0]),
                "wake_id": first["dispatch"]["wake_id"],
                "wake_at": wake_at.isoformat().replace("+00:00", "Z"),
            }
            timeout = wake_timeout(busy, config, now=timed_out_at)
            self.assertEqual(timeout["status"], "WAKE_ACK_TIMEOUT")
            self.assertTrue(timeout["pm_verification_required"])
            with self.assertRaisesRegex(ValueError, "PM verification"):
                recover_timeout(
                    workspace=root,
                    config=config,
                    station="Agent01",
                    wake_id=first["dispatch"]["wake_id"],
                    pm_verified=False,
                    now=timed_out_at,
                )
            recovered = recover_timeout(
                workspace=root,
                config=config,
                station="Agent01",
                wake_id=first["dispatch"]["wake_id"],
                pm_verified=True,
                now=timed_out_at,
            )
            self.assertEqual(recovered["status"], "REQUEUED")
            self.assertEqual(
                recovered["next_reservation"]["dispatch"]["job_id"],
                "timeout_job_1",
            )
            self.assertNotEqual(
                recovered["next_reservation"]["dispatch"]["wake_id"],
                first["dispatch"]["wake_id"],
            )

    def test_station_queue_prefers_production_over_repair_when_enabled(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = {
                "station_queue": {
                    "queue_lanes": {
                        "PRODUCTION": {"repair": False},
                        "REPAIR": {"repair": True},
                    },
                },
                "registered_station_tasks": {
                    "Agent01": {"thread_id": "thread-agent01"},
                },
                "station_result_paths": {
                    "Agent01": "jobs/Prompt checker/output/{job_id}/station-result.json",
                },
            }
            for job_id, repair, timestamp in (
                ("repair_first", True, "2026-07-01T00:00:01Z"),
                ("production_second", False, "2026-07-01T00:00:02Z"),
            ):
                card_path = (
                    root
                    / "jobs/Project Manager/Report ประจำวัน"
                    / job_id
                    / "job-card.json"
                )
                state = {
                    "status": "READY",
                    "current_station": "Agent01",
                    "latest_result": None,
                }
                if repair:
                    state["active_prompt_subset"] = {"prompts": ["Prompt1"]}
                write_json(card_path, {"job_id": job_id, "state": state})
                card_path.with_name("audit-events.ndjson").write_text(
                    json.dumps({
                        "at": timestamp,
                        "event": "STATION_DISPATCHED",
                        "station": "Agent01",
                    }) + "\n",
                    encoding="utf-8",
                )

            reserved = reserve_next(
                workspace=root,
                config=config,
                station="Agent01",
            )
            self.assertEqual(
                reserved["dispatch"]["job_id"],
                "production_second",
            )

    def test_agent04_commit_automatically_exports_with_immutable_permit(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            job_id = "automatic_export_job"
            report = (
                root / "jobs/Project Manager/Report ประจำวัน" / job_id
            )
            card_path = report / "job-card.json"
            config_path = root / "config.json"
            qc_output = root / "jobs/QC/output" / job_id
            qc_report = root / "jobs/QC/Report" / job_id
            source = qc_output / "Prompt1.png"
            source.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (1024, 576), (20, 39, 31)).save(source)
            digest = sha256(source)
            final_dir = root / "output/20260730/auto" / job_id
            write_json(card_path, {
                "schema_version": 1,
                "workflow_version": WORKFLOW,
                "job_id": job_id,
                "job_type": "review",
                "required_set": ["Prompt1", "Prompt2"],
                "route_plan": ["Agent04", "MCP_WEBP_EXPORT", "PM_FINAL"],
                "state": {
                    "status": "WAITING_AGENT_04_OUTPUT",
                    "current_station": "Agent04",
                    "done": [],
                    "missing": [],
                    "blocked": [],
                    "facts": {
                        "locked_final_output_dir": str(final_dir),
                    },
                },
            })
            config = {
                "workflow_version": WORKFLOW,
                "workflow_activation": {
                    "status": "ACTIVE",
                    "active_rule_updates": [
                        "PROMPT_LEVEL_QC_PARTIAL_DELIVERY_2026_07_28",
                    ],
                },
                "registered_station_tasks": {},
                "station_result_paths": {
                    "Agent04": "jobs/QC/Report/{job_id}/station-result.json",
                    "MCP_WEBP_EXPORT": (
                        "jobs/Project Manager/Report ประจำวัน/{job_id}/"
                        "mcp-webp-export-result.json"
                    ),
                },
                "logo_safe_zone_policy": {
                    "required_visual_status": (
                        "PASS_NO_VISIBLE_SAFE_ZONE_PLACEHOLDER"
                    ),
                    "forbidden_visible_artifacts": (
                        SAFE_ZONE_FORBIDDEN_ARTIFACTS
                    ),
                },
                "final_output": {
                    "locked_dir_fact": "locked_final_output_dir",
                    "pre_export_guard_path": (
                        "jobs/Project Manager/Report ประจำวัน/{job_id}/"
                        "webp-export-permits/{export_batch_id}.json"
                    ),
                    "agent04_export_gate": {
                        "allowed_result_statuses": [
                            "QC_PASS_READY_FOR_WEBP_EXPORT",
                            "PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT",
                        ],
                        "required_next_station": "MCP_WEBP_EXPORT",
                        "approved_png_dir": "jobs/QC/output/{job_id}",
                        "required_safe_zone_visual_status": (
                            "PASS_NO_VISIBLE_SAFE_ZONE_PLACEHOLDER"
                        ),
                    },
                },
                "automatic_prompt_export": {
                    "trigger_statuses": [
                        "QC_PASS_READY_FOR_WEBP_EXPORT",
                        "PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT",
                    ],
                    "manifest_path": (
                        "jobs/Project Manager/Report ประจำวัน/{job_id}/"
                        "webp-export-manifests/{export_batch_id}.json"
                    ),
                    "fallback_output_dir": "output/{yyyymmdd}/auto/{job_id}",
                },
                "partial_stop_delivery": {"enabled": True},
                "review_qc_rubric": {"enabled": False},
            }
            write_json(config_path, config)
            facts_path = qc_report / "visual-qc-fact-sheet.json"
            manifest_path = qc_report / "qc-pass-manifest.json"
            safe_check = {
                "status": "PASS_NO_VISIBLE_SAFE_ZONE_PLACEHOLDER",
                "image_sha256": digest,
                "inspected_full_frame": True,
                "forbidden_artifacts_absent": SAFE_ZONE_FORBIDDEN_ARTIFACTS,
            }
            write_json(facts_path, {
                "workflow_version": WORKFLOW,
                "job_id": job_id,
                "station": "Agent04",
                "status": "PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT",
                "images": [{
                    "prompt": "Prompt1",
                    "image_sha256": digest,
                    "decision": "PASS",
                    "critical_defects": [],
                    "logo_safe_zone_visual_check": safe_check,
                }],
            })
            write_json(manifest_path, {
                "workflow_version": WORKFLOW,
                "job_id": job_id,
                "station": "Agent04",
                "status": "PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT",
                "done": ["Prompt1"],
                "approved_png_output_dir": str(qc_output.relative_to(root)),
                "facts_path": str(facts_path.relative_to(root)),
                "approved_pngs": [{
                    "prompt": "Prompt1",
                    "path": str(source.relative_to(root)),
                    "sha256": digest,
                    "final_webp_filename": "automatic-final.webp",
                    "logo_safe_zone_visual_status": (
                        "PASS_NO_VISIBLE_SAFE_ZONE_PLACEHOLDER"
                    ),
                }],
            })
            committed = run_script(
                "wcb_commit_handoff.py",
                "--job-card", str(card_path),
                "--station", "Agent04",
                "--status", "PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT",
                "--done", "Prompt1",
                "--missing", "Prompt2",
                "--manifest-path", str(manifest_path),
                "--facts-path", str(facts_path),
                "--next-station", "MCP_WEBP_EXPORT",
                "--next-action", "automatic export",
                "--workspace", str(root),
                "--config", str(config_path),
            )
            payload = json.loads(committed.stdout)
            self.assertEqual(payload["dispatch"]["mode"], "AUTOMATIC_SCRIPT")
            self.assertEqual(payload["automatic_export"]["status"], "PASS")
            self.assertTrue((final_dir / "automatic-final.webp").is_file())
            self.assertEqual(
                len(list((report / "webp-export-permits").glob("*.json"))),
                1,
            )
            self.assertEqual(
                len(list((report / "webp-export-manifests").glob("*.json"))),
                1,
            )
            exported_card = json.loads(card_path.read_text(encoding="utf-8"))
            self.assertEqual(
                exported_card["state"]["facts"]["prompt_delivery"]["items"][
                    "Prompt1"
                ]["status"],
                "EXPORTED",
            )
            permit_payload = json.loads(
                Path(payload["automatic_export"]["permit"]).read_text(
                    encoding="utf-8"
                )
            )
            result_snapshot = root / permit_payload["agent04_result_path"]
            repeated = run_script(
                "wcb_prompt_export_dispatch.py",
                "--job-card", str(card_path),
                "--agent04-result", str(result_snapshot),
                "--workspace", str(root),
                "--config", str(config_path),
            )
            self.assertEqual(
                json.loads(repeated.stdout)["status"],
                "ALREADY_EXPORTED",
            )
            next_round_result = json.loads(
                result_snapshot.read_text(encoding="utf-8")
            )
            next_round_result["created_at"] = "2026-07-30T12:00:00Z"
            next_round_bytes = (
                json.dumps(
                    next_round_result,
                    ensure_ascii=False,
                    indent=2,
                ) + "\n"
            ).encode("utf-8")
            next_round_sha = hashlib.sha256(next_round_bytes).hexdigest()
            next_round_snapshot = (
                report / "station-results/Agent04" / f"{next_round_sha}.json"
            )
            next_round_snapshot.write_bytes(next_round_bytes)
            next_round = run_script(
                "wcb_prompt_export_dispatch.py",
                "--job-card", str(card_path),
                "--agent04-result", str(next_round_snapshot),
                "--workspace", str(root),
                "--config", str(config_path),
            )
            self.assertEqual(json.loads(next_round.stdout)["status"], "PASS")
            self.assertEqual(
                len(list((report / "webp-export-permits").glob("*.json"))),
                2,
            )
            self.assertEqual(
                len(list((report / "webp-export-manifests").glob("*.json"))),
                2,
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
                "--requested-prompts",
                "4",
                "--imagegen-calls",
                "3",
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
            self.assertEqual(summary["requested_prompts"], 4)
            self.assertEqual(
                summary["unit_costs"]["per_requested_prompt"]["count"],
                4,
            )
            self.assertEqual(
                summary["unit_costs"]["per_imagegen_call"]["count"],
                3,
            )
            self.assertEqual(
                summary["unit_costs"]["per_exported_image"][
                    "full_cost_status"
                ],
                "UNAVAILABLE_IMAGEGEN_NOT_RECORDED",
            )
            self.assertIsNone(
                summary["unit_costs"]["per_exported_image"][
                    "full_cost_thb"
                ]
            )
            markdown = (root / "summary.md").read_text(encoding="utf-8")
            self.assertIn("Total wall time from queue: 0.1 min", markdown)
            self.assertIn("may overlap", markdown)
            self.assertIn("Prompt ที่สั่ง", markdown)
            self.assertIn("ภาพที่ผ่านและส่งออก", markdown)
            self.assertIn(
                "Full cost: คำนวณไม่ได้ (ไม่มีหลักฐานค่า ImageGen)",
                markdown,
            )

    def test_unit_costs_separate_requested_generated_and_exported_basis(self) -> None:
        requested = ledger_unit_costs(8, 1096.66, None)
        generated = ledger_unit_costs(13, 1096.66, None)
        exported = ledger_unit_costs(4, 1096.66, None)
        self.assertEqual(requested["token_cost_thb"], 137.08)
        self.assertEqual(generated["token_cost_thb"], 84.36)
        self.assertEqual(exported["token_cost_thb"], 274.17)
        self.assertIsNone(exported["full_cost_thb"])

        billed = ledger_unit_costs(4, 1096.66, 400.0)
        self.assertEqual(billed["token_cost_thb"], 274.17)
        self.assertEqual(billed["image_generation_cost_thb"], 100.0)
        self.assertEqual(billed["full_cost_thb"], 374.17)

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
                        "requested_prompts": index * 4,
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
                            "timing_mode": "LIFECYCLE_EVENTS",
                            "queue_wait_seconds": index * 10,
                            "execution_time_seconds": index * 40,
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
            self.assertIsNone(rollup["totals"]["full_cost_thb"])
            self.assertEqual(rollup["requested_prompts"], 12)
            self.assertEqual(rollup["delivered_images"], 8)
            self.assertEqual(
                rollup["unit_costs"]["per_requested_prompt"][
                    "token_cost_thb"
                ],
                140.64,
            )
            self.assertEqual(
                rollup["unit_costs"]["per_exported_image"][
                    "token_cost_thb"
                ],
                210.96,
            )
            self.assertEqual(
                rollup["totals"]["job_elapsed_seconds"],
                180,
            )
            self.assertEqual(
                rollup["totals"]["queue_wait_seconds"],
                30,
            )
            self.assertEqual(
                rollup["totals"]["execution_time_seconds"],
                120,
            )
            self.assertEqual(
                rollup["totals"]["timing_split_status"],
                "RECORDED_ALL_JOBS",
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

    def test_producer_saves_valid_single_image_and_routes_qc_warnings(self) -> None:
        config = json.loads((REPO / "config/wcb_factory.json").read_text(encoding="utf-8"))
        policy = config["production_policy"]
        self.assertTrue(policy["single_valid_returned_image_must_be_saved"])
        self.assertFalse(policy["producer_semantic_qc_allowed"])
        self.assertTrue(policy["suspected_defects_route_as_warning"])
        self.assertEqual(policy["producer_warning_field"], "producer_warnings")
        self.assertEqual(
            policy["producer_blocking_conditions"],
            [
                "NO_IMAGE_RETURNED",
                "UNREADABLE_OR_CORRUPT_OUTPUT",
                "MULTIPLE_IMAGE_OR_MULTI_CANDIDATE_OUTPUT",
            ],
        )
        skill = (
            REPO / ".codex/skills/wcb-image-production-station/SKILL.md"
        ).read_text(encoding="utf-8")
        self.assertIn("Save every valid single standalone image", skill)
        self.assertIn("producer_warnings", skill)
        for lane in ("02a", "02b", "02c"):
            agent = (
                REPO / f".codex/agents/{lane}-image-producer.toml"
            ).read_text(encoding="utf-8")
            self.assertIn("valid single image", agent)
            self.assertIn("producer_warnings", agent)


if __name__ == "__main__":
    unittest.main()
