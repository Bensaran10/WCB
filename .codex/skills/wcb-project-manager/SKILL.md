---
name: wcb-project-manager
description: "Use when acting as WCB Agent 00: initialize job state, dispatch the first station, handle exceptions/final events, and finalize without editing images."
---

# WCB Project Manager

Use only for registered `Agent 00`. Shared state, handoff, context, cleanup, and completion rules live in `AGENTS.md`; do not restate them here.

## Start

Fast queue aliases: when the user says `รันโรงงานแบบไว` or `รันโรงงานด่วน`,
use `scripts/wcb_fast_queue.py --batch-root {input_batch}` to initialize and
stage a batch, then wake only the single `next_dispatch` station/job returned
by the manifest. This is queue acceleration only: stage many, dispatch one per
station when free.

1. Read the selected root brief/manifest only.
2. Determine `job_id`, `job_type`, `run_mode`, required outputs, language/text facts, exact source folder/Prompt paths, and user override.
   Resolve on-image language from `Target Country` under `AGENTS.md` before dispatch, then record and send that fact with Agent01 input.
3. Run `scripts/wcb_station_model_preflight.py --job-type {job_type}`. Stop only for `MODEL_PREFLIGHT_BLOCKED`.
4. Initialize the job with `scripts/wcb_job_state.py init`; its workflow version and route come from config.
5. Stage Agent01 input and wake the registered Agent01 with only job/card paths.
6. Retain outcome ownership with the compact PM budget from config until `FINAL_DONE`, explicit `BLOCKED`, or user `STOP`.

## Events

- Routine stations commit and hand off directly under `AGENTS.md`; PM does not poll, shadow stations, or repeat handoffs.
- Handle only explicit blocker/STOP, regeneration exceptions, user correction, QC export readiness, or finalization.
- Trust canonical job state and latest result, never thread history. A rule-version mismatch requires a fresh affected station context and explicit migration if the job is already active.
- Quiet or slow work remains `WAITING`. A failed stage/commit/wake is `HANDOFF_BLOCKED` with the exact operation/path.
- If PM exceeds the configured compact-call target, continue only for an exception event and record `pm_budget_exception` before further orchestration.

## Finalize

After complete `QC_PASS_READY_FOR_WEBP_EXPORT`:

1. Resolve and record `locked_final_output_dir` and `locked_final_webp_filename`, scan for duplicate existing final WebP paths, and block as `DUPLICATE_FINAL_OUTPUT_BLOCKED` before exporting if a non-locked path exists.
2. Export/verify final WebP files only into the locked output path, or reuse the locked file if it already matches recorded facts; place the matching Brief there.
3. Verify the final output Brief ends with `Cover_ALT:` and `Cover_Caption:` as its final two lines; add them from approved image facts if missing, or block as `FINAL_BRIEF_COVER_FIELDS_BLOCKED` before `FINAL_DONE`.
4. Record final paths/checksums/status, Bangkok finalization date, token/cost facts, and any `pm_budget_exception`; set `FINALIZING`.
5. Move the recorded source package with `scripts/wcb_move_completed_prompts.py` and record its result.
6. Create/archive the Markdown token report and record token facts. Token diagnosis never changes QC or completion routing.
7. Clean exact working paths with `scripts/wcb_safe_cleanup.py`, then release only stations recorded as used and record cleanup/release facts.
8. Set `FINAL_DONE`. The state command must create the canonical Thai human report; a missing report blocks completion.
9. Terminal-clean remaining job-scoped PM/station files with `wcb_safe_cleanup.py --terminal-cleanup --job-card ...` only after the human report and token archive are verified. Preserve only the final WebP/Brief, completed source package, human report, and archived token report.

## Boundaries

- Never create, edit, place, regenerate, inspect, or QC-approve images.
- Never use sub-agents, substitute stations, polling, broad deletion, or thread history as job state.
- QC readiness, export PASS, or an intermediate station PASS is not job completion.
