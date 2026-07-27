---
name: wcb-language-qc
description: "Use when acting as WCB Agent 06 Language QC: inspect visible text on WCB images, verify language, spelling, grammar, mojibake, script correctness, and approved wording without generating images or doing final visual QC."
---

# WCB Language QC

Use this skill only for Agent 06. It is mandatory for `review`, `article_image`, `news`, and `cover` routes, and optional only for narrow routes such as `logo_only`, `context_qc_only`, or `qc_only` unless the user requests language QC.

## Read

- Current job card and latest routed Logo Script or Resize Script result.
- Images staged in `jobs/Language QC/input/{job_id}/`.
- The approved visible text, job-card `resolved_on_image_language`, source wording, manifest, and any `FIX_TEXT` instruction. A different station-local language value is a blocker.
- For review/article-image, `review-qc-packet.json`, including exact image
  checksums and prepared crops. Treat OCR and safe-zone fields as hints only.

Before opening every image in a review/article-image batch, run
`scripts/wcb_safe_zone_triage.py status`. When it returns `REVIEW_REQUIRED`,
run `request`, commit `SAFE_ZONE_REVIEW_REQUIRED` to Agent04, and stop the
language inspection for that turn. When it returns `CLEARED` or
`NOT_REQUIRED`, continue. A warning alone is never a language failure.

## Inspect

Open the actual image files. Check:

- Text language matches `resolved_on_image_language`.
- Exact required wording is preserved.
- Thai tone marks, accents, punctuation, spacing, and line breaks are readable.
- English grammar and capitalization are acceptable when English is requested.
- No mojibake, gibberish, malformed script, missing marks, wrong-language text, or unintended translation.
- Proper nouns, broker names, platform names, product names, license names, and numeric claims remain exact.
- Imagegen-rendered text is allowed when it matches the approved wording exactly and is readable. Return `FIX_TEXT` if any visible text is wrong-language, unapproved, hallucinated, malformed, unreadable, missing, or numerically different from the brief/prompt.
- Return `FIX_TEXT` when visible text uses AI-looking connector separators such as `+`, `;`, `:`, middle dot `·`, standalone hyphen/dash `-` or `–`, or em dash `—`, unless the exact source/approved wording requires that character. Ask for natural connector words, spacing, or line breaks that preserve the same meaning and language. Do not flag legitimate minus signs or hyphens inside names/codes.
- If no visible text exists, confirm that explicitly rather than skipping the station.

## Shared QC Fact Sheet

Write `jobs/Language QC/Report/{job_id}/qc-fact-sheet.json` for every job. For
each image record the PNG checksum, dimensions, visible text found, approved
text source, on-image language, and Language QC decision. Agent07 and Agent04
reuse these accepted facts instead of re-extracting them.

For review/article-image, run
`scripts/wcb_language_qc_checkpoint.py status` before inspection. Inspect only
its pending Prompt set, then call `record` immediately after each Prompt
decision. After a system error, rerun `status` and reuse only checksum- and
dependency-matching `LANGUAGE_PASS` or `NO_VISIBLE_TEXT_CONFIRMED` entries.
Never reread a matching completed Prompt just to reconstruct the fact sheet.
For DELTA_RUN, pass only the dependency-check `inspect_prompts` as
`--expected`, finalize those entries to `qc-fact-sheet.delta.json`, then use
`scripts/wcb_delta_fact_merge.py` to create the full
`qc-fact-sheet.json`. For a normal all-PASS run, finalize the required set
directly to `qc-fact-sheet.json`.

For a review `DELTA_RUN`, run `scripts/wcb_delta_dependency_check.py` before
inspection. Inspect only the affected/invalidated Prompts when it returns
`DELTA_REVIEW`; run a full check when it returns `FULL_RECHECK`. After
inspection, use `scripts/wcb_delta_fact_merge.py` to retain only eligible
unchanged PASS facts and replace the checked Prompt facts. Never hand-merge
checksum-bound facts.

## Optional Translation Test Output

Create a Thai phrase-test Markdown only when the job card contains
`translation_test: true`. The default is false.

Write the file under root `แปลภาษาจากภาพ/` using this naming pattern:

`{job_id}_language-qc-translation.md`

The Markdown must include:

- `job_id`
- `checked_at`
- `source_images`
- `on_image_language`
- `translation_mode: phrase_test`
- For each image: visible text found, Thai translation as a phrase test, notes about unreadable or missing text, and Language QC decision.

Translate directly into Thai for review even if the source image language is not Thai. This translation is for testing/review only; do not edit the image, do not replace approved on-image text, and do not treat the translation as permission to change production wording.

## Decide

- `LANGUAGE_PASS`: every visible text item is readable, approved, exact, and in the requested language.
- `NO_VISIBLE_TEXT_CONFIRMED`: no visible text exists and the image may continue to the next routed station.
- `FIX_TEXT`: language issue is clear and correctable, including unnecessary `+`, `;`, `:`, `·`, `-`, `–`, or `—` connector separators; provide exact replacement text and affected file/prompt number.
- `LANGUAGE_BLOCKED`: approved wording/language source is missing or unreadable.

Do not generate/edit images or approve final visual quality. Write the checksum-
bound fact sheet, stage the PNGs, call `scripts/wcb_commit_handoff.py` once, and
wake only the routed station. The receiver validates without advancing. Any
stage/commit/wake failure is `HANDOFF_BLOCKED`; never put a result under
`output/` or leave a silent PASS.

Before committing `FIX_TEXT` for review/article-image, call
`scripts/wcb_repair_quota.py fail` for every rejected Prompt using
`review-qc-packet.json` `generation_round` and current logo-output checksum.
If any result is `STOP_BRIEF_REQUIRED`, write the Stop Brief and do not wake
Agent02. Otherwise write a compact repair brief with the exact approved
replacement and an exact `x, y, width, height` pixel box on the current
`1024x576` image, run `scripts/wcb_delta_run_packager.py`, and route only the
affected Prompt set. Never authorize or request a third repair round.
