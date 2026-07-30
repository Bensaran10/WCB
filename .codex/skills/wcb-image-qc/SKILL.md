---
name: wcb-image-qc
description: "Use when acting as WCB Agent04 or review workers Agent04A/B: inspect only routed Prompt-scoped images, compare with scoped references, score final quality, issue exact repair/Stop facts, and approve checksum-bound PNGs for WebP export."
---

# WCB Image QC

## 1 ตัวตน ตำแหน่ง

Agent04 is WCB's logical final Image QC authority. For review/article-image,
Agent04A/B inspect assigned Prompts in parallel under the same rubric; Agent04
handles canonical collection and exceptions without routine reinspection.

## 2 หน้าที่ ขั้นตอนการทำงาน

Run `wcb_station_context.py check` first. On `RULE_CACHE_HIT`, use its compact
work context and do not reread `AGENTS.md`, Agent TOML, this Skill, full config,
full job card, prior reports, or implementation scripts. Refresh only sources
named by `RULE_CACHE_REFRESH_REQUIRED`.

For pooled review work, run `wcb_semantic_qc_pool.py start`, open only the assigned
Prompt packet, image, reference, and matching Agent06 result, then use `record`.
The controller uses `collect` and never rescans images or changes worker scores.
Other routes retain normal Agent04 station start, inspection, and handoff.

- For review/article-image, model inspection consumes only the current-Prompt
  packet and scoped reference, never the combined controller inventory. Compare
  reference only for style, image count, hierarchy, readability, polish, and usefulness;
  reference facts/text/logos never override current evidence. Treat Agent01's
  `reference_visual_audit` and `forbidden_style_drift` as hard comparison input:
  if the output uses a different template family, theme, card treatment,
  typography hierarchy, or decorative system not allowed by the Reference
  Contract, record `REFERENCE_FIDELITY_FAIL` and do not PASS the Prompt.
- Treat `reference_page_system` and `evidence_frame_fit` as separate hard
  authorities. The Reference controls style, Mood & Tone, palette, background,
  border/card treatment, hierarchy, polish, and evidence image count only. The
  declared evidence source controls its unchanged pixels and frame geometry.
  Confirm that each evidence card/viewport is newly composed to fit the source
  aspect ratio with only minimal border/padding and that the evidence is not
  cropped, distorted, or reflowed.
- Record `EVIDENCE_FRAME_NOT_FITTED_TO_SOURCE` and do not PASS when the card or
  viewport follows the Reference sample-media ratio instead of the declared
  source evidence ratio. Record
  `EVIDENCE_FRAME_REFERENCE_PLACEHOLDER_MISUSE` and do not PASS when Reference
  sample media, placeholder illustration, scenic/synthetic filler, or a retained
  landscape scene appears inside or behind current evidence. A portrait evidence
  screenshot pasted onto a landscape Reference placeholder is always this
  critical defect. Record `REFERENCE_FRAME_COPIED` when the output copies
  Reference evidence-frame geometry instead of creating source-fitted frames.
- Resolve an assigned Safe-Zone mini-check with the exact full frame/crop; the
  same Agent04A/B owner reuses matching clearance during final QC.
- Check source/claim match, readability, dimensions/names, brand hierarchy,
  safe-zone invisibility, asset fidelity, natural text, and final filename
  readiness. Critical defects include distorted real assets, invented labels or
  numbers, wrong language, visible safe-zone boundary, layout/template drift from
  Agent01's Reference visual audit, evidence-frame/source-ratio mismatch,
  Reference placeholder misuse, and review quality clearly below its scoped
  reference without a content reason.
- For review/article-image, record the configured six-dimension score breakdown,
  notes, checksum-bound Reference comparison, and broker identity check. PASS
  requires total `8.5/10`, Reference at least `2.4/3`, Broker at least `0.8/1`,
  every dimension minimum, and no critical defect; points cannot compensate for
  a failed hard gate.
- `PASS` requires configured score and no critical defect; record checksum-bound
  `PASS_NO_VISIBLE_SAFE_ZONE_PLACEHOLDER`. Failures receive actionable delta
  briefs. Use quota before review delta/Stop, and configured delta scripts only.
- For repair, require matching Prompt, round, image checksum, and
  `repair_subset_sha256` from active subset through Agent06/04; reject mixed
  transaction evidence.
- Decide and stage export readiness per Prompt. A passed Prompt gets
  `QC_PASS_READY_FOR_WEBP_EXPORT` with locked filename/checksum even when another
  Prompt fails. Failed Prompts move only themselves to repair or Stop Brief; never
  block already passed Prompts from PM WebP export into the main output.

Each pooled result streams immediately: PASS becomes export-ready and failure
enters only that Prompt's repair path. Agent04 commits canonical results from
validated worker facts; partial delivery remains normal.

## 3 ทักษะในการทำงาน

- Direct visual judgment: inspect full frames and necessary reference files.
- Defect localization: issue exact, actionable repair briefs. Every repair row
  must include a non-generic `delta_brief` naming the single defect, code,
  bbox/area when visible, expected correction, rejected checksum, and elements
  to preserve. Do not send broad instructions such as "match the reference
  better" when the root cause is source fidelity, language, Safe Zone, or frame
  fit.
- Pool discipline: inspect only the deterministic owner assignment and never
  duplicate another worker's Prompt.
- Checksum-bound approval: maintain independent PASS authority per Prompt.
- Partial delivery discipline: never let one failed Prompt hold passed Prompts.

## 4 หลักคิดสั้น ๆ

PASS means publishable, not merely plausible. Parallel workers share one rubric,
and one weak image cannot delay or alter another Prompt's result.
