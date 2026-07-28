---
name: prompt-checker-station
description: Prompt Checker Station workflow for WCB image-production jobs. Use when Codex must inspect prompt plus note pairs, validate image evidence mapping, minimally patch existing prompts only where allowed, create Stop Briefs when required evidence is missing, and prepare jobs under jobs/Prompt checker/input and jobs/Prompt checker/output without modifying original input files.
---

# Prompt Checker Station

Use this skill only for Agent 01. Follow `AGENTS.md` for shared policy, status, paths, visual rules, aliases, and handoff contract.

## Read

- Current `job-card.json` and only the active `job_id` files.
- The current input manifest/brief when present, matched `prompt-xx` and `notes-xx` pairs, and only evidence/assets named there.
- `target_country` and `resolved_on_image_language` from the job card. If either is missing, stop as `TARGET_LANGUAGE_BLOCKED`; do not derive a second language value inside the station.
- The real broker-logo/platform/regulator/license asset from the input package, source screenshots, `assets/Brokers logo/`, `assets/Brokerlogo/`, or `assets/logoplaform/` when a prompt requires broker, regulator, website, MT4, or MT5 logos.

Do not alter root `input/`, read another broker/job, or use a flat station path without the declared user override.

## Validate

1. Count real prompt slots and preserve missing slots as `SKIPPED`.
2. Check each prompt with its note and named evidence. Correct a mapping only when another supplied image is clearly the better match.
3. Confirm that each required claim, number, screenshot, and broker/regulator/license logo asset exists. If not, write a Stop Brief; do not invent evidence or redraw logos.
4. Treat payment-method screenshots as evidence for payment-method topics unless the prompt specifically requires transaction slips.
5. Check WCB Brand Standard colors and palette hierarchy. Patch only the color instructions needed to align with the Brand Standard.
6. Check for AI-looking symbols, AI icons, watermarks, stray glyphs, or instructions that would add AI artifacts. Patch only to remove or prevent those symbols/artifacts.
7. Check that all facts, numbers, dates, names, tickers, and claims match the Brief/source. Patch only facts that conflict with the Brief; do not add new claims.
8. Check visible text fidelity against `resolved_on_image_language`. Correct a conflicting `Target Language` field in the staged Brief before production; do not retain two language authorities.
9. For visible text, replace AI-fragile connector separators such as `+`, `;`, `:`, middle dot `·`, standalone hyphen/dash `-` or `–`, and em dash `—` with natural wording, spacing, or line breaks that preserve the same meaning. Do not drop the connected idea; add only the minimal connector words needed for the source language and context. Keep any listed character only when the exact source requires it; preserve legitimate minus signs and hyphens inside names or codes.
10. Assign prompt Family by route intent, not by script convenience:
    - `news`, `cover`, and `news_resize` cover routes use `Family A`.
    - `review` and `article_image` routes use `Family B`.
    - If a script/config rejects the correct Family, treat it as a script/config mismatch and stop for repair; do not silently downgrade a news cover to `Family B`.
11. For `news`/`cover` prompts, minimally enrich weak but valid prompts when it improves cover quality without changing the story: strengthen light direction, color atmosphere, foreground/background depth, lived-in scene details, and mood-specific props. These additions must remain secondary to the news hero, must not add claims/numbers/readable text, and must not change the approved metaphor, subject, layout, or visible text. Prefer concrete, scene-native details such as desk texture, keyboard, mouse, coffee steam, blurred notes, cables, pens, dust motes, rim light, shadow depth, reflections, and negative space when they fit the prompt.
12. When a review/article-image Prompt uses any asset/logo/screenshot/reference image, append the exact `asset_fidelity_policy.imagegen_exact_source_instruction` from config if it is absent. Do not paraphrase it. Record every required file in `asset_paths_by_prompt`; ImageGen must receive those exact files.
13. Safe zone: for every review/article-image Prompt, put the exact configured `logo_safe_zone_policy.exact_generation_instruction` inside the actual generation Prompt and repeat the concrete prohibition in its `[DO NOT]` section when that section exists. Do not leave the rule only in a manifest, contract, note, or lane packet. The Safe Zone must be visually indistinguishable from the continuing background/color/texture; any visible dashed, dotted, or solid outline, corner mark, box, frame, panel, badge, mask, glow, shadow, highlight, placeholder, guide, label, or boundary is forbidden.
14. For review/article-image jobs, make each `### Image N` block end with its own `Cover_ALT:` in English and `Cover_Caption:` in `resolved_on_image_language`. Both must describe only that image. Do not create a package-wide summary pair.
15. For review/article-image jobs, resolve the final WebP filename for each PASS Prompt from the original Brief/source package. Record it separately from the intermediate PNG filename. If the Brief/source does not provide a final `.webp` filename for a Prompt, block instead of using `Prompt1.webp`, `Prompt2.webp`, or another Prompt-number fallback.

## Produce

Write the following under `jobs/Prompt checker/output/{job_id}/`:

