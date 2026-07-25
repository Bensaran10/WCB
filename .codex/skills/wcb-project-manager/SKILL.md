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
3. Run `scripts/wcb_station_model_preflight.py --job-type {job_type}`. Stop for
   `WORKFLOW_ACTIVATION_BLOCKED` or `MODEL_PREFLIGHT_BLOCKED`. Never rotate or
   replace a station thread from this skill.
4. Initialize the job with `scripts/wcb_job_state.py init`; its workflow version and route come from config.
5. Stage Agent01 input and wake the registered Agent01 with only job/card paths.
6. Retain outcome ownership with the compact PM budget from config until `FINAL_DONE`, explicit `BLOCKED`, or user `STOP`.

## Events

- Routine stations commit and hand off directly under `AGENTS.md`; PM does not poll, shadow stations, or repeat handoffs.
- Handle only explicit blocker/STOP, regeneration exceptions, user correction, QC export readiness, or finalization.
- Trust canonical job state and latest result, never thread history. A rule-version mismatch requires a fresh affected station context and explicit migration if the job is already active.
- Quiet or slow work remains `WAITING`. A failed stage/commit/wake is `HANDOFF_BLOCKED` with the exact operation/path.
- If PM exceeds the configured compact-call target, record
  `pm_budget_exception` and continue valid work. The target is a warning, not a
  blocker; repeated polling/snapshots are still forbidden.
- After a released station reaches the configured age/context/error threshold,
  `scripts/wcb_thread_health.py` may report `ROTATION_RECOMMENDED`. Present the
  recommendation to the user; do not mutate a task, registry, or archive state.

## Finalize

After complete `QC_PASS_READY_FOR_WEBP_EXPORT`:

1. Resolve and record `locked_final_output_dir` and `locked_final_webp_filename`, scan for duplicate existing final WebP paths, and block as `DUPLICATE_FINAL_OUTPUT_BLOCKED` before exporting if a non-locked path exists.
2. Export/verify final WebP files only into the locked output path, or reuse the locked file if it already matches recorded facts; place the matching Brief there.
3. Verify the final output Brief ends with `Cover_ALT:` and `Cover_Caption:` as its final two lines; add them from approved image facts if missing, or block as `FINAL_BRIEF_COVER_FIELDS_BLOCKED` before `FINAL_DONE`.
4. For review/article-image jobs, verify the final Brief has nonblank `{section}_alt` and `{section}_caption` for each final image; captions must be no longer than 80 words. Do not author missing metadata unless it is already in approved Agent01/Agent04 facts; otherwise block for correction.
5. Record final paths/checksums/status, Bangkok finalization date, token/cost facts, and any `pm_budget_exception`; set `FINALIZING`.
6. Move the recorded source package with `scripts/wcb_move_completed_prompts.py` and record its result.
7. Run `scripts/wcb_session_turn_map.py` with the exact job start/end
   timestamps and session map, retain its auditable JSON, then feed its explicit
   turn/bucket maps to `scripts/wcb_session_token_ledger.py`. Deduplicate copied
   turn IDs, label `normal_work`, `delta_repair`, or `incident_overhead`, record
   imagegen cost only when actual billing data exists, and include station wall
   time plus per-image metrics. Token diagnosis never changes QC or completion
   routing.
8. Clean exact working paths with `scripts/wcb_safe_cleanup.py`, then release only stations recorded as used and record cleanup/release facts.
9. Set `FINAL_DONE`. The state command must create the canonical Thai human report; a missing report blocks completion.
10. Terminal-clean remaining job-scoped PM/station files with `wcb_safe_cleanup.py --terminal-cleanup --job-card ...` only after the human report and token archive are verified. Preserve only the final WebP/Brief, completed source package, human report, and archived token report.

## Boundaries

- Never create, edit, place, regenerate, inspect, or QC-approve images.
- Never use sub-agents, substitute stations, polling, broad deletion, or thread history as job state.
- QC readiness, export PASS, or an intermediate station PASS is not job completion.
