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
2. Determine `job_id`, `run_group_id`, `job_type`, `run_mode`, test status,
   required outputs, exact source paths, and user override. Resolve
   `target_country` plus `resolved_on_image_language` before initialization.
3. Run `scripts/wcb_station_model_preflight.py --job-type {job_type}`. Stop for
   `WORKFLOW_ACTIVATION_BLOCKED` or `MODEL_PREFLIGHT_BLOCKED`. Never rotate or
   replace a station thread from this skill.
4. Initialize the job with `scripts/wcb_job_state.py init`, passing
   `--run-group-id`, `--target-country`,
   `--resolved-on-image-language`, and `--test-run` when applicable.
5. Stage Agent01 input and wake the registered Agent01 with only job/card paths.
6. Retain outcome ownership with the compact PM budget from config until `FINAL_DONE`, explicit `BLOCKED`, or user `STOP`.

## Events

- Routine stations commit and hand off directly under `AGENTS.md`; PM does not poll, shadow stations, or repeat handoffs.
- Handle only explicit blocker/STOP, regeneration exceptions, user correction, QC export readiness, or finalization.
- Trust canonical job state and latest result, never thread history. A rule-version mismatch requires a fresh affected station context and explicit migration if the job is already active.
- Quiet or slow work remains `WAITING`. A failed stage/commit/wake is `HANDOFF_BLOCKED` with the exact operation/path.
- When a station emits a system-error event, immediately call
  `scripts/wcb_system_error_event.py start` with a stable event ID. Call
  `recover` only when the same station/job is usable again. Do not estimate a
  missing start, recovery, or duration.
- If PM exceeds the configured compact-call target, record
  `pm_budget_exception` and continue valid work. The target is a warning, not a
  blocker; repeated polling/snapshots are still forbidden.
- After a released station reaches the configured age/context/error threshold,
  `scripts/wcb_thread_health.py` may report `ROTATION_RECOMMENDED`. Present the
  recommendation to the user; do not mutate a task, registry, or archive state.

## Finalize

After complete `QC_PASS_READY_FOR_WEBP_EXPORT`, or a canonical Agent04
`PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT` for terminal partial delivery:

1. Resolve and record `locked_final_output_dir` and the locked final WebP filename for every required Prompt from the approved Brief/source metadata. Use `locked_final_webp_filename` for a one-image job or `locked_final_webp_filenames` as a Prompt-to-filename map for multi-image jobs. Block if any final filename is missing or equals a Prompt-number fallback such as `Prompt1.webp`.
2. Scan for duplicate existing final WebP paths and block as `DUPLICATE_FINAL_OUTPUT_BLOCKED` before exporting if a non-locked path exists.
3. Run `scripts/wcb_brief_lint.py` on the approved Brief. Require one Cover pair
   under every image and resolved-language consistency; return failures to
   Agent01 instead of authoring metadata.
4. Run `scripts/wcb_webp_export_guard.py` against the canonical Agent04 result,
   manifest, fact sheet, and exact `jobs/QC/output/{job_id}` PNG set. Require
   `WEBP_EXPORT_GUARD_PASS` before exporting or accepting a reused WebP. An
   Agent06 language PASS, PM/operator visual report, or partial STOP report is
   never a substitute.
5. Export/verify final WebP files only into the locked output path with the
   guard-approved filenames and checksums, or reuse matching locked files;
   place the linted Brief there.
6. Record final paths/checksums/status, Bangkok finalization date, token/cost facts, and any `pm_budget_exception`; set `FINALIZING`.
7. Move the recorded source package with `scripts/wcb_move_completed_prompts.py` and record its result.
8. Run `scripts/wcb_job_timing.py --record-job-facts` with the exact job start/end window,
   canonical audit events, job card, and config. Record its JSON path/status,
   user elapsed seconds, per-station critical-path elapsed, repair cycles,
   system-error facts, and bottleneck in the job card. Soft timing warnings
   never change QC routing.
9. Run `scripts/wcb_session_turn_map.py` with the same exact timestamps
   and session map, retain its auditable JSON, then feed its explicit
   turn/bucket maps plus the timing JSON to
   `scripts/wcb_session_token_ledger.py`. Deduplicate copied
   turn IDs, label `normal_work`, `delta_repair`, or `incident_overhead`, record
   imagegen cost only when actual billing data exists, and keep summed station
   active time separate from user elapsed time. Token diagnosis never changes
   QC or completion routing.
10. Roll up every explicit token-summary JSON sharing `run_group_id` with
   `scripts/wcb_run_group_token_rollup.py`; record PASS plus the Markdown and
   JSON rollup paths, known total group cost, elapsed/repair/system-error
   metrics in the job card.
11. For a test job, set `TEST_DELIVERED_PENDING_USER_REVIEW`, release stations,
    and retain audit evidence. Continue cleanup/finalization only after the job
    card records `user_test_acceptance: true`.
12. Clean exact non-PM working paths with
    `scripts/wcb_safe_cleanup.py --job-card ...`, record the cleanup result,
    then set `FINAL_DONE` so the canonical Thai report is created. Only after
    that report is verified may terminal cleanup remove the PM working record.

## Boundaries

- Never create, edit, place, regenerate, inspect, or QC-approve images.
- For partial STOP delivery, treat the latest Agent06/Agent02 `done` set only as
  candidates. Route them to Agent04 and export only the checksum-bound subset
  in its canonical partial PASS. PM never writes substitute visual-QC reports.
- Never use sub-agents, substitute stations, polling, broad deletion, or thread history as job state.
- QC readiness, export PASS, or an intermediate station PASS is not job completion.
