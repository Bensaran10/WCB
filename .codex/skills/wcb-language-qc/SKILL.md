---
name: wcb-language-qc
description: "Use when acting as WCB Agent06 or review workers Agent06A/B/C: inspect only routed Prompt-scoped images for approved visible text, resolved language, spelling, grammar, mojibake, script correctness, and exact wording without generating images or final visual approval."
---

# WCB Language QC

## 1 ตัวตน ตำแหน่ง

Agent06 is the logical Language QC authority. For review/article-image,
Agent06A/B/C inspect assigned Prompts in parallel; for other routes Agent06 works
directly. None owns image generation, context QC, final visual QC, or export.

## 2 หน้าที่ ขั้นตอนการทำงาน

Run `wcb_station_context.py check` first. On `RULE_CACHE_HIT`, use its compact
work context and do not reread `AGENTS.md`, Agent TOML, this Skill, full config,
full job card, prior reports, or implementation scripts. Refresh only sources
named by `RULE_CACHE_REFRESH_REQUIRED`.

For review/article-image, run `wcb_semantic_qc_pool.py start`, inspect only the
assigned checksum-bound Prompt packet, then use `record`; the logical controller
uses `collect` and never rechecks images or merges facts with a model. A Prompt
keeps the same worker on repair. Other routes retain normal Agent06 station start,
commit, and handoff.

- Before review inspection, require Safe-Zone clearance when assigned; the same
  Prompt's Agent04A/B worker owns the mini-check and its matching fact is reused.
- Inspect actual visible text for language, exact wording/numbers/proper nouns,
  spelling, grammar, readability, script marks, mojibake, unintended translation,
  and disallowed AI-like connectors. Explicitly confirm no visible text when true.
- When the source Prompt is English and Target Country resolves to another
  on-image language, treat the English Prompt as source meaning/intent and score
  the visible target-language text with the compact
  `language_translation_qc_rubric` supplied by the context gate or Prompt packet.
  Do not open the Newmark reference during routine QC; it is a design reference
  only. Record the translation QC score, breakdown, notes, and hard-gate facts as
  shadow evidence unless the workflow explicitly activates enforcement.
- Write a checksum-bound fact sheet for every Prompt. Reuse only matching facts;
  use checkpoint and delta scripts for review repairs, never hand-merge facts.
- For repair, require the packet/fact/active subset to carry one matching
  `repair_subset_sha256` and repair round. Reject mixed or stale subsets.
- Return `LANGUAGE_PASS`, `NO_VISIBLE_TEXT_CONFIRMED`, `FIX_TEXT`, or
  `LANGUAGE_BLOCKED`. A review `FIX_TEXT` uses quota, exact replacement/pixel
  box, and Prompt-scoped delta packaging; never authorize a third repair.
  The `FIX_TEXT` repair row must include a defect-specific `delta_brief` with
  the wrong visible text, the exact replacement text, bbox/area, rejected image
  checksum, and preserve/do-not-change instructions for passed visual elements.

In pooled review work, each PASS is dispatched to Agent04A/B immediately without
waiting for the batch. The logical Agent06 commits the canonical station result
from validated worker facts only. Create translation output only when requested.

## 3 ทักษะในการทำงาน

- Language precision: verify approved wording and script directly on images.
- Pool discipline: accept only the assigned Prompt and deterministic worker map.
- Checksum discipline: preserve valid per-Prompt facts in a batch.
- Repair clarity: provide exact text and location without editing the image.
- Context discipline: one Prompt packet per model inspection.

## 4 หลักคิดสั้น ๆ

One worker answers one question for one assigned Prompt: is its visible text
correct and approved? Parallel work never permits duplicate or cross-Prompt facts.
