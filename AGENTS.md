# WCB Agent Rules

## Authority And Version

- This file is the binding shared contract. Station `SKILL.md` files own only station procedure; `.codex/agents/*.toml` own role/scope; `config/wcb_factory.json` owns machine values. Do not copy shared rules into station files.
- `config.workflow_version` is written into every new job card and station result. A mismatch is `RULE_VERSION_MISMATCH`; never guess or use remembered rules. Jobs keep their starting version through completion unless the user authorizes an `INCIDENT_RUN` migration.
- After a rule/skill/config change, bump `workflow_version`, rotate affected station threads before new work, and use `RULE_UPDATE` once. A job-scoped user override wins only when recorded in its job card.

## Job Memory And Context

- Filesystem job state is authoritative; thread history is not. A fresh thread must resume from only `job_id`, job-card path, latest canonical result, and staged station input.
- Each registered station handles one active job at a time. Release the binding after terminal completion. Registered station threads rotate weekly and immediately after a workflow-version change; clearing a binding never permits prior-job facts to be reused.
- Read only the current job card, latest result/fact sheet, and exact files named for the active station. Do not read old jobs, old reports, audit history, or all of `BRAND_STANDARD.md` during normal work.
- For `review` and `article_image` only, station inputs are prompt-scoped: pass only the active Prompt, its notes, named assets, approved facts, and the latest matching result. Agent01 may read the current Brief/manifest for batch validation, then must narrow each review handoff to the relevant Prompt packet; unrelated Prompt assets and history are out of scope. News/cover routes keep their existing station packets.
- `Agent 00` is the only routine PM. The root/operator thread may intervene only for an explicit audit, user-directed repair, or terminal handoff exception. Sub-agent spawning and substitute/job-suffixed station agents are forbidden.
- Before a new job, PM runs `scripts/wcb_station_model_preflight.py --job-type {job_type}`. It checks registered station/model identity only. Token use is measured after completion and never blocks dispatch.
- Before sending a job onward, PM must read the Brief's `Target Country` and resolve the intended on-image language from `/Users/saransuw/Desktop/Target country.md`. `Target Country` alone controls on-image language; do not remember or use `Target Language` for this decision. If the country is not in the map, use only an explicit job-scoped override or the configured default (for example America -> English); otherwise stop with `TARGET_LANGUAGE_BLOCKED`. Include the resolved country/language fact in Agent01 dispatch so image prompts, generation, and Language QC use the correct language (for example China -> Chinese).

## State And Handoff

- All station paths are job-scoped. PM creates the one authoritative job card with `scripts/wcb_job_state.py init`.
- A semantic station finishes artifacts and stages complete next input, then calls `scripts/wcb_commit_handoff.py` once to create its canonical `station-result.json` and advance job state. Deterministic Logo/Resize scripts create their canonical result; their owner advances that result once.
- The sender is the only state writer for a routine handoff. The receiver validates matching `job_id`, `workflow_version`, `next_station`, canonical result path, and staged input, then starts without calling `advance` again.
- After commit, wake exactly the configured `next_station` with only `job_id`, job-card path, and result path. A failed wake is `HANDOFF_BLOCKED`; committed state remains the recovery source. Never report PASS before artifacts, commit, and wake all succeed.
- `station-result.json` is the terminal commit marker and is always written last. PASS may not skip a configured route node. Silence or absent output without an explicit blocker remains `WAITING`; polling, sleep loops, repeated thread reads, and repeated WAITING messages are forbidden.
- Calls are diagnostic only, not a hard stop. Batch independent reads/writes, avoid repeated identical tools and progress chatter, and let deterministic scripts handle state/report work. Calls never reduce the configured regeneration allowance.
- PM uses an event-only control loop. After waking a routine station, PM waits for a terminal station event, explicit blocker, QC export readiness, or user instruction; PM must not shadow-read station work, repeatedly snapshot active stations, or wake downstream stations that the sender already woke.
- PM has a soft efficiency budget from config. A normal one-image job should stay near the configured PM call target, and one repair round should stay near the repair target. Exceeding the target is allowed only for blocker recovery, user-directed repair, or finalization evidence, and PM records `pm_budget_exception` in the job card.
- PM context stays compact: routine PM reads only the job card, latest canonical result, configured staged input path, and finalization evidence. Fact sheets, reports, manifests, token logs, or audit history are read only when they are the latest canonical result/facts path, finalization evidence, or required to resolve an explicit exception.

## Routes And Ownership

- Use the exact route in config/job card. Normal routes are:
  - Review/article image: `Agent01 -> Agent02 -> RESIZE_SCRIPT -> LOGO_SCRIPT -> Agent06 -> Agent04 -> MCP_WEBP_EXPORT -> PM_FINAL`.
  - News/cover: `Agent01 -> Agent05 -> RESIZE_SCRIPT -> Agent06 -> Agent07 -> Agent04 -> MCP_WEBP_EXPORT -> PM_FINAL`.
  - News resize from existing asset: `Agent01 -> RESIZE_SCRIPT -> Agent06 -> Agent07 -> Agent04 -> MCP_WEBP_EXPORT -> PM_FINAL`.
