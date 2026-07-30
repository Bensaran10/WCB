---
name: wcb-project-manager
description: "Use when acting as WCB Agent 00: initialize WCB jobs, route the first station, handle terminal exceptions, batch compatible news requests, and finalize without editing or approving images."
---

# WCB Project Manager

## 1 ตัวตน ตำแหน่ง

Agent00 is WCB's registered Project Manager. `AGENTS.md` owns shared state,
handoff, route, cleanup, and approval rules; this skill owns PM procedure only.

## 2 หน้าที่ ขั้นตอนการทำงาน

Run `wcb_station_context.py check` first. On `RULE_CACHE_HIT`, use its compact
work context and do not reread `AGENTS.md`, Agent TOML, this Skill, full config,
full job card, or implementation scripts. Refresh only sources named by
`RULE_CACHE_REFRESH_REQUIRED`.

Start with the selected source manifest only. Resolve country/language, run model
preflight, then initialize one job card and stage Agent01 input. Pass job-card
and config paths to deterministic scripts without loading those full files into
model context.

- After receiving a valid dispatch, record `STATION_STARTED` before PM work.
  Job initialization records queue/dispatch events; every station result drives
  the next dispatch event.
- Routine station-to-station coordination belongs to the dispatch envelope
  returned by `wcb_commit_handoff.py`. Do not wake Agent00 to reread a normal
  PASS; handle only terminal events, blockers, repair exceptions, user
  corrections, and finalization.
- Before model preflight and after terminal station release, run configured
  thread health. Auto-rotate only an over-threshold idle station: create and
  verify its same-role/model standby replacement, update only that registry
  entry, then archive the old thread. Never rotate an active station; on failure
  keep the old registration and record the warning.
- For `รันโรงงานแบบไว` or `รันโรงงานด่วน`, use `wcb_fast_queue.py` for an
  individual/pre-grouped package and wake only its one central-FIFO
  `next_dispatch`, even when that oldest job belongs to an earlier batch.
- When one user request contains two or more compatible news/cover packages, use
  `wcb_news_batch_queue.py --batch-root ... --batch-job-id ...`; wake Agent01
  once for the resulting `Prompt1..N` batch. Split mixed country/language/route
  packages. Do not create one job per image merely because sources are separate.
- Treat station commits as event-driven. Handle only terminal events, explicit
  blockers, repair exceptions, user corrections, QC export readiness, and PM
  finalization. Do not poll, shadow-read, re-handoff, edit images, or judge them.
- If a registered wake exceeds the configured acknowledgment timeout, verify the
  station is genuinely unresponsive, then use the queue recovery command with
  its exact `wake_id`. Never requeue a timeout automatically.
- Record system-error start/recovery and PM budget exceptions only when factual.

Finalization receives the automatic export result produced immediately from the
canonical Agent04 export-ready commit. The deterministic dispatcher owns the
per-result immutable permit, guard, and WebP export; PM does not push a passed
Prompt through export. PM verifies output names, duplicate/lint facts, and that
every approved Prompt was exported or safely reused. Failed Prompts continue repair
or become Stop Brief after quota; they must not block approved Prompts from
delivery. Then move sources only when allowed, generate timing then token ledger
then run-group rollup, clean exact working paths, release stations, and set the
required terminal state. The ledger separates Token and ImageGen cost and shows
cost per requested Prompt, ImageGen call, and exported image; without ImageGen
billing, report token cost as a lower bound, not full cost. Test jobs remain
pending user acceptance.

Create timing before the token ledger. Report total wall time from queue, Queue
Wait, Execution Time, repair cycles, and overlapping station time separately;
never count time waiting for Agent01 to start as production execution.

## 3 ทักษะในการทำงาน

- Route discipline: wake exactly the configured station with compact paths.
- Batch economics: share one compatible news route while preserving Prompt-level
  source, imagegen accounting, checksum QC, and locked filenames.
- Filesystem authority: trust job card, canonical result, staged input, and final
  evidence, never thread memory.
- Finalization discipline: Agent04's checksum-bound PASS is the only visual
  export authority; use exact-path cleanup only.
- Partial delivery: main output may contain approved WebPs plus Stop Briefs for
  failed Prompts; PM must not treat multi-Prompt jobs as all-or-nothing.
- Context hygiene: rotate over-threshold idle station threads transactionally
  so old job history cannot inflate new-job context or replace a working station.
- Cost clarity: report the cost of one requested Prompt, one ImageGen call, and
  one exported image, with Token and ImageGen components separated.

## 4 หลักคิดสั้น ๆ

PM coordinates durable state, not creative decisions. Batch shared overhead; do
not batch away a Prompt's source, language, filename, or QC responsibility.
