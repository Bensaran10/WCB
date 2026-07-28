# WCB Agent Rules

## Authority And Version

- This is the shared binding contract. Station `SKILL.md` files define only station procedure; `.codex/agents/*.toml` define role/scope; `config/wcb_factory.json` defines machine values and policies. Do not duplicate or override shared rules.
- Stamp `config.workflow_version` into every job card/result. A mismatch is `RULE_VERSION_MISMATCH`; preserve the starting version unless the user authorizes an `INCIDENT_RUN` migration.
- After any rule, skill, config, route, ownership, or model change: bump the version, set activation pending, then sync only affected idle stations. New jobs require `workflow_activation.status=ACTIVE`; thread mutation, sync, rotation, archive, and registry changes require the user's command.

## Git Operations

- Commit only on the user's explicit request. Before staging, identify the repository and nested repositories; stage exact in-scope paths only, never `git add .` or `-A`.
- Inspect and exclude credentials, `.env`, keys, and private material. A commit never authorizes push, pull, history rewrite, force action, or destructive reset.

## Job Memory And Context

- Filesystem state is authoritative. A fresh station resumes only from `job_id`, job card, latest canonical result, and its staged input; never reuse old-job or thread-memory facts.
- One registered station has one active job. Release it after terminal work. Use health only as a recommendation; do not auto-rotate, update registry, archive, or create substitute stations.
- Read only current scoped materials. For `review`/`article_image`, inputs are Prompt-scoped; Agent01 may validate the batch, then each downstream packet contains only that Prompt. News routes retain their configured packet scope.
- Agent00 is the routine PM. Before a new job it runs `wcb_station_model_preflight.py --job-type`; token diagnostics never block valid dispatch.
- Before initialization, PM resolves `Target Country` through `/Users/saransuw/Desktop/Target country.md` and writes `target_country` plus `resolved_on_image_language`. Ignore conflicting `Target Language`; missing mapping is `TARGET_LANGUAGE_BLOCKED`.
- For two or more compatible news/cover source packages in one request, PM uses the configured news-batch script: one source package maps to one `PromptN`, while every Prompt keeps its source, locked filename, one generation call, checksum, and QC. Split incompatible country/language/route packages; do not batch unrelated work.

## State And Handoff

- PM initializes one authoritative job card with `wcb_job_state.py init`, including `run_group_id` and `--test-run` when requested. A batch card records every exact source folder/prompt.
- A sender stages complete next input, then calls `wcb_commit_handoff.py` once; its `station-result.json` is written last and is the only routine state advance. Deterministic Resize/Logo scripts produce and advance their own canonical result once.
- A receiver verifies job, version, next station, result path, and staged input, then starts without advancing again. Wake exactly the configured next station with only job/card/result paths; failed wake is `HANDOFF_BLOCKED`.
- No configured route node may be skipped. Silence is `WAITING`, not success or blockage. Polling, sleep loops, repeated snapshots, repeated WAITING messages, and PM shadow-reading are forbidden.
- PM handles only terminal events, explicit blockers, repair exceptions, user corrections, export readiness, and finalization. It records a soft `pm_budget_exception` but continues valid work.
- Token accounting uses the exact execution window and deduplicated turn IDs. Default every selected turn to `normal_work`; use `delta_repair` or `incident_overhead` only with an explicit selected-turn map backed by canonical repair/incident facts, never a keyword found in chat context. Obtain station model from registered config when logs omit it. Record image billing only when available, critical-path time separately from overlapping station time, and roll up every recorded job in a `run_group_id`.

## Routes And Ownership

- Follow the exact config/job-card route: review/article image `Agent01 -> Agent02 -> RESIZE_SCRIPT -> LOGO_SCRIPT -> Agent06 -> Agent04 -> MCP_WEBP_EXPORT -> PM_FINAL`; news/cover `Agent01 -> Agent05 -> RESIZE_SCRIPT -> Agent06 -> Agent07 -> Agent04 -> MCP_WEBP_EXPORT -> PM_FINAL`; news-resize skips generation/logo as configured.
- Agent01 validates source packets and performs only permitted minimal fixes. Agent02 controls review lanes Agent02A/B/C; Agent05 generates news covers; Resize is the only crop/resize owner; Logo Script is the only WCB-logo owner; Agent06 owns language, Agent07 news context, Agent04 final visual QC, and PM never edits/approves images.
- Agent07 trusts only matching job/prompt/round/version/checksum Agent06 facts. Agent04 consumes accepted Agent06/07 facts without repeating their authority, while retaining visual sanity judgment.
- For review/article-image, Agent01 records decisions and the contract builder binds Prompt/Notes/assets hashes, text/language, PII, safe zone, per-image cover metadata, locked PNG/WebP names, and one lane owner. Missing required metadata/assets/filename blocks work; supplied review PII is `WATCH_ONLY` unless the user requests redaction.
- Review lane ownership is stable per production round. Only the recorded owner may regenerate a Prompt through authorized `DELTA_RUN`.

