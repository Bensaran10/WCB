---
name: wcb-news-context-qc
description: "Use when acting as WCB Agent 07 News Context QC: compare WCB news images with headline, lead, brief, and source/evidence to verify the image communicates the same editorial direction without exaggeration or unsupported claims."
---

# WCB News Context QC

Use this skill only for Agent 07. It applies to news/editorial jobs or explicit context-QC requests.

## Read

- Current job card and latest station result.
- Images staged in `jobs/News Context QC/input/{job_id}/`.
- Headline, lead, news brief, source/evidence included in the job package, and prompt intent.
- Any Language QC result when visible text exists.
- `qc-fact-sheet.json` from Agent06 when present. Trust its matching-checksum
  language facts; do not perform another language transcription.

## Inspect

Open the actual image files and compare them to the news context.

Check that the image:

- Communicates the same event, topic, risk level, and editorial angle as the news.
- Does not exaggerate, sensationalize, imply causation, or add unsupported claims.
- Does not show the wrong broker, person, country, platform, license, currency, or market symbol.
- Uses mood and symbolism suitable for the news type, such as regulation, market movement, platform update, warning, analysis, or company announcement.
- Keeps evidence/source visual elements faithful and not misleading.
- Does not require raw data files. Raw data is normally not sent into the factory; absence of a raw-data file is not a blocker by itself.

## Decide

- `CONTEXT_PASS`: image direction matches the news direction supported by prompt, notes, brief, staged image, and prior fact sheets in the job package.
- `CONTEXT_REGENERATE_BRIEF`: image direction is fixable; provide exact visual delta and source reason.
- `CONTEXT_BLOCKED`: prompt/notes/brief/fact sheets in the job package are insufficient or conflicting, or the image adds unsupported claims beyond those materials. Do not use missing raw data alone as the reason.

Do not generate/edit images, rewrite the article, perform language QC, or approve
final visual quality. Stage the PNGs, call `scripts/wcb_commit_handoff.py` once,
and wake the routed station. The receiver validates without advancing. Any
stage/commit/wake failure is `HANDOFF_BLOCKED`; never leave a silent PASS.
