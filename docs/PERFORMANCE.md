# Run time: where it goes, whether it is reasonable, what was made parallel

Measured 2026-12-05 on the development laptop (16 logical CPUs, home broadband). The USGS point service was slow
that day (20-30 s per call, some HTTP 504s). That made the problem visible, and the numbers below include it.

## 1. How to read a profile

Every `generate` writes:
- `output/<id>/profile.json`: seconds per stage, sub-stages, HTTP calls per host (cache / network / failed,
  retries, back-off slept, MB);
- `output/profile_report.md`: one block per site in that run, each top-level stage checked against a budget.

`python -m da.cli profile` rebuilds the report from every site's last `profile.json`.

Two clocks:
- **Stage seconds** are wall time.
- **HTTP network seconds** are the sum of call times. Calls that run in parallel overlap, so this sum can exceed the
  stage's wall time.

Sub-stages marked `[parallel]` ran at the same time as their siblings. The parent stage's time is the slowest of
them, not their sum.

**Cold** means the API answers were not cached (first run of a site, or `--mode refresh`). **Warm** means every
answer came from the cache (a re-run, or `--mode offline`).

## 2. Before and after

### Cold run (all data fetched live)

| Site | Parcels | v0.5 | v0.5.1 | Where the v0.5 time went |
|---|---:|---:|---:|---|
| 36565 (Sioux City) | 0 | 152 s | **20 s** | USGS grid: 68 point calls, 128 s |
| 35482 (Council Bluffs) | 20 | 689 s | **63 s** | USGS: 87 point calls, 3,007 s of call time, 42 retries, 4 failures, slowest call 93 s |
| 43986 (Oakland) | 305 | not run to the end (stopped) | **66 s** | USGS: about 440 point calls at 20-30 s, 8 at a time; estimated 20-40 min |

The cold v0.5.1 run for 43986, by stage:

| Stage | s | Comment |
|---|---:|---|
| fetch all sources (parallel) | 15.7 | the slowest of 10 parallel jobs: USGS grid batch 15.7 s; FCC file 7.8 s; ArcGIS layers 0.7-3.0 s each |
| per-candidate height | 40.7 | 3 USGS batch requests (~13 s each): first round, then the points that moved after a height change |
| analyse parcels | 0.2 | |
| maps | 6.1 | |
| report | 3.0 | 305 parcels |
| **total** | **66** | 85% of it is waiting for USGS |

### Warm run (`--mode offline`, all six sites)

| Site | Parcels | Total s | Maps s | Report s |
|---|---:|---:|---:|---:|
| 35820 | 39 | 6.0 | 4.4 | ~1 |
| 34659 | 37 | 5.5 | 4.1 | ~1 |
| 35482 | 20 | 6.2 | 4.8 | ~1 |
| 37954 | 93 | 7.2 | 5.2 | ~1.5 |
| 43986 | 305 | 11.1 | 6.5 | ~3 |
| 36565 | 0 | 6.2 | 4.7 | ~0.5 |

A batch of all six: **44 s serial, 29 s with `--jobs 4`**. With warm data, each worker process spends a few
seconds importing matplotlib and the other libraries. Cold sites spend most of their time waiting on the network,
so `--jobs 4` runs close to four times faster.

## 3. Is each stage's time reasonable?

| Stage | Budget warm / cold | Assessment |
|---|---|---|
| Setup (knowledge base + quote check) | 3 / 3 s | 0.1 s. Reasonable. |
| Fetch all sources | 3 / 45 s | Cold 15-20 s. That is the USGS batch (14-18 s) or the FCC file (38 MB, about 8 s); the 8 ArcGIS layers take 1-3 s each. Reasonable; the time is the publishers' response time. |
| Analyse parcels | 5 / 5 s | 0.2 s for 305 parcels. Reasonable. |
| Per-candidate height | 2 / 60 s | Cold about 40 s for 3 USGS round trips. Each re-test round depends on the previous round's answer, so the rounds cannot be merged. Acceptable. |
| Maps | 10 / 30 s | 4-6.5 s for 9-10 maps, about 0.5 s each. This is now the largest share of a warm run (60-75%), but in absolute terms it is small. |
| Report (.docx) | 5 / 5 s | 0.5-3 s; grows with parcel count. Reasonable. |

The one stage that was not reasonable was USGS elevation in v0.5: 85-97% of a cold run. It was 68-440
sequential-ish point queries to a service that answers one point in 1-30 s.

## 4. What was changed (v0.5.1)

| Change | Gain | Why it is safe |
|---|---|---|
| **USGS batch requests.** Grid and candidate points go to 3DEP ImageServer `getSamples`, up to 200 points per request. Already-cached points are reused. If a batch fails, its points fall back to EPQS, 16 in parallel. | 68-440 calls become 1-4 calls | Same 3DEP 1 m DEM. Checked on 100 cached EPQS points: identical to 0.01 ft. Real-data regression unchanged. |
| **Per-candidate height round by round.** All parcels advance one round at a time, and each round's new points go out as one batch. | 35482: 257 s → 39 s for this stage | Each parcel's own sequence is unchanged. Parcel statements on 43986, 37954 and 35482 are identical to before. |
| **All 10 sources fetched in parallel.** 8 ArcGIS layers, FCC ASR and the USGS grid run at the same time; evidence is registered afterwards in a fixed order. | Cold fetch waits for the slowest source, not the sum (estimated ~30 s serial → 16 s measured) | Evidence ids (E1, E2, ...) are identical to the serial run (checked on 43986 and 37954). One failure never cancels another. |
| **`--jobs N` runs sites in N processes.** The FCC file is downloaded once before the workers start. | A batch of cold sites: about N times faster | Results identical to serial (test). Each worker writes only its own site folder; cache writes are atomic. |
| **Refresh mode reads each query and download at most once per run.** | The 38 MB FCC file was downloaded twice per site | Found by the profile (two downloads in `data.fcc.gov`). |

## 5. Not made parallel, and why

- **Maps within one site.** Matplotlib's pyplot is not thread-safe, and drawing is CPU-bound, so threads would not
  help. Separate processes would each pay a 2-3 s import cost to save about 4 s, so the gain is small. In batches,
  use `--jobs` instead: it runs whole sites, maps included, in parallel.
- **Report build.** It is one Word document, written in order. It takes 0.5-3 s.
- **Re-test rounds.** Round 2 needs round 1's answers; that dependency is real.
- **Higher USGS concurrency.** The fallback uses 16 parallel calls. On 2026-12-05, 8, 16 and 32 parallel calls each
  took about 30 s of wall time and some returned HTTP 504. More calls only add load to a public service that is
  already struggling. The batch endpoint is the real fix.

## 6. Next candidates if time matters more

- Keep basemap tiles in a fixed folder on disk (`contextily.set_cache_dir`), so later runs and `--jobs` workers
  reuse them.
- Skip the 9 × 9 elevation grid when the ring is outside the covered county (it only feeds the terrain-range
  sentence).
- Draw maps at a lower DPI for drafts.
