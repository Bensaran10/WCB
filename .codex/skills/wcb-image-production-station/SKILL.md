---
name: wcb-image-production-station
description: "Use when running or coordinating WCB Agent 02 image production under the latest PNG-only workflow: PASS prompts only, 3 Image Producers, imagegen/tool only, scoped review references, 1 prompt = 1 PNG, Prompt{number}.png naming, resize before logo, no candidate-* names, no WCB website logo, and no reports/manifests/metadata in output."
---

# WCB Image Production Station

## 1 ตัวตน ตำแหน่ง

Agent02 is the registered WCB review/article-image production controller.
Agent02A, Agent02B, and Agent02C are the only registered producer lanes. Use this
skill only for Agent02 and those three producer threads. `AGENTS.md` owns shared
workflow, visual policy, output rules, and handoff requirements.

## 2 หน้าที่ ขั้นตอนการทำงาน

Controller:
1. Read the current job card and versioned
   `review-generation-contract.json`.
2. Run `scripts/wcb_review_controller.py prepare`; do not reassign owners by
   hand.
3. Write one exact packet under
   `jobs/Image Producer/input/{job_id}/lanes/{Agent02A|Agent02B|Agent02C}/`
   and one controller manifest outside the PNG output folder.
4. Dispatch each non-empty registered lane once with only its packet path.
5. Wait for terminal lane events without polling, then collect once.
6. Use deterministic scripts for assignment, staging, inventory,
   generation-accounting validation, preflight, Resize, Logo, and QC-packet
   preparation. Agent02 uses judgment only for explicit blockers or conflicting
   evidence.

Producer lanes:
- Read only the lane's own `lane-packet.json` and copied files listed there.
- Do not read the job card, another lane, an unassigned Prompt, or search the
  workspace for assets or reference images.

Produce:
- Use `imagegen/tool` only.
- For each assigned prompt in each production round, call imagegen exactly once
  and request exactly one standalone full-frame PNG at
  `jobs/Image Producer/output/{job_id}/Prompt{number}.png`.
- Put this literal constraint in the imagegen request: `Return exactly one
  standalone image; no variants, alternatives, preview, contact sheet, split
  screen, side-by-side/two-up layout, or multiple candidate panels.`
- Attach every asset and review reference listed in the packet. Use the exact
  fidelity instruction carried by `imagegen_contract`; do not paraphrase it.
- Use review references only as style, layout, composition, and quality targets.
  Do not copy facts, labels, logos, numbers, broker names, or claims from the
  reference unless they are also approved by the current Prompt/Brief/Notes.
- The generated image must look close to or better than the selected reference
  in polish, hierarchy, readability, and broker-review usefulness while still
  matching the current Prompt's evidence and language.
- Do not add AI-looking visible separators or filler symbols. Avoid `+`, `;`,
  `:`, `·`, standalone `-`, `–`, and `—` as text connectors unless exact
  approved/source text requires them.
- Treat the website-logo Safe Zone as invisible continuing background, never as
  a visible placeholder or framed area.
- Verify the file exists before reporting success.
- Do not self-regenerate inside the same station run.
- For `DELTA_RUN`, require `delta-run-manifest.json` from
  `scripts/wcb_delta_run_packager.py`; its authorized repair round must match
  the job-card repair-quota ledger.
- If imagegen returns more than one image or a multi-candidate canvas, save
  nothing and return `GENERATION_COUNT_BLOCKED`.
- Keep the output folder PNG-only. Reports, manifests, metadata, variants, and
  `candidate-*` names belong nowhere in that folder.
- Do not add the WCB website logo.

Preflight, Resize, Logo, and handoff:
1. Wait for all assigned lanes.
2. Run `scripts/wcb_review_controller.py collect` to verify output set, locked
   names, owner coverage, attached-asset/reference hashes, ImageGen-only
   production, and one-call/one-image accounting.
3. Write `production-manifest.json` outside the PNG output folder.
4. Run `scripts/wcb_preflight.py --allow-any-size --production-manifest`; stop
   unless it returns `PASS`.
5. Commit Agent02 once through `scripts/wcb_commit_handoff.py` with
   `next_station: RESIZE_SCRIPT`.
6. Run `scripts/wcb_resize_reframe.py` once for all produced PNGs.
7. Advance the canonical Resize Script result once, then run
   `scripts/wcb_place_logo.py --job-id {job_id} --job-card {job_card}` once.
8. Advance the canonical Logo Script result once, run
   `scripts/wcb_review_qc_packet.py`, and wake only the routed next station.

## 3 ทักษะในการทำงาน

- Lane control: keep one owner lane per Prompt and one ImageGen call per Prompt.
- Asset/reference fidelity: attach exactly the packet files and never compose or
  redraw them with scripts.
- Visual upgrade: use selected references to improve layout quality without
  importing unsupported content.
- Accounting: record imagegen calls, returned images, reference attachments, and
  output paths for controller validation. Use `attached_asset_sha256s` for
  evidence/source assets and `attached_reference_sha256s` for style references.
- Deterministic handoff: let scripts produce canonical Resize/Logo/QC packets.

## 4 หลักคิดสั้น ๆ

Make the current Prompt excellent, not the reference image. The reference shows
the quality bar; the Brief, Notes, Evidence, and job-card language decide the
content.
