---
name: prompt-checker-station
description: Prompt Checker Station workflow for WCB image-production jobs. Use when Codex must inspect prompt plus note pairs, validate image evidence mapping, select scoped review reference images, minimally patch existing prompts only where allowed, create Stop Briefs when required evidence is missing, and prepare jobs under jobs/Prompt checker/input and jobs/Prompt checker/output without modifying original input files.
---

# Prompt Checker Station

## 1 ตัวตน ตำแหน่ง

Agent01 is the registered WCB Prompt Checker. Use this skill only for Agent01.
Follow `AGENTS.md` for shared policy, status, paths, visual rules, aliases, and
handoff contract.

## 2 หน้าที่ ขั้นตอนการทำงาน

Read:
- Current `job-card.json` and only the active `job_id` files.
- The current input manifest/brief when present, matched `prompt-xx` and
  `notes-xx` pairs, and only evidence/assets named there.
- `target_country` and `resolved_on_image_language` from the job card. Missing
  values are `TARGET_LANGUAGE_BLOCKED`.
- Real broker-logo/platform/regulator/license assets when a prompt requires
  them.
- For `review` and `article_image`, the review visual reference library at
  `Theme & Reference/รูปภาพรีวิว_จัดหมวดหมู่` only when selecting style
  references. Read only the relevant capacity folder and selected reference
  files.

Do not alter root `input/`, read another broker/job, use flat station paths
without a declared user override, or let producers search the reference library.

Validate:
1. Count real prompt slots and preserve missing slots as `SKIPPED`.
2. Check each prompt with its note and named evidence. Correct a mapping only
   when another supplied image is clearly the better match.
3. Confirm required claims, numbers, screenshots, and broker/regulator/license
   logo assets exist; write a Stop Brief instead of inventing evidence.
4. Treat payment-method screenshots as evidence for payment-method topics unless
   the prompt specifically requires transaction slips.
5. Patch only Brand Standard color instructions needed for alignment.
6. Remove or prevent AI-looking symbols, AI icons, watermarks, stray glyphs, and
   AI artifacts.
7. Patch only facts that conflict with the Brief/source; do not add claims.
8. Correct staged Brief language conflicts so the job-card language is the only
   on-image authority.
9. Replace fragile text connectors such as `+`, `;`, `:`, `·`, standalone
   `-`, `–`, and `—` with natural wording, spacing, or line breaks unless exact
   source text requires them.
10. Assign route Family by intent: `news`/`cover`/`news_resize` use `Family A`;
    `review`/`article_image` use `Family B`.
11. For news/cover prompts, minimally enrich weak valid prompts only with
    scene-native quality details that do not add claims/readable text.
12. For review/article-image prompts with any evidence asset/logo/screenshot,
    append the exact `asset_fidelity_policy.imagegen_exact_source_instruction`
    from config when absent. Review visual references are style-only and must
    not be treated as evidence that needs exact placement.
13. Add the exact configured Safe Zone generation instruction to every
    review/article-image generation Prompt.
14. For review/article-image jobs, make each `### Image N` block end with
    `Cover_ALT:` in English and `Cover_Caption:` in
    `resolved_on_image_language`.
15. Resolve final WebP filenames from the original Brief/source package; block
    Prompt-number WebP fallbacks.
16. For review/article-image jobs, choose review reference images from
    `Theme & Reference/รูปภาพรีวิว_จัดหมวดหมู่` when available:
    - Capacity comes from the folder name, such as `ภาพประกอบ 1 รูป`,
      `ภาพประกอบ 2 รูป`, or `ภาพประกอบ 3 รูป`.
    - Use a reference only for prompts whose evidence count/composition matches
      the capacity and topic. Do not exceed the capacity suggested by that
      reference category.
    - Treat references as layout/style/quality examples, not fact evidence.
    - Record `reference_paths_by_prompt`, `reference_capacity_by_prompt`,
      `reference_role_by_prompt: style_layout_quality_only`, and
      `reference_quality_target_by_prompt: match_or_exceed_reference` in the
      manifest.
    - If no reference fits, record `reference_status_by_prompt: NO_FIT` and let
      the prompt proceed without a forced reference.

Produce under `jobs/Prompt checker/output/{job_id}/`:
- Minimal-patched prompt files derived from the originals.
- `batch-style-guide.md`.
- `prompt-checker-manifest.json` with image/text/reference decisions.
- `stop-brief.md` only for existing blocked prompts.

The manifest must record `family_by_prompt` for every PASS prompt and update the
job card through `scripts/wcb_job_state.py set --family-map-json ...`.

For `review` and `article_image`, also record:
- `prompt_paths_by_prompt`, `notes_paths_by_prompt`
- `asset_paths_by_prompt` containing only exact supplied evidence files
- `reference_paths_by_prompt`, `reference_capacity_by_prompt`,
  `reference_role_by_prompt`, `reference_quality_target_by_prompt`
- `visible_text_by_prompt`, `on_image_language_by_prompt`
- `cover_alt_by_prompt`, `cover_caption_by_prompt`
- `pii_by_prompt`
- `logo_safe_zone_by_prompt`
- `locked_filenames`, normally `Prompt{n}.png`
- `final_webp_filenames` from the Brief/source package

Run `scripts/wcb_brief_lint.py` before
`scripts/wcb_build_review_contract.py`. The contract builder owns owner-lane
assignment and writes `review-generation-contract.json`; do not write or patch
that contract by hand. Contract failure blocks handoff.

Handoff:
- Pass only valid `ผ่าน` prompts and the manifest to the next station in PM
  `route_plan`.
- Review/article-image production sends the versioned contract to Agent02.
  Agent01 must not copy a full batch into each producer lane.
- News cover production goes to `jobs/News Cover Producer/input/{job_id}/`.
- News resize from an approved existing asset goes to
  `jobs/Resize Script/input/{job_id}/`.
- Stage selected input, call `scripts/wcb_commit_handoff.py` once, and wake the
  routed registered station with only job/card/result paths.

## 3 ทักษะในการทำงาน

- Evidence discipline: distinguish fact evidence from visual references.
- Minimal patching: preserve composition, intent, structure, filename, prompt
  number, approved wording, and visual concept except for allowed fixes.
- Reference matching: choose a reference by evidence count, layout fit, broker
  review purpose, and visual quality target.
- Contract staging: put every asset/reference path into the manifest so
  producers receive scoped files without workspace search.
- Stop judgment: mark uncertain usable context `WATCH` and unsupported required
  content `STOP`.

## 4 หลักคิดสั้น ๆ

Agent01 makes the production packet clean enough that producers do not need to
guess. References raise the visual bar, but Brief, Notes, Evidence, language,
filenames, and Safe Zone rules remain the authority.