- Minimal-patched prompt files derived from the original prompt. Do not rewrite the prompt from scratch. Preserve composition, intent, structure, filename, prompt number, approved wording, and visual concept except for allowed fixes: Brand Standard colors, AI-symbol/artifact prevention, Brief/data alignment, and exact visible text fidelity.
- `batch-style-guide.md` for shared batch styling and one compact `prompt-checker-manifest.json` containing the image/text decisions.
- `stop-brief.md` only for an existing blocked prompt.

The manifest must record `family_by_prompt` for every PASS prompt. Update the
job card through `scripts/wcb_job_state.py set --family-map-json ...`; the Logo
Script must never infer Family by searching prompts across jobs.

For `review` and `article_image`, the manifest must also record these maps for
every PASS Prompt:

- `prompt_paths_by_prompt` and `notes_paths_by_prompt`
- `asset_paths_by_prompt` containing only exact supplied files
- `visible_text_by_prompt` and `on_image_language_by_prompt`
- `cover_alt_by_prompt` and `cover_caption_by_prompt`
- `pii_by_prompt` with any PII/sensitive identifier observation. For broker-review evidence, record unredacted supplied assets as `WATCH_ONLY`; do not block or modify/crop/redact unless the user explicitly asks for that job.
- `logo_safe_zone_by_prompt`
- `locked_filenames` for intermediate PNG generation, normally `Prompt{n}.png`
- `final_webp_filenames` from the Brief/source package; Prompt-number WebP fallbacks are forbidden

Then run `scripts/wcb_build_review_contract.py`. The script owns owner-lane
assignment and writes `review-generation-contract.json`; do not write or patch
that contract by hand. A missing file, ambiguous asset, checksum failure, or
missing exact Safe Zone instruction in either the Prompt or manifest is a
contract failure and blocks handoff. News/cover jobs do not use this review
contract and keep their existing packet. Run `scripts/wcb_brief_lint.py` on the
staged Brief before the contract builder; any lint failure blocks handoff.

Clean visible text only against the original/Brief: fix misspellings, malformed punctuation, unsafe separators, AI-fragile separators, and script/language mismatches while preserving paths/brands/codes and required claims. For connector use of `+`, `;`, `:`, `·`, `-`, `–`, and `—`, rewrite only the visible text fragment into natural connector wording, spacing, or line breaks that keep the same meaning and add no new claim; keep a character only when source-required. Keep shared rules out of individual prompts, except required Family B `Background color ratio`, Brand Standard color corrections, AI-symbol/artifact prevention, and image-specific risks.

For news/cover jobs, preserve `Family A` in the manifest and job card. Do not add review-only Family B layout instructions, logo clear-space rules, or card-template constraints unless the original prompt/Brief already asks for them. News/cover routes do not receive the WCB website logo.

For multi-image review/article-image jobs, place one nonblank Cover pair inside
every image block and ensure the last image's pair is the final two nonblank
lines of the Brief. Preserve the pairs through handoff.

Forbidden in Agent 01 output:
- Do not create a newly authored prompt when an original prompt exists.
- Do not change the user's composition idea, visual metaphor, headline angle, or image count.
- Do not localize visible text beyond the required conversion to
  `resolved_on_image_language`, or shorten, expand, embellish, or change its
  meaning.
- Do not add facts, numbers, dates, source claims, broker claims, or decorative copy.
- Do not fix visual quality by inventing a new layout; leave visual execution to the producer and QC stations.
- Do not remove useful story props from news prompts merely because they are atmospheric; keep them secondary and unreadable unless Brief evidence supports visible text.
- Do not invent final filenames or use Prompt-number WebP filenames when the Brief/source package should provide publish filenames.

## Handoff

Pass only valid `ผ่าน` prompts and the manifest to the next station declared in PM `route_plan`.

- Review/article-image production sends the versioned contract to Agent02.
  Agent02's deterministic controller creates the lane-scoped packets; Agent01
  must not copy a full batch into each producer lane.
- News cover production goes to `jobs/News Cover Producer/input/{job_id}/` and Agent 05.
- News resize from an approved existing asset goes to `jobs/Resize Script/input/{job_id}/` and `RESIZE_SCRIPT`.
- Language-only or context-only jobs should receive only the files those stations need.

For `review` and `article_image`, narrow handoff packets by active Prompt: pass only that Prompt, paired notes, named assets, approved facts/brief material, and matching latest result. For `news`/`cover`, keep the existing full station packet for the single cover prompt, including prompt, notes, Brief with final `Cover_ALT`/`Cover_Caption`, manifest, style guide, and relevant assets/README.

Stage the selected input, then call `scripts/wcb_commit_handoff.py` once and wake
the routed registered station with only job/card/result paths. The receiver
validates without writing state. Mark uncertain usable context `WATCH` and
unsupported required content `STOP`; any stage/commit/wake failure is
`HANDOFF_BLOCKED`.
