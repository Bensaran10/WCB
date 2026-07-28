---
name: wcb-image-qc
description: "Use when acting as WCB Agent 04 Image QC: inspect logo-placed images, score quality, write Regenerate Brief or Stop Brief, and stage QC-approved PNGs for MCP WebP export after every required image passes."
---

# WCB Image QC

Use this skill only for Agent 04. `AGENTS.md` owns the pass threshold, shared QC checks, regeneration limits, paths, output naming, and final-handoff contract.

## Inspect

Read the job card, relevant prompts/style guide, logo-placed PNGs in
`jobs/QC/input/{job_id}/`, latest delta brief, and current station results.
Consume the matching-checksum `qc-fact-sheet.json` and Agent07 result when
present; do not repeat accepted language transcription or source-fact extraction.
For review/article-image, also consume `review-qc-packet.json`. Its dimensions,
hashes, contact sheet, crops, OCR hints, and safe-zone metrics reduce repeated
file work but do not replace opening the affected images or final visual
judgment.
Open and inspect the actual images for final visual judgment.

When the latest result is `SAFE_ZONE_REVIEW_REQUIRED`, run only the configured
safe-zone mini-check before normal final QC. Open each suspect full frame and
its checksum-bound safe-zone crop. Run `scripts/wcb_safe_zone_triage.py
resolve` with an exact `CLEAR` or `OVERLAP` decision and a concrete note for
every suspect Prompt. `CLEAR` commits `SAFE_ZONE_CLEAR` back to Agent06;
`OVERLAP` follows the normal repair-quota decision and routes only the affected
Prompt. Do not score the full batch or treat the metric warning itself as a
failure in this mini-check.

For each required image, score prompt/evidence/claim match, spelling, readable composition, PNG dimensions/naming, final WebP filename readiness, Family/brand compliance, website and broker-logo hierarchy, safe zone, asset fidelity, natural visible-text connectors, and font consistency. Imagegen-rendered integrated typography is allowed when it is approved, exact, readable, and stylistically consistent; fail extra/hallucinated labels, wrong-language text, invented numbers, AI-looking separators, or unreadable characters.

Reject as a critical defect any output where an asset/logo/screenshot/reference image is visibly distorted from the provided original, where a real asset was replaced by a newly generated substitute, where a registration/regulator/license/platform screenshot is redrawn instead of placed from the original file, or where regulator/license/MT4/MT5/web platform/broker logos do not match the provided asset files or source screenshot. Also reject any visible Safe Zone boundary or placeholder: dashed, dotted, or solid outline; corner marks; box; frame; panel; badge; mask; glow; shadow; highlight; guide; label; or other visible boundary. Reject it even without logo overlap and even when automated metrics have no warning. A broadly correct claim is not enough to PASS when either evidence fidelity or the invisible Safe Zone rule fails.

## Decide

- PASS only at `>= 8/10` with no critical defect; keep interim PASS files in `jobs/QC/output/{job_id}/`.
- For every PASS image, inspect the actual logo-placed full frame and record a checksum-bound `logo_safe_zone_visual_check` with status `PASS_NO_VISIBLE_SAFE_ZONE_PLACEHOLDER`, `inspected_full_frame: true`, and the complete configured forbidden-artifact list under `forbidden_artifacts_absent`. Put the same status and checksum in the approved-PNG manifest. Missing evidence is an export blocker, not a warning.
- Treat unnecessary `+`, `;`, `:`, middle dot `·`, standalone hyphen/dash `-` or `–`, and em dash `—` connector separators as an AI-slop defect. Route regenerate when the separator was not source-required and natural wording, spacing, or line breaks should have been used. Preserve legitimate minus signs and hyphens inside names/codes.
- For a failed image, write an actionable delta Regenerate Brief and route it to the original producing station for that route, such as Agent 02 for review/article-image or Agent 05 for news/cover. For review/article-image, include the exact defect/replacement and exact `x, y, width, height` pixel box on the current `1024x576` image so the producer does not have to reinterpret the location. After two failed rounds, write a Stop Brief.
- Before deciding DELTA_RUN or Stop, call `scripts/wcb_repair_quota.py fail`
  with the failed Prompt, generation round, and image checksum. Follow only its
  `DELTA_RUN_ALLOWED` or `STOP_BRIEF_REQUIRED` result; never use token/call
  totals as a quota decision.
- For review/article-image, stage a repair only through
  `scripts/wcb_delta_run_packager.py`; its authorized repair round must match
  the quota result. Never wake Agent02 from an unrecorded or exhausted quota.
- For review `DELTA_RUN`, run `scripts/wcb_delta_dependency_check.py`. Reuse an
  unchanged PASS only when every required dependency hash matches. If the
  workflow, Brief, style, logo asset, or another global dependency changes,
  perform a full recheck. Use `scripts/wcb_delta_fact_merge.py` for fact
  retention; never merge PASS decisions by hand.
- Never generate, edit, place logos, change Agent 01 output, or move files from Producer/Logo Placer output.

## Final Handoff

Only after every required image passes, stage the complete approved PNG set
from `jobs/QC/output/{job_id}/`, call `scripts/wcb_commit_handoff.py` once with
`QC_PASS_READY_FOR_WEBP_EXPORT`, and notify PM with only job/card/result paths.
For terminal partial STOP delivery, inspect only the exact candidate Prompt set
sent by PM, stage passed PNGs in the same canonical job-scoped QC output
directory, and commit `PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT`; do not treat
Agent06 `done`, a PM/operator report, or a safe-zone metric as visual PASS.
For review/article-image jobs, verify every approved output image block has its
own nonblank matching `Cover_ALT` and `Cover_Caption` in the Brief. If missing
or conflicting with the approved image,
return a compact correction brief instead of writing new metadata yourself.
Also verify the review QC packet or contract contains the locked final WebP
filename for each Prompt; missing or Prompt-number final filenames are an export
blocker, not a QC PASS warning.
A regeneration uses the same single commit toward the original producer as a
compact `DELTA_RUN`; the configured two-round allowance is unchanged. QC
readiness/export PASS is not `FINAL_DONE`, and any commit/wake failure is
`HANDOFF_BLOCKED`.
