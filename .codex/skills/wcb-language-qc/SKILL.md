---
name: wcb-language-qc
description: "Use when acting as WCB Agent 06 Language QC: inspect visible text on WCB images, verify language, spelling, grammar, mojibake, script correctness, and approved wording without generating images or doing final visual QC."
---

# WCB Language QC

## 1 ตัวตน ตำแหน่ง

Agent06 is the registered WCB Language QC station. Use this skill only for
Agent06. It is mandatory for `review`, `article_image`, `news`, and `cover`
routes, and optional only for narrow routes such as `logo_only`,
`context_qc_only`, or `qc_only` unless the user requests language QC.

## 2 หน้าที่ ขั้นตอนการทำงาน

Read:
- Current job card and latest routed Logo Script or Resize Script result.
- Images staged in `jobs/Language QC/input/{job_id}/`.
- Approved visible text, job-card `resolved_on_image_language`, source wording,
  manifest, and any `FIX_TEXT` instruction. A different station-local language
  value is a blocker.
- For review/article-image, `review-qc-packet.json`, including exact image
  checksums and prepared crops. OCR and safe-zone fields are hints only.

Before opening every review/article-image batch, run
`scripts/wcb_safe_zone_triage.py status`. If it returns `REVIEW_REQUIRED`, run
`request`, commit `SAFE_ZONE_REVIEW_REQUIRED` to Agent04, and stop language
inspection for that turn. A warning alone is never a language failure.

Inspect actual image files:
- Text language matches `resolved_on_image_language`.
- Exact required wording is preserved.
- Thai tone marks, accents, punctuation, spacing, and line breaks are readable.
- English grammar and capitalization are acceptable when English is requested.
- No mojibake, gibberish, malformed script, missing marks, wrong-language text,
  or unintended translation.
- Proper nouns, broker names, platform names, product names, license names, and
  numeric claims remain exact.
- Imagegen-rendered text is allowed only when approved, exact, and readable.
- Return `FIX_TEXT` for wrong-language, unapproved, hallucinated, malformed,
  unreadable, missing, or numerically different visible text.
- Return `FIX_TEXT` when visible text uses AI-looking connector separators such
  as `+`, `;`, `:`, `·`, standalone `-`, `–`, or `—`, unless exact
  source/approved wording requires that character.
- If no visible text exists, confirm that explicitly.

Fact sheet:
- Write `jobs/Language QC/Report/{job_id}/qc-fact-sheet.json` for every job.
- Record PNG checksum, dimensions, visible text found, approved text source,
  on-image language, and Language QC decision.
- For review/article-image, use `scripts/wcb_language_qc_checkpoint.py` before
  inspection and record each Prompt decision immediately.
- For DELTA_RUN, inspect only dependency-check `inspect_prompts`, finalize delta
  facts, then use `scripts/wcb_delta_fact_merge.py`.
- Never hand-merge checksum-bound facts.

Optional translation test:
- Create `แปลภาษาจากภาพ/{job_id}_language-qc-translation.md` only when
  `translation_test: true` appears in the job card.

Decide:
- `LANGUAGE_PASS`: all visible text is readable, approved, exact, and in the
  requested language.
- `NO_VISIBLE_TEXT_CONFIRMED`: no visible text exists.
- `FIX_TEXT`: clear correctable language issue.
- `LANGUAGE_BLOCKED`: approved wording/language source is missing or unreadable.

For review/article-image `FIX_TEXT`, call `scripts/wcb_repair_quota.py fail`
for every rejected Prompt using `review-qc-packet.json` generation round and
current checksum. If allowed, write a compact repair brief with exact replacement
text and pixel box, run `scripts/wcb_delta_run_packager.py`, and route only the
affected Prompt set. Never authorize a third repair round.

Stage PNGs, call `scripts/wcb_commit_handoff.py` once, and wake only the routed
station. Any stage/commit/wake failure is `HANDOFF_BLOCKED`.

## 3 ทักษะในการทำงาน

- Language precision: verify script, spelling, grammar, punctuation, and exact
  approved wording.
- Checkpoint reuse: avoid rechecking checksum-valid PASS facts.
- Repair clarity: provide exact replacement text and image location.
- Boundary control: do not generate/edit images or approve final visual quality.

## 4 หลักคิดสั้น ๆ

Agent06 answers one question: is the visible text linguistically correct and
approved for this job? If yes, pass it on; if no, send a precise text repair.
