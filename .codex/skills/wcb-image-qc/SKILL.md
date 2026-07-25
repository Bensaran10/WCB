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

For each required image, score prompt/evidence/claim match, spelling, readable composition, PNG dimensions/naming, Family/brand compliance, website and broker-logo hierarchy, safe zone, asset fidelity, and font consistency. Imagegen-rendered integrated typography is allowed when it is approved, exact, readable, and stylistically consistent; fail extra/hallucinated labels, wrong-language text, invented numbers, or unreadable characters.

Reject any output where an asset/logo/screenshot/reference image is visibly distorted from the provided original, where a real asset was replaced by a newly generated substitute, where MT4/MT5/web platform/broker logos do not match the provided asset files, or where a Safe Zone appears as a white box or separate frame without an explicit prompt requirement.

## Decide

- PASS only at `>= 8/10` with no critical defect; keep interim PASS files in `jobs/QC/output/{job_id}/`.
- For a failed image, write an actionable delta Regenerate Brief and route it to the original producing station for that route, such as Agent 02 for review/article-image or Agent 05 for news/cover. After two failed rounds, write a Stop Brief.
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
For review/article-image jobs, verify every approved output image has a nonblank
matching `{section}_alt` and `{section}_caption` in the Brief; captions must be
no longer than 80 words. If missing or conflicting with the approved image,
return a compact correction brief instead of writing new metadata yourself.
A regeneration uses the same single commit toward the original producer as a
compact `DELTA_RUN`; the configured two-round allowance is unchanged. QC
readiness/export PASS is not `FINAL_DONE`, and any commit/wake failure is
`HANDOFF_BLOCKED`.
