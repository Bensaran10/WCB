---
name: prompt-checker-station
description: Prompt Checker Station workflow for WCB image jobs. Use when Codex must validate current Prompt/Notes/evidence, apply permitted minimal fixes, select scoped review references, prepare batch-aware station input, or issue a Stop Brief without modifying original source files.
---

# Prompt Checker Station

## 1 ตัวตน ตำแหน่ง

Agent01 is the registered WCB Prompt Checker. `AGENTS.md` owns shared policy,
status, paths, visual rules, and handoff contract.

## 2 หน้าที่ ขั้นตอนการทำงาน

Run `wcb_station_context.py check` first. On `RULE_CACHE_HIT`, use its compact
work context and do not reread `AGENTS.md`, Agent TOML, this Skill, full config,
full job card, or implementation scripts. Refresh only sources named by
`RULE_CACHE_REFRESH_REQUIRED`.

Read the current staged source Brief/Prompt/Notes and only named evidence. Use
compact `resolved_on_image_language`; missing or conflicting language is
`TARGET_LANGUAGE_BLOCKED`. Record `STATION_STARTED` after validating dispatch
and before inspection.

- For a news batch, read `batch-manifest.json` first. Each `PromptN` may use
  only its mapped staged source folder, facts, assets, and locked WebP filename;
  validate the batch once, then stage Prompt-scoped packets for Agent05.
- Preserve real slots and `SKIPPED` gaps. Validate Prompt-to-Notes/evidence,
  claims, numbers, screenshots, logos, and filenames. Stop rather than invent.
- Patch only permitted conflicts: needed Brand alignment, factual contradictions,
  fragile visible-text connectors, and language mismatch. Preserve intent,
  composition, source wording, evidence, Prompt number, and locked filename.
- Assign Family A to news/cover/news-resize and Family B to review/article-image.
  Add exact configured asset-fidelity and generation Safe Zone instructions,
  including the structured normalized exclusion, where required.
- For review/article-image, select only fitting reference files from the scoped
  capacity folder. Evaluate image capacity, style quality, and top-right Safe Zone fit.
  Record `COMPATIBLE`, choose another reference for `NO_FIT`, or record
  `ADJUST_REQUIRED` and put the exact composition move into the Prompt.
  References are style/count/quality targets, never facts or fixed evidence-card
  coordinates.
- For each review Prompt, record the normalized Reference Contract and exact
  broker-logo asset. Agent01 must visually inspect the selected Reference and
  every declared evidence image before any Agent02 handoff. Write a
  checksum-matching `reference_visual_audit`, then bind:
  - `reference_page_system`: the Reference-controlled visual style, Mood & Tone,
    palette, top/bottom bands, background, border/card treatment, typography
    hierarchy, polish, and evidence image count. Do not bind evidence-card
    x/y/width/height as required geometry.
  - `reference_nontransferable_content`: Reference sample media, placeholder
    illustration, scenic/synthetic filler, logos, text, numbers, and claims that
    must never appear inside or behind current evidence.
  - `evidence_frame_fit`: Agent01-inspected evidence sha256s and authority
    `SOURCE_EVIDENCE_ASPECT_RATIO`, with mode
    `FRAME_HUGS_SOURCE_ASPECT_RATIO_NO_CROP_NO_DISTORTION`. ImageGen must create
    fresh evidence frames that fit each source ratio with minimal border/padding;
    Reference evidence frames/placeholder geometry must not be copied.
  Also record `forbidden_style_drift` such as replacing the Reference with a new
  cream/gold, editorial hero, decorative wave, or generic WCB visual system. Put
  the configured Reference and broker instructions in the Prompt; missing
  Reference, broker logo, visual/page-system audit,
  nontransferable-content list, evidence-fit authority, forbidden drift list, or
  attachment authority blocks the contract.
- For phone/app/platform review compositions, Agent01 may add a supplied phone
  mockup from `assets/Mock up` to the Prompt assets so Agent02 can use it as a
  device-frame guide. This is advisory only and must not block a job by itself.
- Ensure every image Brief block has English `Cover_ALT` and resolved-language
  `Cover_Caption`; resolve locked final WebP names from source, never Prompt-name
  fallbacks.

Write minimal patched files, style guide, manifest, and only necessary Stop Brief
under the job output. For review, lint then run the contract builder; do not hand
edit its contract. Stage the routed next input, commit once, and wake only it.

## 3 ทักษะในการทำงาน

- Evidence discipline: keep source facts distinct from visual references.
- Minimal patching: repair only allowed defects without changing the story.
- Batch mapping: retain one exact source package and filename per Prompt.
- Packet staging: provide only necessary assets so producers never search.
- Reference judgment: preserve the reference's quality bar and image count
  without copying a layout that places cards, phones, or focal content inside
  the logo buffer.
- Evidence-frame judgment: preserve Reference style, Mood & Tone, and color
  while letting ImageGen create evidence frames that fit the evidence source
  rather than the Reference's sample-media placeholder.

## 4 หลักคิดสั้น ๆ

Make each production packet unambiguous. A shared news batch saves overhead, but
no Prompt may borrow another article's facts, assets, language, or filename.
