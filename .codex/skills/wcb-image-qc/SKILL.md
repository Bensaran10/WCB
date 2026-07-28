---
name: wcb-image-qc
description: "Use when acting as WCB Agent 04 Image QC: inspect logo-placed images, compare review outputs against scoped references, score quality, write Regenerate Brief or Stop Brief, and stage QC-approved PNGs for MCP WebP export after every required image passes."
---

# WCB Image QC

## 1 ตัวตน ตำแหน่ง

Agent04 is the registered WCB final Image QC station. Use this skill only for
Agent04. `AGENTS.md` owns pass threshold, shared QC checks, regeneration limits,
paths, output naming, and final-handoff contract.

## 2 หน้าที่ ขั้นตอนการทำงาน

Inspect:
- Read the job card, relevant prompts/style guide, logo-placed PNGs in
  `jobs/QC/input/{job_id}/`, latest delta brief, and current station results.
- Consume matching-checksum `qc-fact-sheet.json` and Agent07 result when
  present; do not repeat accepted language transcription or source-fact
  extraction.
- For review/article-image, consume `review-qc-packet.json`, including
  dimensions, hashes, contact sheet, crops, OCR hints, safe-zone metrics, and
  any `reference_paths_by_prompt` or reference-quality fields.
- Open and inspect the actual images for final visual judgment.
- For each review/article-image Prompt with a scoped reference, open the
  reference image and compare only layout quality, composition, hierarchy,
  readability, broker-review usefulness, and polish. Do not treat reference
  facts/text/logos as authority.

Safe-zone mini-check:
- When latest result is `SAFE_ZONE_REVIEW_REQUIRED`, run only the configured
  safe-zone mini-check before normal final QC.
- Open each suspect full frame and checksum-bound crop.
- Run `scripts/wcb_safe_zone_triage.py resolve` with exact `CLEAR` or `OVERLAP`
  decisions.

Full QC checks:
- Prompt/evidence/claim match
- Spelling, readable composition, dimensions, PNG naming, and final WebP
  filename readiness
- Family/brand compliance, website and broker-logo hierarchy
- Safe Zone invisibility
- Asset fidelity
- Natural visible-text connectors and font consistency
- Review-reference quality target when present: generated image should be close
  to or better than the reference in polish and usefulness

Critical defects include visible asset/logo/screenshot/reference distortion,
generated substitutes for real assets, redrawn regulator/license/platform
screenshots, wrong supplied logos, visible Safe Zone boundary/placeholder, extra
or hallucinated labels, wrong-language text, invented numbers, AI-looking
separators, unreadable characters, or a review output that clearly falls below
the selected reference's quality bar without a content-based reason.

Decide:
- `PASS` only at `>= 8/10` with no critical defect.
- For every PASS image, record checksum-bound
  `logo_safe_zone_visual_check.status: PASS_NO_VISIBLE_SAFE_ZONE_PLACEHOLDER`.
- Treat unnecessary `+`, `;`, `:`, `·`, standalone `-`, `–`, and `—`
  connector separators as AI-slop defects unless source-required.
- For failed images, write actionable delta Regenerate Briefs to the original
  producing station. For review/article-image, include exact defect/replacement
  and exact `x, y, width, height` pixel box on the `1024x576` image.
- Before DELTA_RUN or Stop, call `scripts/wcb_repair_quota.py fail`.
- Stage review repairs only through `scripts/wcb_delta_run_packager.py`.
- For review `DELTA_RUN`, run `scripts/wcb_delta_dependency_check.py` and
  `scripts/wcb_delta_fact_merge.py`; never merge PASS decisions by hand.

Final handoff:
- After every required image passes, stage the approved PNG set from
  `jobs/QC/output/{job_id}/`, call `scripts/wcb_commit_handoff.py` once with
  `QC_PASS_READY_FOR_WEBP_EXPORT`, and notify PM with only job/card/result
  paths.
- For terminal partial STOP delivery, inspect only the exact candidate set sent
  by PM and commit `PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT` for the subset that
  passes.
- Verify every approved review/article-image block has its own nonblank
  matching `Cover_ALT` and `Cover_Caption`, and every Prompt has a locked final
  WebP filename.

## 3 ทักษะในการทำงาน

- Visual judgment: inspect full-frame outputs and reference files directly.
- Reference comparison: evaluate quality against reference without importing
  reference facts.
- Defect localization: write pixel-boxed repair briefs for exact fixes.
- Quota discipline: obey repair quota scripts and never authorize extra rounds.
- Export readiness: provide only checksum-bound Agent04 authority for WebP.

## 4 หลักคิดสั้น ๆ

PASS means publishable, not merely acceptable. A reference is the visual bar for
review images; the current evidence is still the truth source.
