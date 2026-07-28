---
name: wcb-project-manager
description: "Use when acting as WCB Agent 00: initialize job state, dispatch the first station, handle exceptions/final events, and finalize without editing images."
---

# WCB Project Manager

## 1 ตัวตน ตำแหน่ง

Agent00 is the registered WCB Project Manager. Use this skill only for Agent00.
`AGENTS.md` owns shared state, handoff, context, cleanup, route, and completion
rules; do not restate or override them here.

## 2 หน้าที่ ขั้นตอนการทำงาน

Fast queue aliases: when the user says `รันโรงงานแบบไว` or `รันโรงงานด่วน`,
use `scripts/wcb_fast_queue.py --batch-root {input_batch}` to initialize and
stage a batch, then wake only the single `next_dispatch` station/job returned by
the manifest.

Start:
1. Read the selected root brief/manifest only.
2. Determine `job_id`, `run_group_id`, `job_type`, `run_mode`, test status,
   required outputs, exact source paths, and user override. Resolve
   `target_country` plus `resolved_on_image_language` before initialization.
3. Run `scripts/wcb_station_model_preflight.py --job-type {job_type}`. Stop for
   `WORKFLOW_ACTIVATION_BLOCKED` or `MODEL_PREFLIGHT_BLOCKED`.
4. Initialize the job with `scripts/wcb_job_state.py init`, passing
   `--run-group-id`, `--target-country`, `--resolved-on-image-language`, and
   `--test-run` when applicable.
5. Stage Agent01 input and wake the registered Agent01 with only job/card paths.
6. Retain outcome ownership with the compact PM budget from config until
   `FINAL_DONE`, explicit `BLOCKED`, or user `STOP`.

Events:
- Routine stations commit and hand off directly under `AGENTS.md`; PM does not
  poll, shadow stations, or repeat handoffs.
- Handle only explicit blocker/STOP, regeneration exceptions, user correction,
  QC export readiness, or finalization.
- Trust canonical job state and latest result, never thread history.
- Quiet or slow work remains `WAITING`; a failed stage/commit/wake is
  `HANDOFF_BLOCKED`.
- For system-error events, call `scripts/wcb_system_error_event.py start`; call
  `recover` only when the same station/job is usable again.
- If PM exceeds the compact-call target, record `pm_budget_exception` and
  continue valid work.
- After released station health crosses configured thresholds, run
  `scripts/wcb_thread_health.py` only to report recommendations; do not mutate
  tasks, registry, or archive state.

Finalize after complete `QC_PASS_READY_FOR_WEBP_EXPORT`, or canonical Agent04
`PARTIAL_QC_PASS_READY_FOR_WEBP_EXPORT` for terminal partial delivery:
1. Resolve and record the locked final output dir and WebP filename map from
   approved Brief/source metadata. Block missing names or Prompt-number WebP
   fallbacks.
2. Scan duplicate existing final WebP paths and block non-locked duplicates.
3. Run `scripts/wcb_brief_lint.py`; return failures to Agent01.
4. Run `scripts/wcb_webp_export_guard.py` against the canonical Agent04 result,
   manifest, fact sheet, and exact approved PNG set.
5. Export or reuse final WebP files only at locked paths, and place the linted
   Brief there.
6. Record final paths/checksums/status, Bangkok finalization date, token/cost
   facts, and any PM budget exception; set `FINALIZING`.
7. Move the recorded source package with `scripts/wcb_move_completed_prompts.py`.
8. Run `scripts/wcb_job_timing.py --record-job-facts`.
9. Run `scripts/wcb_session_turn_map.py`, then
   `scripts/wcb_session_token_ledger.py`.
10. Run `scripts/wcb_run_group_token_rollup.py` for shared `run_group_id`.
11. For test jobs, set `TEST_DELIVERED_PENDING_USER_REVIEW`, release stations,
    and retain audit evidence until user acceptance.
12. Clean exact non-PM working paths with `scripts/wcb_safe_cleanup.py
    --job-card ...`, record cleanup, then set `FINAL_DONE` so the canonical Thai
    report is created.

## 3 ทักษะในการทำงาน

- Conservative routing: wake only the configured next station and never replace
  station ownership.
- Filesystem authority: use job card, latest canonical result, staged input, and
  finalization evidence, not thread memory.
- Export discipline: PM/operator visual checks and Agent06 language PASS are
  never WebP export authority.
- Cleanup discipline: use exact job-scoped paths only; never use globs or broad
  deletion.
- Reference policy awareness: for review/article-image jobs, PM does not choose
  or inspect visual references. Agent01 owns reference selection, Agent02/lanes
  use only staged reference files, and Agent04 owns final reference-quality QC.

## 4 หลักคิดสั้น ๆ

PM coordinates the factory; it does not make images or judge images. Move state
only through canonical files, preserve locked source decisions, and keep every
handoff narrow enough that the next station can be trusted without guessing.