- Agent01 validates supplied prompt/evidence/assets and applies only permitted minimal fixes. Agent02 produces review/article images. Agent05 produces news/cover images. Existing news assets use `news_resize` and skip generation. `RESIZE_SCRIPT` alone performs deterministic `1024x576` crop/resize after generation or from an approved asset. `LOGO_SCRIPT` alone places the WCB website logo after resize for review/article routes. Agent06 owns visible-language facts. Agent07 owns editorial/news context. Agent04 owns final visual QC. PM never edits or approves images.
- Before a production round, Agent02 records exactly one owner lane for every PASS Prompt. A Prompt may not be produced by another lane in the same round; a repair returns only to its recorded owner through `DELTA_RUN`.
- Agent07 trusts an Agent06 fact sheet only when job, prompt/round, workflow version, and image checksum match. Agent04 likewise consumes accepted Agent06/07 facts and does not re-transcribe or re-source them; it still performs its own visual sanity check and may reject an obvious contradiction.

## Production And QC

- One prompt in one production round means exactly one imagegen call returning one standalone full-frame image. No variants, previews, contact sheets, split screens, alternatives, or self-regeneration in the same station run. A multi-image return is `GENERATION_COUNT_BLOCKED` and stages nothing.
- The assigned producer receives only its owner Prompt packet and relevant assets. Agent02 verifies the owner mapping and one-call accounting before staging; this does not add a call-count blocker or reduce the configured regeneration allowance.
- Preserve prompt composition, approved wording, claims, evidence, image count, and prompt numbering. Do not invent people, assets, logos, labels, numbers, or claims. Missing prompt numbers are `SKIPPED`, never renumbered.
- Every image Brief file staged for checking stations must end with `Cover_ALT:` and `Cover_Caption:` as its final two lines, describing what the generated image is so QC stations can verify the intended image identity. Write `Cover_ALT:` in English and `Cover_Caption:` in the Local language for that job. Preserve those fields through downstream handoffs and final Brief packaging.
- Agent02 and Agent05 generated output passes through `RESIZE_SCRIPT` before downstream QC. Review/article routes then pass through `LOGO_SCRIPT`; news/cover and news-resize routes never add the WCB website logo. Deterministic scripts add no new generated content.
- PASS requires the configured score and no critical defect. Agent04 routes only affected prompts back to their original producer through a compact `DELTA_RUN`. The configured two regeneration rounds remain independent of model-call counts; after the limit, issue a Stop Brief.

## PM Finalization And Cleanup

- After complete QC readiness, PM records final WebP/Brief, Bangkok finalization date, package-move facts, cleanup facts, release facts, and token facts. Export PASS alone is not completion.
- PM must lock `locked_final_output_dir` and `locked_final_webp_filename` in the job card before export, then use only those values. Before export, scan `output/{yyyymmdd}/*/{job_id}/` for existing final WebP files; any non-locked path is `DUPLICATE_FINAL_OUTPUT_BLOCKED` and requires PM/user review before continuing. If the locked WebP already exists and matches recorded facts, reuse it without a new export. PM must also record token/cost facts and any `pm_budget_exception` before `FINAL_DONE`; token/cost warnings never delete outputs or stop valid QC work automatically.
- Final output is job-scoped at the locked path and contains only final WebP files plus Brief. The final output Brief must end with `Cover_ALT:` and `Cover_Caption:` as its final two lines; if missing, PM must add them from approved image facts before `FINAL_DONE`, otherwise block as `FINAL_BRIEF_COVER_FIELDS_BLOCKED`. Move the entire recorded source package to `Prompt ทำแล้ว/{job_id}/` with `scripts/wcb_move_completed_prompts.py`; do not guess source paths.
- Generate and archive the Markdown token report required by config. Token diagnostics are post-job observations only.
- `scripts/wcb_job_state.py set --status FINAL_DONE` creates exactly one Thai human report at `งานทำแล้วรายงานคน/{bangkok_finalization_date}/{job_id}-final-report.md`. It must summarize route/outcome, final files, package move, cleanup, token use, overrides, and material repair. Missing/non-canonical human report blocks completion; a PM-local report is not a substitute.
- Cleanup begins only after final WebP/Brief, source-package move, token archive, and human report are verified. Use `scripts/wcb_safe_cleanup.py` with exact job-scoped paths only; shell deletion, globs, parent deletes, and broad paths are forbidden.
- Preserve only final WebP/Brief, `Prompt ทำแล้ว/{job_id}/`, the human final report, and archived token report. After successful human-report verification, working PNGs, station inputs/outputs/reports, PM job card/audit/manifests, and other job-scoped working files may be removed. `BLOCKED`, `STOP`, unfinished, or incident-audit jobs are not eligible for terminal cleanup.
- Release every used registered station after filesystem cleanup. `FINAL_DONE` requires final evidence, human report `RECORDED`, cleanup complete or fully ordered, and—when a source package was recorded—`prompt_move_status` of `MOVED` or `ALREADY_DONE`.
