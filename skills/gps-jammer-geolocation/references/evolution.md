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

## 17 November 2026 (later): review, one labeller, one fitter, tests against known sources

- A review of the skill against the code, the data and the literature found six flaws and five gaps
  (`review/gps-jammer-geolocation-2026-11-17/REVIEW.md` in the repository). The user asked for all of them to be fixed
  and the method then tested against sources whose position is known.
- **Labelling** (`label_snapshots.py`, rewritten; `label_state.py` merged into it):
  - Per-block cohorts dropped every aircraft that was already jammed (0 of 92 carried over on 9 Nov). Now one file per
    event; an aircraft is eligible once it has shown good quality and stays eligible.
  - Overlapping blocks counted snapshots twice (45 of 143 on 8 Jun). No blocks now.
  - Bug: `(seen_pos or 99) < 10` treated a position age of exactly 0 as stale, censoring about 10% of healthy rows.
    Censoring on 9 Nov fell from 15% to 2%.
  - Jammed aircraft keep reporting speed and track (94 of 94 on 9 Nov). They are now placed by dead reckoning with the
    miss at the next good fix spread in time. Hold-out error for 12-24 minute gaps: median 0.02-0.14 NM, against
    0.5-11 NM for the straight line used before. Where there is no speed and track, a cubic through the end-point
    velocities (1.7-5 NM) replaces the straight line (4-11 NM). `position_holdout.py` measures this per event.
  - Entries, exits, switch-on and switch-off times, and the recovery lag are written out. On 9 Nov aircraft recovered a
    median 34 s after switch-off (18 s after allowing for sampling). Rows in the last median-lag seconds before a
    recovery are flagged and left out of fits.
- **Checkpoint A: the old models on the new labels.** The nine UK best fits moved 0-13 NM (median 4 NM) and all stayed
  inside their old regions; model preference did not change. So the labelling flaws had not moved the reported
  positions much.
- **Model** (`source_fit.py`, new): reach is the smaller of a power limit (soft edge in log distance) and the radio
  horizon (with an edge fraction and a source height, or terrain line of sight from `terrain.py`), a jammed share, one
  weak sector, a background rate, and optionally shares by aircraft type. All of it is profiled at every grid cell, so
  the horizon-edge and distance models are two corners of one family and there is nothing to choose by hand.
  On 9 Nov it lands on the same cell as the old edge fit (54.65N 5.05E, edge 0.94, weak sector 0-90 degrees) and adds a
  power roll-off (reach 250 NM, implied 130-1,300 W).
- **Calibration**: simulations run on the real tracks with one susceptibility per aircraft, measured flicker (isolated
  blips only: 1.5% on 9 Nov, not the 6-10% counted before), recovery lag, hold-out position error on jammed rows only,
  and an edge blur estimated from approaching aircraft just beyond the edge (0.2% on 9 Nov, not the 3% assumed before).
  Each simulation is refitted with the whole family.
- **Mistake caught: with the model taken as exactly right, the 95% region for 9 Nov was one 3 NM grid cell.** The
  earlier regions were wide only because their simulations were noisier than the data. The calibration now adds model
  error by default (`--ripple 2.0 0.02`: jammer power varying with bearing by 2 dB per harmonic, horizon fraction by
  2%). Those two numbers are judgment. 9 Nov with them: 270 sq NM.
- Memory: nine calibration workers at up to 3 GB each pushed a 36 GB machine into compression. Histograms are now
  built a few hundred cells at a time (about 1 GB per worker).
- **Independent code review** (Codex; `review/gps-jammer-geolocation-2026-11-17/codex/`): 17 findings, 12 fixed. The
  ones that mattered: the Newton solver for the jammed share could stop short of convergence; simulations refitted
  with the true cell forced into the search, so they found the truth more easily than a real fit would; step reaches
  fell between distance bins; the labeller's bounding-box test used MLAT positions; a "reported position" fallback
  could place a jammed aircraft from its own bad position (removed). Regions changed more than best fits.
