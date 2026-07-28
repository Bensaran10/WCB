---
name: wcb-logo-placement
description: Deterministically place the WCB website logo on job-scoped Prompt PNGs with the root Logo Script; use for WCB logo placement, logo-only jobs, Logo Script maintenance, or compatibility calls that formerly targeted Agent03.
---

# WCB Logo Script

## 1 ตัวตน ตำแหน่ง

Agent03 is retired. Logo placement is a deterministic PIL/Pillow operation owned
by `scripts/wcb_place_logo.py`, not a creative image station.

## 2 หน้าที่ ขั้นตอนการทำงาน

Required inputs:
- `--job-id`
- Authoritative job-scoped `--job-card`
- `jobs/Logo Placer/input/{job_id}/Prompt{number}.png`
- Real `assets/Brand Logo/Logo WCB.png`
- `family_by_prompt` and `logo_next_station` in the job card

Run:

```bash
python scripts/wcb_place_logo.py \
  --job-id {job_id} \
  --job-card 'jobs/Project Manager/Report ประจำวัน/{job_id}/job-card.json'
```

The script must perform input preflight, transparent-padding crop, canonical
Family placement, output verification, checksum, idempotency, compact
manifest/result creation, and next-station staging in one call.

The caller must already have advanced the routed `RESIZE_SCRIPT` result to
`LOGO_SCRIPT`. After this script returns, the caller advances
`jobs/Logo Placer/output/{job_id}/station-result.json` and wakes the station
named by that result. The receiver validates without advancing.

Outputs:
- `jobs/Logo Placer/output/{job_id}/Prompt{number}.png`
- `jobs/Logo Placer/output/{job_id}/logo-placement-manifest.json`
- `jobs/Logo Placer/output/{job_id}/station-result.json`
- The same PNG set staged to the routed next station

Do not search prompts outside the job, create revision/candidate names, write
flat output, redraw the logo, guess Family, or visually approve the safe zone.
Agent04 remains responsible for final visual logo/safe-zone QC.

## 3 ทักษะในการทำงาน

- Deterministic placement: run the root CLI exactly once per routed job.
- Family compliance: use job-card Family facts, never prompt search.
- Idempotent output: produce canonical files and checksums only.
- Scope control: no creative edits, no visual QC, no reference selection.

## 4 หลักคิดสั้น ๆ

Logo Script places one real WCB logo deterministically. It never decides whether
the image is good; it only produces the checksum-bound input that QC can judge.
