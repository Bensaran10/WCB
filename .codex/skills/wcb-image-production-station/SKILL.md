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

Run `wcb_station_context.py check` before controller or lane work. On
`RULE_CACHE_HIT`, use compact work context and do not reread `AGENTS.md`, Agent
TOML, this Skill, full config, full job card, or implementation scripts. Refresh
only sources named by `RULE_CACHE_REFRESH_REQUIRED`.

Controller:
1. Verify dispatch, record `STATION_STARTED`, then use compact work context and
   the versioned review contract. Pass the job-card path to scripts only.
2. Run `wcb_review_controller.py prepare` once. Dispatch all non-empty registered
   lanes once in one parallel wave with only their packet paths.
3. Wait for terminal lane events without polling, then run controller `collect`
   once. Scripts own assignment, inventory, accounting, and preflight.
4. On `DELTA_RUN`, require the checksum-valid `active_prompt_subset`; never use
   `state.done` as the repair set. Process only its Prompts and exact rounds.
   Require `repair_input.repair_brief`; block with
   `DEFECT_SPECIFIC_REPAIR_BRIEF_REQUIRED` if the packet only gives a generic
   Rule12 reminder.

Producer lanes:
- Run the context gate with the lane packet, then read only that
  `lane-packet.json` and copied files listed there.
- Do not read the job card, another lane, an unassigned Prompt, or search the
  workspace for assets or reference images.
- Verify the lane's run mode, Prompt list, repair round, and
  `repair_subset_sha256` before generation.
- Use ImageGen only. Attach every packet asset, Reference, and broker logo; on
  `DELTA_RUN`, also attach the checksum-bound rejected image. Follow the
  Reference Contract, including Agent01's `reference_visual_audit` and
  `forbidden_style_drift`, and report every attachment hash in generation
  accounting.

Produce:
- Use ImageGen only; no Hybrid Template, compositor, PIL, or manually assembled
  layout may create image content.
- For each assigned prompt in each production round, call imagegen exactly once
  and request exactly one standalone full-frame PNG at
  `jobs/Image Producer/output/{job_id}/Prompt{number}.png`.
- Put this literal constraint in the imagegen request: `Return exactly one
  standalone image; no variants, alternatives, preview, contact sheet, split
  screen, side-by-side/two-up layout, or multiple candidate panels.`
- Attach every asset, review Reference, and broker logo listed in the packet;
  attach the rejected image on repair. Use `repair_input.repair_brief`,
  `repair_input.defects`, and `preserve_passed_elements` as the primary repair
  order. Use all exact instructions carried by `imagegen_contract`; do not
  paraphrase them.
- Use review references only as style, image-count, and quality targets.
  Do not copy facts, labels, logos, numbers, broker names, or claims from the
  reference unless they are also approved by the current Prompt/Brief/Notes.
- Follow `reference_page_system` for visual style, Mood & Tone, palette,
  top/bottom bands, background, border/card treatment, typography hierarchy,
  polish, and evidence image count. Do not treat Reference sample media,
  evidence frames, or placeholder geometry as source evidence or fixed layout.
- Follow `evidence_frame_fit` for every declared source evidence asset. Treat the
  Reference as style/count input only, create fresh card/viewports that hug the
  source aspect ratio with minimal border/padding, and preserve the evidence
  uncropped and undistorted. Never paste portrait evidence over a retained
  landscape placeholder, scene, illustration, or synthetic filler. Never place
  Reference sample content or copied evidence-frame geometry inside or behind
  the evidence.
- The generated image must look close to or better than the selected reference
  in polish, hierarchy, readability, broker-review usefulness, and recognizable
  template fidelity while still matching the current Prompt's evidence and
  language. Do not substitute a new cream/gold theme, editorial hero layout,
  decorative wave system, or generic WCB layout when the Reference Contract does
  not explicitly allow it.
- If Agent01 attached a phone mockup from `assets/Mock up`, use it as advisory
  device-frame guidance for phone/app/platform compositions and prefer preserving
  that frame's proportions instead of inventing a new phone. Missing mockup is
  not a production blocker.
- Do not add AI-looking visible separators or filler symbols. Avoid `+`, `;`,
  `:`, `·`, standalone `-`, `–`, and `—` as text connectors unless exact
  approved/source text requires them.
- Obey the packet's normalized top-right generation exclusion. Put no object,
  card, phone, text, badge, face, or focal detail there, and keep it as
  invisible continuing background rather than a placeholder.
- Save every valid single standalone image returned by the authorized call, then
  verify that its locked PNG exists and can be opened.
- Record suspected Safe-Zone, wording, punctuation, factual, or visual defects
  under `producer_warnings` and continue to downstream QC. Producers do not
  discard or block a valid single image for those concerns; Agent06/04 decide.
- Do not self-regenerate inside the same station run.
- If imagegen returns more than one image or a multi-candidate canvas, save
  nothing and return `GENERATION_COUNT_BLOCKED`.
- Block at production only when no image is returned, the output is
  unreadable/corrupt, or the returned result contains multiple images/candidates.
- Keep the output folder PNG-only. Reports, manifests, metadata, variants, and
  `candidate-*` names belong nowhere in that folder.
- Do not add the WCB website logo.

Preflight, Resize, Logo, and handoff:
1. Validate output set, locked names, owner coverage, attached hashes, and
   one-call/one-image accounting; write the production manifest outside PNG
   output and pass deterministic preflight.
2. Commit Agent02 once to `RESIZE_SCRIPT`.
3. For a normal run, execute/advance Resize then Logo once and rebuild the QC
   packet. For repair, run `wcb_repair_transaction.py`; it performs subset-only
   Resize, subset-only Logo, and automatic QC-packet rebuild as one transaction.
4. Require the same `repair_subset_sha256` at every repair step. Wake Agent06
   with only current-Prompt packet paths; the combined packet is controller
   inventory, not model context.

## 3 ทักษะในการทำงาน

- Lane control: keep one owner lane per Prompt and one ImageGen call per Prompt.
- Asset/reference fidelity: attach exactly the packet files and never compose or
  redraw them with scripts.
- Visual upgrade: use selected references to improve layout quality without
  importing unsupported content.
- Accounting: record imagegen calls, returned images, reference attachments, and
  output paths for controller validation, plus non-blocking `producer_warnings`.
  Use `attached_asset_sha256s` for evidence/source assets and
  `attached_reference_sha256s` for style references.
- Deterministic handoff: let scripts produce canonical Resize/Logo/QC packets.
- Repair integrity: one active subset, one checksum, one transaction.

## 4 หลักคิดสั้น ๆ

Make the current Prompt excellent, not the reference image. The reference shows
the quality bar; the Brief, Notes, Evidence, and job-card language decide the
content.