- **Mistake caught: regions included cells that had only been scored on the coarse grid.** The fine search now covers
  every cell within a margin set from a pilot run of simulations (`refine_margin`). This made each calibration about
  three times slower (30 to 60 minutes with 5 workers).
- **Mistake caught: the automatic time window dropped most of an event when a switch-on was missed.** It now leaves
  out only the time between a detected switch-off and the next switch-on.
- **Terrain did not work for regions.** With the source on each cell's highest ground and a hard line-of-sight test,
  White Sands calibrations gave a cutoff of 0 (a one-cell region), and once the simulated jammer was allowed a
  neighbouring cell's terrain, a cutoff near 3,000 (the whole grid). `--terrain` stays as an experimental option; use
  `--source-heights` on land.
- **A soft terrain model (19 November) fits better but still gives no usable region.** `terrain.horizon_fraction`
  puts each aircraft on the smooth-earth scale from the angle a ray must bend over the terrain, so the fitted edge
  works as before. Three forms were tried on White Sands 26 June. Leaving out all ground within 10 km made a hill
  appear and vanish between neighbouring cells (cutoff 2,639, region 48,900 sq NM). Tapering that ground, averaging
  each cell's horizon over 3 x 3 cells and giving the simulated jammer the exact horizon of one neighbouring cell
  gave a cutoff of 1,551 and 23,200 sq NM (smooth earth: 176 and 1,250). The remaining cause is physical: a jammer
  3 NM east of the best cell sees about 350 more observations past a mountain, 298 of them one aircraft over
  El Paso. No blur of the edge covers a
  difference that large.
- **Tests against known sources** (`~/src/gps-jammer-validation/REPORT.md`; summary in `method.md`). No event had a
  surveyed emitter that affected enough aircraft, so the tests were NOTAM centres, repeat nights, independent
  findings and simulated jammers unlike the model. Main results: right area for a strong jammer (simulated truth
  inside the region 95% of the time, best fit within 8 NM median); regions somewhat too small for weaker ones (82% and 88%); 37%
  with two emitters.
- **Mistake caught late: the weak sector can act as a beam, and the region does not cover that.** Refitting with no
  sector moved the best fit 20-65 NM on five of seven events, outside the region on four. At Fort Irwin (24 July 2026)
  a share map shows a band of affected aircraft running 160 NM east from the NOTAM centre: one burst was fitted 4 NM
  from the centre with the sector as a beam, the other 76 NM down the band. For 23 July 2026 the new best fit is 56 NM
  from the old one for the same reason. `run_event.py` now runs the no-sector fit, `share_map.py` shows the footprint
  with no model, and the reporting rules say to give both positions.
- **Checkpoint B: the new model on the nine UK events.** 9 Nov stayed within 5 NM of the earlier horizon-edge fit.
  23 Jul moved 56 NM and 8 Jun 43 NM (sector cases; their old and new regions do not overlap). The weak events moved
  19-66 NM and their regions grew from 130-1,500 to 4,000-14,000 sq NM. 28 Aug turned out to have 35 affected rows.
  So the earlier regions for weak events were far too small, as the review suspected.
- **White Sands, five nights**: three strong nights agreed within 12-24 NM of each other but sat 40-46 NM from the
  NOTAM centre, which was outside the region on two of them. Region sizes ranged from 1,250 to 15,300 sq NM on similar
  nights (13,700 after the search fix of 18 November, below). Long events also showed that memory grows with rows times cells: over 3 GB per worker, and the machine went
  deep into swap. `--stride 4` is the remedy for long events.
- Not built from the plan at this point: a likelihood term for entries and exits (built the next day, below), and
  type classes as a default (`--classes` is untested across events).

## 18 November 2026: entries and exits in the likelihood

