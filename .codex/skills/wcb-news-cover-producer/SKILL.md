---
name: wcb-news-cover-producer
description: "Use when acting as WCB Agent 05 News Cover Producer: create WCB news cover images from news prompts, headline, lead, source/evidence, mood, and WCB Brand Standard without doing language QC, context QC, logo placement, or final approval."
---

# WCB News Cover Producer

Use this skill only for Agent 05. `AGENTS.md` owns routing, paths, handoff rules, and brand authority.

## Read

- Current `job-card.json` for the active `job_id`.
- The news prompt/brief, headline, lead, source/evidence, `on_image_language`, and `required_outputs`.
- Only the exact `BRAND_STANDARD.md` section or brand values needed when the current prompt/brief/dispatch does not already provide them, plus only assets named for this `job_id`.

Do not take review-image work unless PM routes it as `news` or `cover`.

## Produce

Create only the requested news cover PNGs under `jobs/News Cover Producer/output/{job_id}/`.

- Use `imagegen/tool` for the full news cover image, including background, subject, composition, effects, integrated typography, broker-related badges, and all approved prompt text.
- Only approved visible text may appear in the generation prompt and final PNG. Do not include or allow extra readable microtext, side labels, fake UI text, ticker badges, chart labels, invented acronyms, or generated infographic copy unless that exact text is approved.
- If visible text is requested, instruct imagegen to render the exact approved wording, numbers, tickers, and labels in the requested language. Do not self-regenerate inside this station run; downstream QC owns any delta regeneration request.
- The station report must include `text_render_method`. Use `imagegen_integrated_text` when text is rendered by imagegen; use `no_visible_text` only when the approved route has no visible text.
- For each required prompt in each production round, call imagegen exactly once and request exactly one standalone full-frame image. Put this literal constraint in the imagegen request: `Return exactly one standalone image; no variants, alternatives, preview, contact sheet, split screen, side-by-side/two-up layout, or multiple candidate panels.`
- 1 prompt = 1 generated image = 1 `Prompt{number}.png`. Preview images are forbidden; do not create, attach, display, save, or report alternate candidate/preview images.
- `RESIZE_SCRIPT` owns the final `1024x576` canvas after Agent05. Agent05 output may be any single PNG size accepted by the deterministic resize script.
- Keep the image editorial, credible, and tied to the news angle.
- Do not add the WCB website logo. News/cover routes do not use Logo Script; the generated PNG moves through `RESIZE_SCRIPT` before Agent06.
- Do not invent facts, numbers, claims, screenshots, people, locations, or broker actions absent from the brief/source.
- If visible text is requested, preserve approved wording and language exactly. Do not translate unless explicitly approved.
- If imagegen returns more than one image, or one canvas that contains multiple candidate versions, do not choose between them and do not save or stage any of them. Return `GENERATION_COUNT_BLOCKED`; a retry must be a fresh `DELTA_RUN`, not a second call in the same station run.

## Handoff

Write `production-manifest.json` and `preflight-manifest.json` only under
`jobs/News Cover Producer/Report/{job_id}/`. The canonical `station-result.json`
and state advance are created together through `scripts/wcb_commit_handoff.py`.
The PNG output directory must contain PNGs only. The production manifest includes
`job_type`, `required_outputs`, `on_image_language`, `text_render_method`,
`files_created`, `source_alignment_notes`, `blocked`, `next_action`, and this exact
accounting object for every required prompt:

```json
"generation_accounting": {
  "Prompt1": {
    "imagegen_calls": 1,
    "returned_images": 1,
    "preview_created": false,
    "alternate_created": false,
    "multi_candidate_canvas": false,
    "single_full_frame": true,
    "output_file": "Prompt1.png"
  }
}
```

Before resizing, run:

```text
python3 scripts/wcb_preflight.py --job-id {job_id} --stage Agent05 --dir "jobs/News Cover Producer/output/{job_id}" --job-card {job_card} --production-manifest "jobs/News Cover Producer/Report/{job_id}/production-manifest.json" --manifest "jobs/News Cover Producer/Report/{job_id}/preflight-manifest.json" --allow-any-size
```

Do not hand off unless this preflight returns `PASS`.

Commit Agent05 once with `scripts/wcb_commit_handoff.py` and
`next_station: RESIZE_SCRIPT`. Then run
`scripts/wcb_resize_reframe.py` once, passing every required generated PNG as a
source/prompt pair. Example for one prompt:

```text
python3 scripts/wcb_resize_reframe.py --job-id {job_id} --job-card {job_card} --source "jobs/News Cover Producer/output/{job_id}/Prompt1.png" --prompt Prompt1
```

For multiple prompts, repeat `--source ... --prompt PromptN` in the same command.
The script writes/stages the normalized PNGs and canonical `RESIZE_SCRIPT`
result. Advance that deterministic result once, then wake Agent06. The receiver
does not advance again. Never start Logo Script, place the WCB website logo,
poll, or leave a silent intermediate PASS after a commit/wake failure.
