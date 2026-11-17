# How the method has evolved

A working log of what changed in this skill, when, and why. The method is still changing. `method.md` holds the
current reasoning and worked cases; this file keeps the history, including what we got wrong. Add an entry whenever
the default changes, a script is added, or a case teaches something new.

## September 2026: logistic model with height (California)

- Cases: GPS-jamming bursts of 15–25 September 2026 around the Point Mugu Sea Range and China Lake.
- Model: logistic in fraction of each aircraft's radio horizon, with source height on a grid and a background floor
  (`fit_source.py`). Calibration by simulation with a random effect per route cluster, because textbook cutoffs
  under-covered (81% for a nominal 95%).
- Lessons: height is weakly identified; "elevated" can rest on a handful of aircraft (`lowcheck`); NOTAM centres were
  strongly rejected for Point Mugu; source areas shift between bursts. Two independent reviews.

## Early November 2026: horizon-edge model, ADS-B-only positions (9 November North Sea)

- Case: about 80 aircraft for 19 minutes over the southern North Sea, 9 November 2026.
- The logistic model with MLAT positions put the source at 54.25N 4.6E. A link-budget objection (a jammer reaching
  200 NM should reach the horizon) led to the horizon-edge model with a weakly jammed sector (`edge_fit.py`), which
  moved the fit about 29 NM to 54.65N 5.05E.
- MLAT positions of jammed aircraft were 50–190 NM wrong in the worst cases; positions became ADS-B only.
- Calibration became persistence-aware: each aircraft's state held through the burst, measured flicker, 3% horizon
  error. The 90% level under-covered (84%), so only the 95% region is reported.
- The new model was adopted after a candidate (a convoy) was known; the report said so.
- 12–13 November: horizon-crossing check (`crossings.py`) and burst finding (`find_bursts.py`); the skill packaged.

## 16–17 November 2026: distance model, blocks, NACp, model choice (UK triage)

- Task: decide whether 9 November was the first major un-notified GPS interference over the UK, and locate every
  jamming event the same way.
- 8 June 2026 (40 minutes, uneven) did not fit the edge model, and one 40-minute window gave a cohort that no longer
  matched the later minutes. We fitted a distance model (`P = sigmoid(a + b d)`, no horizon term) in 4 overlapping
  10-minute blocks, each with its own cohort, and calibrated it by simulation, holding each aircraft's state through
  each block. Mistake caught: the first calibration used a different snapshot offset from the fit (real-data deficit
  of -21); `distance_calibrate.py` now reads stride, offset and minimum altitude from the fit.
- The user made accuracy (NACp) the main measure: affected = healthy (NACp >= 8) then bad (NACp < 6).
  `label_snapshots.py --nacp-only` reproduces the labels used.
- All 9 UK fits (`run_blocks.py`) gave regions: 4 at sea, 3 mostly on land (2 of them the 2 bursts of 7 November)
  and 2 mostly at sea in the Bristol Channel. Three changed
  the report's story: two August 2025 days in Wales fitted the Bristol Channel, not Sennybridge; a "can't tell" event
  in September fitted at sea; an August event fitted near Caerwent.
- Model comparison on the same rows (`compare_models.py`): the distance model won on every weak event, the horizon
  model on 9 November. Using the distance model everywhere for consistency gave 9 November a precise-looking region
  that excluded the better model's position. Lesson: same procedure, model chosen per event by fit.
- Counts from HEXBIRD `default.traces` were lower than the snapshots' for small events (5 against 13 on 29 September);
  not explained yet.
- The skill was committed to the wiseman-skills repository (it had been untracked), then these additions were made.

## 17 November 2026: jamming that lasts hours (Baltic, comparison with Stanford)

- Case: Stanford's localisation of Baltic jamming (Inside GNSS, March 2024), 25 December 2023 15:00–16:00Z, using
  ADSBX snapshots for the same hour.
- The cohort labeller saw only 4–9 newly affected aircraft per block, because the jamming was on all the time.
  Added `label_state.py` (state at each snapshot, reported ADS-B positions) and `ok_set.py` (drop aircraft whose
  avionics always report poor quality). Without the filter, and with a large bbox, the fit ran to the grid edge.
- Our fits agreed with Stanford's first minimum (Gulf of Gdansk, within about 20 NM) and disfavoured the centre of
  their refined ellipse near Kaliningrad, except under cohort labels, whose region was wide. No aircraft flew within
  about 20–40 NM of the fits, so the east side is weakly constrained.

## Open questions

- Should the distance model have a background rate, so state labels need less filtering?
- How do the edge and distance models' calibrated regions compare when both are calibrated on the same events?
- Can calibration vary the model too, so regions cover model error (9 November showed this matters)?
- Why does `default.traces` undercount small events?
- Would OpenSky data fill the gaps in ADSBX coverage, for example on 4 January 2024?