- **What was built.** `source_fit.py --transitions entries|both` scores each entry (and exit) by how much the model's
  signal weight changes between its two rows, and adds that to the snapshot likelihood. The jammed shares and the
  sector play no part in it.
- **What the first run showed.** About 60% of real entries and exits happen well inside the footprint: receivers
  drop out and recover there. Simulated ones would all be edge crossings. So the simulations now plant as many
  unexplained brackets as the real fit has, and the output compares real and simulated scores at the fitted position.
  This is the same trap as the crossing lesson from early November (a calibration is only valid if it reproduces the
  whole selection).
- **Result on 14 events** (after the review fixes below). Best position unchanged on 10; the four that moved were
  near-ties. Six regions within 10% of their old size, seven larger, one smaller. The two regions that had been
  suspiciously small grew most (8 Jun 210 to 629 sq NM; Fort Irwin burst B 132 to 4,619 sq NM, and its position
  moved 90 NM to about 10 NM from burst A's). With more than 100 entries and exits, they alone put the source 4 to
  37 NM from the combined fit.
- **Decision.** Off by default. `run_event.py` refits with it as a check, next to the no-sector fit. The hope that it
  would tighten positions was wrong.
- **Review (Codex, the same day).** Three defects fixed: exit brackets could start after the aircraft had already
  left (the recovery-lag allowance was taken from the first healthy row, not the last affected one); simulated
  position error was applied to the snapshot rows but not to the rows of a bracket; and the full real count of
  unexplained brackets was planted on top of those the simulated labels already produced. The review also showed that
  the write-up overstated two things, now corrected: unexplained brackets are not neutral (many score above the floor
  for other positions), and a fit that moves when the term is added shows the position is fragile, not which answer
  is right. All 14 calibrations were run again. Ten were unchanged in substance. Four changed: Fort Irwin burst A's
  region went from 23% smaller to 11% larger, Wales 20 Aug moved 35 NM, White Sands 26 Jun moved 18 NM, and 7 Nov
  burst B lost its three exits and with them a 61 NM move. Lesson: the first table looked settled and was not. A
  term this sensitive to its own extraction rule should not be read event by event.
- **Mistake caught: the fine search could still fall short of the cutoff.** The margin that chooses cells for the fine
  fit comes from 20 pilot simulations, before the cutoff is known. On White Sands 1 Jul the cutoff came out above it
  (775 against 614), so 429 of the region's 2,027 cells carried coarse-grid scores. The simulations had the same
  gap: a true cell the search never reached was scored from its coarse cell, and those were the simulations that set
  the cutoff. Now a simulation scores an unreached true cell exactly (for the deficit only; it does not join the
  search), and after calibration the real fit is repeated out to 1.3 times the cutoff (`region_refine_margin`).
  Rerun: cutoff 707, region 13,669 sq NM (was 15,310). No other event of the 14 was affected.

## 19 November 2026: pattern tests on entries and exits, soft terrain

- **Pattern tests on entries and exits.** Most entries and exits were not crossings of the edge, and the only guard
  was a time window round each switch the labeller detected. Two tests that need no jammer position were added
  (`--entry-filter pattern`, now the default): no other jammed spell on the same aircraft, and not surrounded by
  aircraft jammed at the same moment. A statistic on how much of the jammed population changed at once separated
  nothing and was dropped. Across 13 events the tests kept 704 of 1,132 entries and exits; the share at the fitted
  edge rose from 38% to 51%. Regions did not tighten (70,400 sq NM in total against 76,500 unfiltered and 66,600 with
  no term), and the two that shrank lost coverage. One move caused by the unfiltered term went away. The
  time-shifted version of the surrounded test did not catch the stragglers after a known switch-on, so the switch
  guard stays. Lesson: cleaner entries and exits are still the same labels the snapshots use.

## 20 November 2026: viewsheds from entry points, receiver reaction time

- **Idea.** Use terrain from the aircraft's side: at an entry the jammer stands on ground the first jammed position
  sees and the last healthy position does not. A viewshed from the aircraft tests every terrain cell as a site, and
  the slivers of all entries are stacked. This avoids the two things that sank the soft terrain model: the 3 NM grid
  of sites, and aircraft that were never jammed.
- **Reaction time.** Measured at 9 switch-ons and 8 switch-offs on 6 events: 63% of receivers fail in the same
  16 s snapshot and 22% fail 16 to 100 s later; 95% recover within 32 s of the peak. A delay shared by all receivers
  cannot be seen. The entry brackets in `source_fit.py` allow for none of this (exits do allow for recovery lag).
- **Result at White Sands: a small terrain signal.** With each entry started one row (32 s) earlier, the three large
  nights each peak within 2 NM of 33.48N 106.74W, and the stack (47 entries) is higher than all 40 runs with the
  aircraft moved 18 to 60 NM over the wrong terrain (median 36, highest 46). With 0, 2 or 3 rows it is first or second
  of 41 at the same place. The peak is 17 NM north-west of the NOTAM centre; the smooth-earth fits are 40 to 46 NM east and north-east of it.
- **Limits.** The margin is small. 62 of the 68 entries under the peak come from one side. Most entries (174 of 242)
  are not explained. Nothing is calibrated, so there is no region.
- **Mistakes caught.** (1) The same aircraft at shuffled times made the peak look like a strong detection; that null
  only shows that entries bunch on airways. Moving the real entries over the wrong terrain is the null that tests
  terrain. (2) The first wrong-terrain test used 12 offsets and no reaction-time allowance, and the idea was written
  off as a failure. Forty offsets and the allowance reversed that. A null needs enough runs to rank against.
- **Every snapshot (16 s).** With no allowance there is no signal (10 of 40 wrong-terrain runs as high). With the
  window opened to 32, 48, 64 and 80 s before the first jammed snapshot the peak is at the same place and 1, 0, 0 and
  0 of 40 wrong-terrain runs are as high. Aircraft came into view of the peak about 20 s before the first jammed
  snapshot, so a receiver took roughly 10 to 15 s to fail.
- **Calibration by simulation.** A jammer planted on open flat ground is found within about 1 NM. One planted on rough
  ground is missed, by up to 146 NM, because the antenna is not on the cell's highest ground. The region from the
  cutoff is 1 or 2 cells and holds the truth 42% to 90% of the time at other flat sites and never at rough ones. So
  the stack gives a candidate, not a region, and does not rule out a site on rough ground.
- **The same allowance in the fitter** (`source_fit.py --entry-back`, off by default): no effect on any of 13 events.
  On a smooth earth the edge is blurred by more than an aircraft flies in one row.
- Not added to the skill. Scripts are in the validation project (`scripts/viewshed_*.py`, `scripts/reaction_times.py`).

## Open questions

- How should a directional jammer be handled? Options: simulate beams in the calibration so regions stretch along the
  beam; or fit a beam explicitly and profile its direction and width.
- Terrain: the soft model (19 November) gave no usable region. Viewsheds from entry points (20 November) gave a small
  signal at White Sands once entries allowed for receiver reaction time. Simulation shows it cannot yet give a region (see above).
- The stack needs a way to handle rough ground (several antenna heights per cell, or a finer elevation grid) before
  it can be calibrated, and a test on an event where the site is known.
- Can entries and exits decide between the with-sector and no-sector positions? An uncalibrated comparison gave an
  answer on 7 of 17 fits.
- Do aircraft types differ enough across events (71 of 71 narrow-bodies against 9 of 13 wide-bodies on 9 Nov) to make
  `--classes` the default?
- Is there any event with a surveyed emitter and enough traffic? Denver in January 2022 predates the snapshot archive.
- Why does `default.traces` undercount small events?
- Would OpenSky data fill the gaps in ADSBX coverage, for example on 4 January 2024?