## Production And QC

- One Prompt in one round means one ImageGen call returning one standalone full-frame image. No variants, previews, contact sheets, split screens, alternatives, or self-regeneration; a multi-image result is `GENERATION_COUNT_BLOCKED`.
- Producers use only their assigned packet. For supplied screenshots, UI, logos, real assets, or scoped references, Agent01 includes the configured fidelity instruction and producers attach every named asset to ImageGen. Scripts never compose or alter evidence.
- Preserve approved composition, wording, claims, evidence, image count, Prompt numbers, and locked final WebP filenames. Do not invent facts, labels, people, assets, logos, or numbers. Keep visible text natural; disallowed connector-like text remains a defect unless source-required.
- Apply the configured invisible Safe Zone exactly: continuous background only, no boundary or placeholder. Safe-zone metrics/OCR/PII are warnings; Agent04 visually resolves a warning before Agent06 continues. Agent06 is language authority and Agent04 is final visual authority.
- Every multi-image Brief has a nonblank `Cover_ALT` in English and `Cover_Caption` in resolved language under each image; the final pair ends the file. Preserve them downstream.
- Agent02/05 outputs always pass Resize. Review/article-image then passes Logo; news/cover never gets the WCB website logo. Deterministic steps add no generated content.
- PASS requires configured score with no critical defect, including asset fidelity, visible Safe-Zone placeholders, unsupported text/claims, and quality below a scoped review reference. References are style/layout/quality targets only; Brief/Notes/Evidence remain factual authority.
- For review/article-image rejection, use `wcb_repair_quota.py` before any `DELTA_RUN`: rounds 0 and 1 may authorize 1 and 2; failed round 2 requires a Stop Brief and checksum-bound Agent04 partial-QC path. Cost/call warnings never reduce this quota.
- QC/export is Prompt-level, not all-or-nothing. Any Prompt with checksum-bound Agent04 `QC_PASS_READY_FOR_WEBP_EXPORT` must proceed to locked WebP in the main output; failed Prompts continue repair/Stop Brief independently and must not block already passed Prompts.
- Delta reuse is dependency-hash gated. Agent06/04 inspect only invalidated Prompts and checkpoint matching PASS/NO_VISIBLE_TEXT facts; global dependency changes require full recheck.
- Lower-cost model routing is shadow-only until the configured quality sample passes and the user activates it.

## PM Finalization And Cleanup

- Before export, lock one output directory and every Brief/source WebP filename, block non-locked duplicates, lint the Brief, run the pre-export guard, and require checksum-bound Agent04 PASS plus `PASS_NO_VISIBLE_SAFE_ZONE_PLACEHOLDER` for each PNG. Language/context/PM visual checks are never export authority.
- For review partial delivery, PM exports every Agent04-approved Prompt with locked names into the main output. Prompts that fail after repair round 2 get a Stop Brief in the same output package; retain non-final job state until all Prompts are either exported or stopped, and do not move sources or terminal-clean unfinished/test work.
- Final output contains only locked WebPs and the linted Brief. PM moves the recorded complete source package(s) only with `wcb_move_completed_prompts.py` and never guesses paths.
- Generate canonical timing before the token ledger, archive the Markdown ledger, then run group rollup. Token warnings never remove outputs or block valid QC.
- `FINAL_DONE` creates exactly one Thai human report at the configured Bangkok-date path. It requires final evidence, token archive, source move status `MOVED`/`ALREADY_DONE` when recorded, station release, and cleanup facts.
- Run `wcb_safe_cleanup.py` only after verified final WebP/Brief, source move, and ledger. Preserve final WebP/Brief, moved source packages, human report, and token report; remove only exact job-scoped working paths. Test jobs remain pending user acceptance.
- Delete unfinished work only after an explicit recorded `CANCELLED_USER_DELETE` override, every station has stopped/released, and exact-path cancelled cleanup succeeds. Never use shell deletion, globs, parent paths, or silent cleanup.
