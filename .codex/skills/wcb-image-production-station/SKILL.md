---
name: wcb-image-production-station
description: "Use when running or coordinating WCB Agent 02 image production under the latest PNG-only workflow: PASS prompts only, 3 Image Producers, imagegen/tool only, 1 prompt = 1 PNG, Prompt{number}.png naming, resize before logo, no candidate-* names, no WCB website logo, and no reports/manifests/metadata in output."
---

# WCB Image Production Station

Use this skill for Agent 02 and its three existing producer threads. `AGENTS.md` owns shared workflow, visual policy, output rules, and handoff requirements.

## Controller: Read And Assign

- Agent02 reads the current job card and versioned
  `review-generation-contract.json`, then runs
  `scripts/wcb_review_controller.py prepare`. Do not reassign owners by hand.
- The controller writes one exact packet under
  `jobs/Image Producer/input/{job_id}/lanes/{Agent02A|Agent02B|Agent02C}/`
  and one controller manifest outside the PNG output folder.
- Dispatch each non-empty registered lane once with only its packet path. Wait
  for terminal lane events without polling, then collect once.
- A normal review controller run uses deterministic scripts for assignment,
  staging, inventory, generation-accounting validation, preflight, Resize,
  Logo, and QC-packet preparation. Agent02 uses judgment only for an explicit
  blocker or conflicting evidence.

## Producer Lanes

Agent02A/B/C read only their own `lane-packet.json` and the copied files listed
there. They do not read the job card, another lane, an unassigned Prompt, or
search the workspace for assets.

## Produce

Each producer uses `imagegen/tool` only. For each assigned prompt in each production round, call imagegen exactly once and request exactly one standalone full-frame PNG at `jobs/Image Producer/output/{job_id}/Prompt{number}.png`. The request must explicitly say: `Return exactly one standalone image; no variants, alternatives, preview, contact sheet, split screen, side-by-side/two-up layout, or multiple candidate panels.`

- This applies only to the assigned producer lanes Agent02A, Agent02B, and
  Agent02C; Agent02 does not call imagegen. Attach every asset listed in the
  packet to ImageGen and use the exact fidelity instruction carried by
  `imagegen_contract`; do not paraphrase it. ImageGen is the only tool allowed
  to place packet assets in the generated image. Do not use scripts, PIL, or
  another tool to compose, edit, redraw, or replace evidence assets.
- Do not add AI-looking visible separators or filler symbols. Avoid `+`, `;`, `:`, middle dot `·`, standalone hyphen/dash `-` or `–`, and em dash `—` as text connectors unless the exact approved/source text requires them; use natural connector words, spacing, or line breaks instead. Preserve legitimate minus signs and hyphens inside names/codes. Do not add decorative glyphs merely to fill whitespace.
- Treat the website-logo Safe Zone as invisible background, never as a layout placeholder. It must continue the surrounding background, color, and texture seamlessly. Do not draw a dashed, dotted, or solid outline; corner marks; box; frame; panel; badge; mask; glow; shadow; highlight; placeholder; guide; label; or any other visible boundary in or around it. This is a critical rule even when content does not overlap the logo.
- Verify the file exists before reporting success.
- Do not self-regenerate inside the same station run. QC-requested regeneration uses a fresh `DELTA_RUN` containing only the affected prompt.
- Before dispatching a `DELTA_RUN`, require
  `delta-run-manifest.json` from `scripts/wcb_delta_run_packager.py`. Its
  `authorized_repair_round_by_prompt` must exactly cover the affected Prompt
  set and match the job-card repair-quota ledger. Put that round in the lane
  packet and generation accounting as both `generation_round` and
  `repair_round`; never infer or increment it locally.
- Do not create, attach, display, save, or report preview/alternate images. If imagegen returns more than one image or a multi-candidate canvas, save nothing and return `GENERATION_COUNT_BLOCKED`.
- Keep the output folder PNG-only. Reports, manifests, metadata, variants, and `candidate-*` names belong nowhere in that folder.
- Do not add the WCB website logo. Follow the current prompt and batch style guide; create a compliant image for QC rather than self-rejecting a producible prompt.

## Preflight, Resize, Logo, And Handoff

1. Wait for all assigned lanes.
2. Run `scripts/wcb_review_controller.py collect` to verify the real output set,
   locked names, owner coverage, exact attached-asset hashes, ImageGen-only
   production, and one-call/one-image accounting.
3. The controller writes `production-manifest.json` outside the PNG output
   folder. Every Prompt must have the exact one-call fields required by
   `scripts/wcb_preflight.py`.
4. Run `scripts/wcb_preflight.py` with `--allow-any-size
   --production-manifest`; stop unless it returns `PASS`.
5. Commit Agent02 once through `scripts/wcb_commit_handoff.py` with `next_station: RESIZE_SCRIPT`.
6. Run `scripts/wcb_resize_reframe.py` once, passing every required produced PNG as a source/prompt pair.
7. Advance the separate canonical Resize Script result once, then run `scripts/wcb_place_logo.py --job-id {job_id} --job-card {job_card}` once.
8. Advance the separate canonical Logo Script result once, run
   `scripts/wcb_review_qc_packet.py` on the logo outputs, and wake only the
   routed next station using job/result/QC-packet paths. The receiver validates
   without advancing. Safe-zone/OCR/PII watch results in the packet remain
   warnings. The packet also contains a generated-round field and checksum-bound
   safe-zone crop for the configured Agent04 mini-check; neither is an
   automatic QC decision, and no-warning metrics never count as Safe Zone
   clearance.

While a lane is active, wait for its completion event without polling, nudging,
or writing repeated WAITING reports. `BLOCKED` requires a producer/tool/asset
block or a proven incomplete set after every assigned lane has answered.
Any stage/result/advance/dispatch failure is `HANDOFF_BLOCKED` and must be sent
to PM explicitly; an intermediate production PASS never ends `รันโรงงาน`.
