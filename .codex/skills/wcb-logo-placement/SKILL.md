---
name: wcb-logo-placement
description: Deterministically place the WCB website logo on job-scoped Prompt PNGs with the root Logo Script; use for WCB logo placement, logo-only jobs, Logo Script maintenance, or compatibility calls that formerly targeted Agent03.
---

# WCB Logo Script

Agent03 is retired. Logo placement is a deterministic PIL/Pillow operation owned by `scripts/wcb_place_logo.py`.

## Required Inputs

- `--job-id`
- the authoritative job-scoped `--job-card`
- `jobs/Logo Placer/input/{job_id}/Prompt{number}.png`
- real `assets/Brand Logo/Logo WCB.png`
- `family_by_prompt` and `logo_next_station` in the job card

## Run

```bash
python scripts/wcb_place_logo.py \
  --job-id {job_id} \
  --job-card 'jobs/Project Manager/Report ประจำวัน/{job_id}/job-card.json'
```

The script must perform input preflight, transparent-padding crop, canonical Family placement, output verification, checksum, idempotency, compact manifest/result creation, and next-station staging in one call.

The caller must already have advanced the routed `RESIZE_SCRIPT` result to
`LOGO_SCRIPT`. After this script returns, the caller advances
`jobs/Logo Placer/output/{job_id}/station-result.json` and wakes the station named
by that result. The receiver validates without advancing. A Logo Script result
must never be folded into the producer result or left unadvanced.

## Outputs

- `jobs/Logo Placer/output/{job_id}/Prompt{number}.png`
- `jobs/Logo Placer/output/{job_id}/logo-placement-manifest.json`
- `jobs/Logo Placer/output/{job_id}/station-result.json`
- the same PNG set staged to the routed next station

Do not search prompts outside the job, create revision/candidate names, write flat output, redraw the logo, guess Family, or visually approve the safe zone. Agent04 remains responsible for final visual logo/safe-zone QC.

The legacy skill-local script is a compatibility entrypoint to the root CLI and must not contain a second placement implementation.
