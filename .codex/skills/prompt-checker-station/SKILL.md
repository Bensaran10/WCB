---
name: prompt-checker-station
description: Prompt Checker Station workflow for WCB image jobs. Use when Codex must validate current Prompt/Notes/evidence, apply permitted minimal fixes, select scoped review references, prepare batch-aware station input, or issue a Stop Brief without modifying original source files.
---

# Prompt Checker Station

## 1 ตัวตน ตำแหน่ง

Agent01 is the registered WCB Prompt Checker. `AGENTS.md` owns shared policy,
status, paths, visual rules, and handoff contract.

## 2 หน้าที่ ขั้นตอนการทำงาน

Read the active job card, current source Brief/Prompt/Notes, and only named
evidence. Use job-card `resolved_on_image_language`; missing or conflicting
language is `TARGET_LANGUAGE_BLOCKED`.

- For a news batch, read `batch-manifest.json` first. Each `PromptN` may use
  only its mapped staged source folder, facts, assets, and locked WebP filename;
  validate the batch once, then stage Prompt-scoped packets for Agent05.
- Preserve real slots and `SKIPPED` gaps. Validate Prompt-to-Notes/evidence,
  claims, numbers, screenshots, logos, and filenames. Stop rather than invent.
- Patch only permitted conflicts: needed Brand alignment, factual contradictions,
  fragile visible-text connectors, and language mismatch. Preserve intent,
  composition, source wording, evidence, Prompt number, and locked filename.
- Assign Family A to news/cover/news-resize and Family B to review/article-image.
  Add exact configured asset-fidelity and Safe Zone instructions where required.
- For review/article-image, select only fitting reference files from the scoped
  capacity folder. References are style/layout/quality targets, never facts;
  record path, capacity, role, quality target, or explicit `NO_FIT`.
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

## 4 หลักคิดสั้น ๆ

Make each production packet unambiguous. A shared news batch saves overhead, but
no Prompt may borrow another article's facts, assets, language, or filename.
