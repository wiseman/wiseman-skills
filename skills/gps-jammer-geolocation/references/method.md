# Locating a GPS interference source from ADS-B: method, lessons and interpretation

Developed on the California GPS-jamming bursts of 15–25 September 2026 (Point Mugu Sea Range and China Lake tests),
revised in early November 2026 on the 9 November North Sea burst (horizon-edge model, ADS-B-only positions), extended
on 16–17 November with a distance model for weak jammers, and rebuilt on 17 November 2026 after a review against the
code, the data and the literature: one labeller, one model family, a calibration that allows for model error, and
tests against sources whose position is known. `evolution.md` keeps the history. Sections marked "history" describe
earlier versions; their lessons still hold but their scripts are no longer the default.

## What the data can and cannot tell you

- The only direct observation is which aircraft lost GPS accuracy (and where they were) versus which did not.
  No direction-finding, no signal strength, no timing difference. The source position is inferred through a
  propagation model, never measured.
- The observable "affected" is an avionics state (ADS-B NACp or NIC), so receiver type, integration (GNSS/IRS
  hybrids), antenna placement and reporting behaviour all enter. Narrow-body airliners were jammed almost without
  exception inside the 9 Nov 2026 footprint (71 of 71); wide-bodies and business jets less often (9 of 13).
- A jammed aircraft usually stops sending positions but keeps sending altitude, ground speed and track. Its position
  can be reconstructed from those to a fraction of a mile. The positions some jammed aircraft still send, and MLAT
  positions, can be tens of miles wrong and are not used.
- Receivers take time to recover after leaving the jamming: a median of about 20–35 s in Europe (9 Nov, 23 Jul 2026),
  but in US data some aircraft stay degraded for many minutes. Aircraft entering are affected at once.
- A binary label loses little: laboratory tests (Liu 2026) found NIC 1–6 spans only 3–5 dB of jamming power.
- Report results as a fitted position and a region, and say what is measured and what is modelled.

## Pipeline

1. **Find bursts** (`find_bursts.py`): per-minute count of degraded aircraft above 8,000 ft among aircraft that
   reported NACp >= 9 that day, against a rolling 2-hour median. Label with NOTAM windows. A real transmitter switches
   on within seconds (10 aircraft within 1.7 s at 18:00:05.9Z on 22 Sep 2026).
2. **Get snapshots** from an ADS-B archive of ADS-B Exchange-style `aircraft.json` files (about 16 s cadence, ~560 KB
   each). Copy only the windows you need with `rsync --files-from` (split big lists with `split -l`, not `split -n`
   on macOS). Trace archives such as HEXBIRD's strip spoofed and frozen positions, so use the snapshots for labelling.
3. **Label** (`label_snapshots.py`): one file per event. Eligibility, measures, positions, transitions, switches and
   recovery lag are described in the script's docstring. Censoring is typically 1–4%.
4. **Measure position error** (`position_holdout.py`), **fit** (`source_fit.py profile`) and **calibrate**
   (`source_fit.py calibrate`); `run_event.py` does all four.

## The model (`source_fit.py`)

For a candidate source position, `P(affected) = bg + (1 - bg) * s * visible * soft(d / R)`:

- **visible**: the aircraft is within `e` times the radio horizon, `d < e * 1.2287 (sqrt(h_aircraft_ft) + sqrt(h_source_ft))`
  NM (4/3 earth). `e` is profiled from 0.80 to 1.10; values below 1 come from sea-surface reflection nulls and cold air,
  values above 1 from an elevated antenna. Source heights are tried from a list (`--source-heights`; give ground
  heights for a source on land). `--terrain` measures the horizon over a DEM (`terrain.py`) from an antenna above the average ground
  round each cell, but it is experimental: see "Tests against known sources".
- **soft**: `1 / (1 + (d / R)^kappa)`, the power limit. With free-space loss, reach goes as the square root of power,
  and receivers and antenna aspects differ by several dB, so the edge is soft in log distance. `R` runs from 15 to
  250 NM and "none"; `kappa` is 3, 6 or a step. The output gives the EIRP implied by `R` for a jammer-to-signal
  ratio of 20–30 dB at the reach, with a receive gain of -10 dBi towards the horizon: a plausibility check, not a
  measurement.
- **s**: the share jammed where the signal is strong, with a second share inside one bearing sector (15-degree steps,
  widths 60–180 degrees). The sector stands for a directional or masked jammer. With `--classes` the shares are
  separate for narrow-body, wide-body and other aircraft (not the default: tested on too few events).
- **bg**: the rate among rows the candidate does not reach.

All of these are profiled at every grid cell (coarse grid first, then every cell near the good coarse cells). `R = none`
is the old horizon-edge model; a finite `R` well inside the horizon is the old distance model; `best_by_family` reports
the best of each. Rows are every second instant (about 30 s), leaving out the time between a detected switch-off
and the next switch-on (`--window auto`) and the rows flagged as recovery lag. A switch-on that was not detected does
not shorten the window.

Physics: GPS arrives at about -128 dBm. Civil receivers lose tracking at a wideband jammer-to-signal ratio of about
30–35 dB, and integrity (NACp/NIC) degrades earlier, at perhaps 20–25 dB, as weaker satellites drop. Free-space loss
at L1 is 96.4 + 20 log10(km) dB, so doubling range costs only 6 dB. At 200 NM (370 km) a J/S of 20 dB needs only about
100 W EIRP even with the top-mounted aircraft antenna seeing the jammer from below at -10 dBi. So any jammer that
affects aircraft 150–250 NM away is limited by the radio horizon, not by power, and the jammed share should be flat
until close to the horizon. Two things trim the edge: sea-surface reflection cancels the direct signal at grazing
angles (for a 20 m antenna only in the last 1–2% before the horizon; for a 3 m antenna in the last 5–10%), and cold
air makes true altitudes lower than pressure altitudes. On 9 Nov the fitted edge was 0.94 of the horizon. A share that
falls steadily from the source out to each aircraft's horizon, which the logistic model allows, has no physical
basis: a power limit would cut off at a fixed distance, not a fixed fraction of each aircraft's horizon. Beyond the
horizon almost no aircraft are affected (0 or 1 of 130 to 497 per burst in September 2026; 0 of 372 on 9 Nov).

Diffraction: smooth-earth loss beyond the horizon at 1575 MHz is about 1.08 dB per km (ITU-R P.526 with k = 4/3),
roughly 2 dB per NM. A 20–30 dB margin reaches only 5–8 NM further. Ducting mostly helps receivers inside or under a
duct, not aircraft at FL200 and above. Neither is in the model.

## Entries and exits (`--transitions`, off by default)

The snapshot rows say which aircraft were jammed where. The moments an aircraft lost or regained GPS say where the
edge was, without using the jammed shares or the sector. They come from the same labels as the rows, so they are a
different feature of the same observations, not independent data. `--transitions entries` or `both` adds them to the likelihood.

- **What counts.** An entry is two healthy rows followed by two affected rows on one aircraft, each no more than 100 s
  from the next. Entries from 120 s before to 180 s after a detected switch-on are left out: those are the jammer
  switching on, not an aircraft meeting an edge. An exit (`both`) is two affected rows followed by two healthy rows,
  left out from 60 s before to 300 s after a switch-off. Receivers take time to recover, and the recovery happened
  somewhere between the last affected row and the first healthy one. So an exit's bracket runs from the first healthy
  row back to an affected row at least the 90th-percentile recovery lag (70 s when no lag was measured) before the
  last affected row. Exits whose affected run is shorter than that, or whose bracket spans a switch-off, are dropped.
- **Pattern tests** (`--entry-filter pattern`, the default; `none` turns them off). An entry counts only if the
  aircraft was not affected at any earlier time, and an exit only if it is not affected at any later time (an
  aircraft that goes in and out is flickering). An entry or exit is also dropped if the aircraft's healthy position
  is inside the outline of other aircraft jammed at the same moment at its altitude or lower (plus 2,000 ft), or of
  those jammed 150 s later (entries) or earlier (exits). Neither test uses a jammer position. On 13 events they kept
  704 of 1,132 entries and exits and raised the share at the fitted edge from 38% to 51% (75% on 9 Nov 2026). Regions
  did not tighten, and one move the unfiltered term had caused (White Sands 26 Jun, 18 NM) went away.
- **Score.** Each entry or exit is a bracket of two rows, one outside and one inside. It scores
  `log(B + floor * steps)`, where `B = max(0, w(inside row) - w(outside row))` and `w` is the model's signal weight
  (horizon times power limit) with hard edges blurred over `--entry-blur` (default 3% of the edge distance). The
  jammed shares and the sector do not enter. `--entry-floor` (default 0.02 per step) is what a bracket scores when no
  edge passes it. The scores are added to the snapshot log-likelihood.
- **Reaction time** (20 Nov 2026). At 9 switch-ons and 8 switch-offs with at least 15 aircraft, in 16 s snapshots: 63%
  of receivers failed in the same snapshot and 22% failed 16 to 100 s later; 46% recovered in the peak snapshot and
  95% within 32 s. A delay shared by all receivers cannot be seen that way. The viewshed test below can see it: at
  White Sands aircraft came into view of the stack peak about 20 s before their first jammed snapshot, so a receiver
  took roughly 10 to 15 s to fail. `--entry-back N` (default 0) starts each entry bracket up to N healthy rows
  earlier to allow for this. On 13 events it changed no best position with N = 1 or 2, and the entries at the fitted
  edge went from 177 of 414 to 172 and 168: the edge is blurred by 3% of distance (about 5 NM at White Sands), more
  than the 4 NM an aircraft flies in one 32 s row. Leave it off.
- **Most entries and exits are not explained by the fitted edge.** On 9 Nov 2026 that was 44 of 66 entries and 38 of
  70 exits: receivers drop out and recover inside the footprint. They score the floor at the fitted position, but not
  everywhere: 54 of those 82 score above the floor for some other position on the coarse grid, so they are not
  neutral.
  Simulated events would be far cleaner than that. So the simulations run the same extraction on the simulated labels
  (with the simulated position error on jammed rows), delay each simulated failure by the spread of real entries at
  switch-on, and then plant enough extra brackets, at random row pairs inside the simulated footprint, to bring the
  number the edge does not explain up to the real number. The calibration output compares, at the fitted position,
  how many real brackets the edge explains and the score they gain over the floor with the simulated ranges. Real
  values outside the range mean the simulated entries and exits are not like the real ones, and the region should
  not be trusted.
- **Output** (`transitions` in the profile): counts, the share at the fitted edge, and the best position three ways:
  rows only, entries and exits only (coarse grid) and combined.

What it did, 18 Nov 2026, on 14 events calibrated with and without it (`REPORT.md` in the validation project has the
table):

- These are the runs made after the review fixes described under Limits. The first runs differed on four events.
- The best position was unchanged on 10 events. It moved on Fort Irwin burst B (90 NM), Wales 20 Aug 2025 (35 NM),
  White Sands 26 Jun (18 NM) and 8 Jun (12 NM). All four were near-ties: the old position scored 0.3 to 3.6 below the
  new one, against cutoffs of 22 to 352.
- On 7 Nov burst B no entry or exit was usable (six exits too short, six entries at the switch-on), so the term did
  nothing.
- Six regions stayed within 10% of their size. Seven grew: Fort Irwin burst B from 132 to 4,619 sq NM, 8 Jun from 210
  to 629, White Sands 26 Jun from 1,248 to 3,442, Wales 20 Aug from 4,245 to 7,046, and White Sands 30 Jun, Wales
  22 Aug and Fort Irwin burst A by 11% to 20%. One shrank: 29 Sep by 18% (10 affected aircraft). The well-located
  fits (9 Nov, 23 Jul, Kaliningrad) changed by 2% to 8%.
- The two regions that had been suspiciously small (8 Jun and Fort Irwin burst B, both resting on the sector) are the
  two that grew most. Fort Irwin burst B's best position moved to about 10 NM from burst A's; they had been 76 NM apart.
- With more than 100 entries and exits, the position from them alone was 4 to 37 NM from the combined fit (9 Nov
  4 NM, White Sands 30 Jun 6, 23 Jul 14, White Sands 1 Jul 23, 26 Jun 37). Kaliningrad (93) was 9 NM away and Fort
  Irwin burst A (86) 42. With fewer than 50 it was 4 to 116 NM away. On White Sands 26 Jun it moved 26 NM when the
  exit rule was corrected and 11 exits dropped out, so it is not stable even with 236 of them.
- Under the richer simulator on 9 Nov (see the tests below) the region contained the truth 57 times in 60 with and
  without the term, and the best fit's distance from the truth was 7 NM (median) and 25 NM (95th percentile) with it
  against 8 and 27 without.

So the term gives a second estimate from a different feature of the labels. Where it disagrees with the snapshot fit
the position is fragile; the disagreement does not say which is right. It did not tighten any well-located fit,
which is why it is off by default and `run_event.py` runs it as a second fit.

Limits (several from an independent review, Codex gpt-6.1-sol, 18 Nov 2026). The review also found defects that were
fixed the same day: an exit's bracket could start after the aircraft had left (the lag was counted from the first
healthy row), a bracket could span a switch-off, simulated position error was not applied to bracket rows, and the
whole real count of unexplained brackets was planted on top of the simulated ones. The fixes changed four of the 14
results: Fort Irwin burst A's region went from 23% smaller to 11% larger, Wales 20 Aug and White Sands 26 Jun moved,
and 7 Nov burst B lost its three exits and a 61 NM move.

- The score is a heuristic objective, not a derived likelihood. A calibrated cutoff is valid only as far as the
  simulations reproduce how real entries and exits arise, and they do so only roughly: the planted brackets match the
  real ones in number, not in where they fall, how they cluster by aircraft, or how they depend on the labels.
- With the term on, the simulator also delays failures after entry. So a difference between regions with and without
  the term mixes the term and that change to the simulator.
- Simulated position error is one draw per aircraft from the hold-out table, the same for a row just after entry
  (where the real error is small) as for a row after minutes of dead reckoning.

Both terms assume a smooth earth, so their agreement does not rule out a shared terrain bias (White Sands).
The term is switched off with `--terrain`. The real score gain was inside the simulated 5% to 95% range on all 13
events that had entries or exits. Vertical rate is not used. Asking which of the with-sector and
no-sector positions the entries and exits alone prefer gave an answer on 7 of 17 fits (the sector position on 9 Nov,
23 Jul and White Sands 26 Jun; the no-sector position on four weaker events), but that comparison is not calibrated.

## Uncertainty

The likelihood is non-regular (edges, parameters at bounds) and the same aircraft appear in many rows, so textbook
cutoffs do not apply: in September 2026 they covered 81% for a nominal 95%. The region comes from simulation:

- Events are simulated on the real tracks from the best fit: one susceptibility per aircraft held through the event
  (so an aircraft is jammed wherever the signal exceeds its own threshold), flicker at the measured rate of isolated
  one-row blips, recovery lag drawn from the measured lags, the background rate, a per-aircraft horizon error estimated
  from how many approaching aircraft are affected just beyond the fitted edge, and position error on jammed rows drawn
  from the hold-out table. Each simulated event is refitted with the whole family, so the choice of model is inside
  the region. The 95th percentile of the deficit at the true position is the cutoff; fresh simulations check it.
- **Model error is added on purpose.** With the model taken as exactly right, the 9 Nov 2026 region was one 3 NM grid
  cell: the data are that informative, and the answer that sensitive to the model being right. So each simulated jammer
  also has power that varies with bearing (first and second harmonics, sd 2 dB each) and a horizon fraction that
  varies with bearing (sd 2%). A power difference between directions moves a power-limited fit by a share of the
  reach; a horizon difference moves a horizon-limited fit by a share of the horizon. The two numbers are judgment
  (antenna patterns of "omnidirectional" antennas on vehicles; refraction and temperature differences across a
  400 NM footprint). The tests below are the check on them.
- `goodness_of_fit` compares the observed maximum log-likelihood with the simulated ones. Observed far below the
  simulated range means the data have structure the model lacks.
- The older scripts' calibrations (route-cluster random effects in `fit_source.py`; persistence and 10% flicker in
  `edge_fit.py`; per-block states in `distance_calibrate.py`) gave wider regions for the wrong reason: their
  simulations were noisier than the data (3% horizon error against 0.2% measured; flicker of 6–10% against 1.5%).

## Tests against known sources (17 November 2026)

Full report: `~/src/gps-jammer-validation/REPORT.md` on the author's machine. No event had a surveyed transmitter
that affected enough aircraft, so these are weaker tests. Quote them when reporting a position.

| Test | Truth used | Result |
|---|---|---|
| Jammertest, Andøya, 10 Sep 2024, 100 W | Surveyed site | Cannot test: 14 aircraft passed 31-47 NM away in line of sight, none affected. About 10 aircraft in the area at a time |
| Fort Stewart (Jul 2026), Yuma | NOTAM centre | Too weak: at most 7-11 aircraft affected above 8,000 ft in 10 minutes |
| Fort Irwin, 24 Jul 2026, two bursts | NOTAM centre | Burst B 4 NM from the centre, but its region (132 sq NM) narrowly excluded it. Burst A 76 NM east; region 8,100 sq NM contained the centre. A share map shows a beam pointing east from the centre |
| White Sands, five nights, Jun-Jul 2026 | NOTAM centre | Three strong nights (98-119 aircraft) within 12-24 NM of each other, 40-46 NM from the centre; centre outside the region on two. Two weak nights (34-35 aircraft) 72-73 NM out with regions covering most of the grid |
| White Sands, 16 May 2025 (377 aircraft; best fit only) | Stanford's published estimate (another method, not a truth) | 50 NM from Stanford's estimate; 22 NM from the usual NOTAM centre. Same cell with and without a sector |
| Kaliningrad, 15 Apr 2025 | Okunevo, located by Polish researchers' direction finding in April 2025 (coordinates from a map) | Best fit 35 NM from it; narrowly outside the 2,800 sq NM region |
| 9 Nov 2026, North Sea | Sentinel-1 positions of a Russian convoy (a candidate, not a truth) | Best fit 13-16 NM from the ships, which sit on the edge of the 270 sq NM region: the cell holding two of them is inside, the cells holding two others just outside |
| 21-22 Nov 2026, northern Baltic, 15 fits over two days | NISAR interference blob on GPS L2, 22 Nov 02:51Z (a direct radio measurement, not a surveyed transmitter; no fit within 2 hours of it) | Best positions 9-55 NM from the blob centre, median 25 NM, most to its north-east. Centre inside 4 of 15 regions. The fit ending 3.7 hours earlier was 17 NM away with the centre inside its region; the next one, 2 hours later, 45 NM away with its region 24 NM short. A source moving at under 10 kt fits the blob and every region, so this does not test the regions |
| Simulated jammer unlike the model, on 9 Nov tracks | Simulated | Truth inside the region in 57 of 60 (95%); best fit 8 NM out (median), 27 NM (95th percentile). One position and one evening's traffic |
| The same with a second emitter 20-60 NM away | Simulated | 37%; best fit 21 NM out (median), 45 NM (95th percentile) |
| The same on Kaliningrad tracks | Simulated | 82%; 17 and 56 NM |
| The same on a weak White Sands night (run on the terrain calibration, later found unusable) | Simulated | 88% (does not test the final method); 81 and 142 NM |
| Refit with no weak sector, 17 fits | Agreement between two defensible models | Best fit moved 20 NM or more on 12 (up to 90 NM); outside the region on 5, including the three smallest regions |

What to take from this:

- The simulated tests reuse the real event's cutoff and take the selected rows as given, so they are sensitivity
  tests, not coverage of the whole procedure, and each rests on 60 simulations at one position.
- **A strong, roughly even jammer with 100 or more affected aircraft**: in the one simulated case the best fit was
  within about 10 NM (median) and 30 NM (95%) and the region was about right. No real event confirms this.
- **A directional jammer**: the position along the beam is weak, and the region does not show it. The sector in the
  model can act as a beam (jammed share near zero outside it) or as a shadow. Always look at `share_map.py` and the
  no-sector fit. If the footprint is one-sided or a band, give both positions and say the answer is no better than
  the distance between them. Their union is not a calibrated region. A better fit with a sector is not evidence of
  a directional jammer: the no-sector model is a special case, and the position cutoff is not a test for a sector.
- **More than one emitter**: the region is wrong more often than right. Run `source_fit.py two-source`, but it has
  been tried on one event only.
- **Fewer than about 40 affected aircraft**: regions of thousands of square nautical miles, and best fits 20-70 NM
  from where another defensible model puts them.
- **Mountains**: at White Sands three nights were displaced the same way by 40-46 NM from the NOTAM centre. Whether
  that is the emitter's real position or a systematic error is not known. On the two strongest nights the data fitted
  better than 95% of the simulations, so the simulations do not behave like the data there.
- **Region size is unstable** between similar nights (1,250 to 13,700 sq NM at White Sands), because the cutoff is a
  95th percentile of a long-tailed distribution from a few hundred simulations.
- **Terrain** (`--terrain`) gives no usable region. The first version (17 November) tested hard line of sight and
  its regions were one cell or the whole grid. The version of 19 November converts the angle a ray must bend over
  the terrain into a fraction of the horizon, tapers out ground near the antenna and averages each cell's horizon
  over 3 x 3 cells. On White Sands 26 June it fits better than a smooth earth (score -5,820 against -6,143), and the
  nights of 25, 26 and 30 June and 1 July land within about 4 NM of each other (33.50-33.55N 105.70-105.75W with
  the untapered form, 40 NM east of the NOTAM centre, antenna about 3,000 ft above ground). But the simulated cutoff is 1,551 (176 on a smooth
  earth) and the region is 23,200 sq NM, most of the grid. The cause is real terrain, not the hard cut: cells 3 NM
  east of the best fit see about 350 observations to the south, past a mountain, that the model's cell puts far
  beyond its horizon (0.43 of a horizon beyond the edge). 298 of them are one aircraft over El Paso at 11,400 ft. So in mountains the footprint depends on the transmitter
  site at a finer scale than the grid. The agreement between nights may be a real site or a high cell that attracts
  fits: the method cannot tell which. It also means the smooth-earth regions over such terrain are too small.
- **Viewsheds from entry points** (20 November 2026; scripts in the validation project, not in this skill). At an
  entry the jammer should stand on ground the first jammed position can see and an earlier healthy position cannot.
  A viewshed from the aircraft tests every 0.01 degree terrain cell as a site, so the 3 NM grid is not a limit and
  aircraft that were never jammed play no part. The ground that came into view at each entry is stacked over all
  entries. Results on the three large White Sands nights (242 entries kept by the pattern tests):
  - With no allowance for reaction time there is no signal. With the window opened to 32, 48, 64 and 80 s before the
    first jammed 16 s snapshot, the stack peaks at 33.48N 106.74W (17 NM north-west of the NOTAM centre, on flat
    ground) and each night peaks within 2 to 3 NM of it.
  - The test that matters is the wrong-terrain null: every aircraft moved by one offset of 18 to 60 NM, which keeps
    where entries bunch and puts them over the wrong ground. 1, 0, 0 and 0 of 40 such runs were as high as the real
    peak (39.8 against a median of 28.8 and a highest of 39.4 at 48 s). The same aircraft at shuffled times is not a
    valid null: it made the peak look four times chance, and that was the bunching.
  - The signal is small: about 33 of the 242 entries stand above chance, and 62 of the 68 entries under the peak
    come from the west and north-west.
  - Simulation (a jammer planted at a cell, entries made from the real tracks): on open flat ground the stack finds
    it within about 1 NM. On rough ground it misses by up to 146 NM (the NOTAM centre cell, a mountain cell),
    because the antenna is not on the cell's highest ground. The region from the simulated cutoff is 1 or 2 cells
    and holds the truth 42% to 90% of the time at other flat sites and never at rough ones.
  - So it gives a candidate, not a region, and does not rule out a site on rough ground. The candidate is outside
    the smooth-earth 95% region on all three nights, and so is the NOTAM centre. Nothing tested so far says which is
    right.
- **Changes from earlier results**: of nine UK events, 9 Nov stayed within 5 NM; 23 Jul moved 56 NM and 8 Jun 43 NM
  (both sector cases); the five weak ones moved 19-66 NM with regions several times larger than before, so the old
  regions were not robust to the model; 28 Aug has too little data to fit (35 affected rows).
- Not compared: Denver, January 2022 (the only published case with a truth held by the US DOT) predates the snapshot
  archive.

## Legacy models (history)

The historical scripts below are available in Git at `c3bacf6`. Use `source_fit.py` for current analyses.

- **Horizon-edge model** (`edge_fit.py`): `P = p_in` inside `m x horizon` (or `min(R, horizon)`), `p_shadow` in one
  sector, `p_out` beyond; closed-form rates; calibration with per-aircraft persistence. Default from early November
  to 17 November 2026.
- **Distance model** (`distance_fit.py`, `distance_calibrate.py`, `run_blocks.py`, `compare_models.py`):
  `P = sigmoid(a + b d)`, no horizon, no background, fitted in overlapping 10-minute blocks with per-block cohorts.
- **Logistic model** (`fit_source.py`): `P = e + (1 - e) sigmoid(a + b u)` inside the horizon, `u = d / H`, with source
  height on a grid; `lowcheck` forces the source to sea level and lists affected aircraft left beyond the horizon.

## The early November 2026 revision: what changed and why (history)

On 9 Nov 2026 (about 80 aircraft for 19 minutes over the southern North Sea) the logistic model with MLAT positions put
the source at 54.25N 4.6E. A link-budget objection (any jammer reaching 200 NM should reach the horizon), checks of the
data and two reviews moved it to 54.65N 5.05E, about 29 NM north-north-east. What the data showed:

- **The jammed share is flat to the edge, then drops sharply.** From the new best fit (outside the shadow sector):
  86–97% jammed out to 0.95 of the horizon, then 44%, 10% and about 0% by 1.05. From the old fit the share fell from
  96% to 36% between 0.7 and 0.9 of the horizon at every altitude, which no power limit produces.
- **One sector was weak.** 7–20% jammed at bearings 0–90 deg from the source against 77–97% elsewhere. The logistic
  model treated this as misfit; the edge model fits it as a shadow (directional or masked jammer).
- **Fit quality.** Pooled over 17 snapshots, the edge-plus-shadow model beat the logistic model by about 110
  log-likelihood units, and a horizon-form reach beat a fixed-distance reach by about 47 (both pooled, so only
  indicative).
- **Horizon crossings agree.** At the new fit, 14 of 15 aircraft that switched while climbing or descending did so at
  0.90–1.00 of their horizon; the 15th was in the shadow sector.
- **MLAT positions were unreliable.** Of 3,877 MLAT rows, the median was 0.9 NM off the aircraft's own ADS-B track but
  the worst were 50–190 NM off, many collapsed near 51.6N 1.9E. Removing them changed the logistic fit by only about
  5 NM, so the move north came mainly from the model, but bad positions can dominate a fit's preference between two
  candidate positions.
- **Location trades off against the edge.** Each 0.02 of the horizon moved the best fit 5–9 NM along a north-south line
  (edge 1.00 instead of 0.94: about 18 NM north). The calibration does not cover this model error; report it.
- **Disclose timing.** The new model was adopted after a candidate (a convoy) was known; the report said so.

## Interpreting results: lessons from September 2026

- **Height is weakly identified.** Raising the source mostly rescales `u`, which the slope absorbs; altitude variety
  partly breaks this. A coarse height grid gave false precision: a 0.05 deg / fine-height search moved a "5,000 ft is
  excluded" result inside the region. Always use the fine refinement and calibrated height cutoffs.
- **"Elevated" can rest on a handful of aircraft.** Run `lowcheck`: with the source forced to sea level, the Point
  Mugu fits moved inland (near Paso Robles; just inland of Point Mugu) and left 7–8 affected aircraft 6–93 NM beyond
  the horizon. Diffraction explains only the nearest one or two. Inspect those aircraft individually (sustained loss?
  same moment? stale or garbled positions?) and refit without them before calling a source airborne.
- **Controls matter and are imperfect.** One China Lake burst recovered the published NOTAM centre (0.6 units); the
  other missed by about 28 NM. NOTAM centres are nominal reference points, not verified transmitter positions. Height
  was unconstrained in both controls, so height inference is not validated by them.
- **Published NOTAM centres were strongly rejected** for Point Mugu bursts (9 to 59 log-likelihood units); the fitted footprints sat
  100+ NM north-northwest (off Big Sur and San Simeon) or near San Nicolas Island. Do not assume the NOTAM centre is
  the jammer.
- **Source areas shift between bursts,** even within a day. That fits a moving platform or several emitters; do not
  claim "moving" without a within-burst track. Minute-by-minute fits (`track`) scattered 60–100 NM with heights from
  0 to 50,000 ft: too few aircraft per snapshot. Pool 2–3-minute blocks if you try again.
- **Compare bursts by overlap of calibrated regions,** not by a naive likelihood-ratio p-value (the bursts share
  aircraft; non-rejection does not show equality). In September 2026 the out-of-window 18:00Z pulse overlapped a
  scheduled Point Mugu burst from five days earlier (27 cells) but not the scheduled burst 2 hours later.
- **Other emitters exist.** A burst inside a NOTAM window can come from elsewhere (15 Sep 2026: an un-NOTAMed source
  near El Centro/Borrego Springs during the Point Mugu window).
- **Look for the platform, but expect nothing.** Search ADS-B aircraft within ~90 NM of the fit during each burst
  (exclude airlines). Exercise tankers and command aircraft orbit nearby because the exercise is there, not because they
  jam. Jamming platforms rarely broadcast ADS-B; radar-only TIS-B tracks (`~` hex) may be worth a look.

## Horizon-crossing check: lessons from November 2026

From the 9 Nov 2026 North Sea burst, with an independent review (Codex gpt-6.1-sol). These lessons were learned
while the logistic model was still the default: at that model's fit the 15 crossings gave a reach of 0.86 of the
horizon. Under the edge model (above) they sit at 0.90–1.00 of the horizon, except one in the shadow sector, which is
the more physical result.

- **Most raw switches are not crossings.** Single-sample flicker happens deep inside coverage (u about 0.6), probably
  from aircraft attitude and antenna shielding. Require stable runs on both sides (`--k 3`, about 45 s).
- **Check vertical motion at the switch itself,** not across the whole healthy run. A run-endpoint rule let in 5
  level-flight crossings that had dragged the combined region from about 970 to 570 sq NM. `crossings.py` checks
  the climb or descent rate over the 3 samples either side.
- **Use the healthy-side ADS-B position.** Positions while jammed are MLAT or stale `lastPosition`. Sampling at about
  16 s moves u by about 0.01–0.04, which is small next to the spread.
- **Equal reach in all directions is an assumption.** Here the northeast reach was shorter (u about 0.66–0.76).
  Letting reach vary with bearing cut the second peak's deficit from about 19 to about 6 (constrained to the
  horizon). So write "strongly disfavours … if the reach was the same in every direction", not "rules out".
- **Few crossings in one direction say little about receiver delay.** 4–5 losses against 11–15 recoveries can't
  show that reacquisition delay is negligible.
- **Don't add it to the snapshot likelihood to shrink the region.** The sum is a composite score, not a proven joint
  likelihood. An aircraft-block bootstrap of the sum was very conservative (98% coverage at its nominal 90% cutoff).
  A simulation calibration was only valid if it reproduced the full crossing selection (stable runs, gaps, ADS-B-only
  positions, local vertical rate, which aircraft cross at all), and the one tried here didn't. Report the snapshot
  fit's calibrated region, with the crossings as an independent check. (18 Nov 2026: `--transitions` now puts entries
  and exits in the likelihood with a simulation that reruns the extraction and plants the switches that are not
  crossings. It did not shrink regions. See "Entries and exits".)

## Weak and long-lasting jammers: lessons from November 2026 (history)

From a triage of UK GPS interference (March 2023 to November 2026) and a comparison with Stanford's localisation of
Baltic jamming (Inside GNSS, March 2024).

### Distance model and block calibration

- **Model** (`distance_fit.py`): `P(affected) = sigmoid(a + b d/100 NM)`, `b <= 0`, per 0.1-degree grid cell, pooled over
  every 4th snapshot with any affected aircraft. No horizon term and no background rate. This is a different model from
  the legacy `fit_source.py`, which works in fraction of each aircraft's horizon.
- **Blocks**: events longer than 12 minutes are split into evenly spaced, overlapping 10-minute blocks; each block has
  its own cohort (NACp >= 8 throughout the 11.5 minutes before it) and reads fixes to 10 minutes after it. The blocks
  are fitted together. Fitted separately, blocks of one 40-minute event moved between sea and land, but they overlap and
  share aircraft, so that is not a track.
- **Calibration** (`distance_calibrate.py`): for each trial truth, fit `a`, `b` there, simulate 300 events holding each
  aircraft's state through each block (one latent uniform per aircraft per block), refit on a local grid, and record
  the deficit at the truth. The 95th percentile from the best-fit truth sets the region; for each named point, the
  share of its own simulations with a deficit at least as large as the real one is a simulated p-value.
- **Choosing the model** (`compare_models.py`, same rows): on 7 weak UK events (7 Nov 2026 x 2 bursts, 8 Jun,
  28 Aug, 29 Sep 2026; 20 and 22 Aug 2025) the distance model beat a fixed-reach step by 1–29 and a horizon step by
  34–111 log-likelihood units, and the horizon step's edge stuck at the lowest value tried (0.5). On 9 Nov 2026 the
  horizon step won by 222 with its edge at 0.95, at 54.7N 5.0E, matching the edge model's fit; the distance model put
  that source about 35 NM south, and its calibrated region excluded the edge-model position. So a calibrated region
  from the wrong model can look precise and be wrong. On 23 Jul 2026 the distance model won (a directional variant did
  better still).
- **Small events**: on 29 Sep 2026 (15 affected aircraft) the region was 6 cells and held the true position only
  72–83% of the time in simulations from two other positions. With fewer than about 20 affected aircraft, treat the
  region as too small.
- **Repeat events**: two days in August 2025 (20 and 22 Aug, 1.5 and 3 hours, 29 and 35 affected aircraft) gave almost
  the same region in the Bristol Channel. A fixed-reach model moved the best fit about 30 NM, to the North Devon coast,
  and fitted only 3 log-likelihood units worse on 22 August, so the at-sea judgment there was weaker than the region
  suggested. Compare models before calling a near-coast source "at sea".

### Jamming that lasts hours: Baltic, 25 Dec 2023

- Stanford (Liu, Lo and others) modelled received jamming power from NIC (< 7 = degraded), free-space propagation, one
  fixed omnidirectional source, non-linear least squares and a bootstrap ellipse. Their 15:00–16:00Z minimum was
  about 54.5N 19.2E (Gulf of Gdansk); their refined ellipse, centred about 54.93N 20.24E near Kaliningrad, is captioned
  25 Dec but described as using 4 Jan 2024 05:00–21:00Z.
- In ADSBX, about half of the roughly 60 aircraft above 8,000 ft in 52–58N 13–26E per 10 minutes had low NIC through the
  hour. The cohort labeller found only 4–9 newly affected aircraft per block: aircraft inside the jamming were never
  healthy beforehand. State labelling (`label_state.py`) uses each aircraft's state and reported ADS-B position (from
  its inertial system while jammed; MLAT never used).
- State labelling first failed: over 46–62N 5–32E, aircraft whose avionics always report poor quality and degraded
  aircraft from other areas pulled the distance model to the grid edge. Dropping aircraft never good anywhere in a
  2-hour window (`ok_set.py`) and using Stanford's area (49.5–59.5N, 8.5–25.5E) fixed it.
- Results (distance model, calibrated): state/NACp best 54.6N 19.4E, region 54.2–55.0N 18.5–20.4E (82 sea, 36 Poland,
  23 Russia cells), containing Stanford's minimum (p 0.73) and Baltiysk (p 0.41) but not their ellipse centre (p 0.01)
  or Kaliningrad city (p 0.03). State/NIC: best 54.5N 18.7E, region 17.9–19.5E. Cohort/NACp: region 54.1–55.1N
  18.1–20.9E, wide enough to contain Kaliningrad. The skill's edge model gave 54.3–54.6N 19.0–19.5E (edge 0.88–0.90).
- No aircraft positions lay within about 20–40 NM of any fit: traffic avoids Kaliningrad, so the east side of the region
  is weakly constrained. 4 Jan 2024 05–21Z had almost no degradation in ADSBX (0–7 aircraft per 10 minutes) and could
  not be fitted.

## Known gaps and next improvements

Limits of the current code (several from an independent review on 17 Nov 2026):

- The background rate is estimated from the rows a candidate does not reach, then the share is fitted with it fixed:
  a two-step estimate, not a joint profile. The same estimate is applied to simulated events.
- The search is coarse grid first, then every cell near the good coarse cells. A sharp peak inside a poor coarse cell
  can be missed. After calibration the real fit is repeated out to 1.3 times the cutoff if the first margin fell
  short, so `cells_not_refined` in the output should be 0.
- Distances are binned (60 log-spaced bins, 15-degree bearing bins, horizon fraction in steps of 0.02).
- The simulations take the labelled rows as given: they do not rerun eligibility, window selection or lag flags on the
  simulated labels, and jammed rows get one position error per aircraft.
- Recovery lag is measured from when recoveries begin after a switch-off, so it is a lower bound, and a delay common
  to every receiver cannot be seen.
- Model error in the simulations is smooth in bearing and constant in time. Narrow obstructions, a jammer that changes
  during the event, and several emitters are not covered; the richer-simulator test in "Tests against known sources"
  shows what that costs.
- Terrain: 1.5 km radial steps, 5-degree bearings, visibility looked up at 64 ranges about 9% apart, so a ridge just in
  front of the aircraft can be missed. The source stands on the highest ground in its cell.
- The two-source test is rough: the second source is searched on the coarse grid, at sea level, without terrain.
- `--classes` (shares by aircraft type) rests on one event.
- The one sector has to stand for a directional antenna, terrain masking and holes in the traffic, and the simulated
  jammers are drawn from the fitted model, so the region does not cover the choice between a beam and an even jammer
  (see the tests above). Not fixed: simulate beams in the calibration, or fit a beam with its direction and width.
- The entry and exit term (`--transitions`) is off by default. It ignores vertical rate, its floor and blur are set by
  judgment, and the number of unexplained brackets planted in the simulations is taken from the real fit.
- The estimates cannot be combined. The fit, the entry and exit term, the terrain fit and the viewshed stack all use
  the same labels, so multiplying or averaging them counts the same evidence twice. The sound way is one score
  calibrated as a whole, as the entry and exit term is. Terrain is not good enough to go inside the fit yet: the
  soft model depends on the site at a finer scale than the grid, and the stack fails on rough ground.
- Memory and time grow with rows times cells. An event of several hours (100,000 or more rows) needed over 3 GB per
  worker including compressed memory, and about an hour to calibrate. Use `--stride 4` (one snapshot a minute) for
  long events.

Not done yet:

- A test against a known transmitter site. Every "truth" so far is a NOTAM centre (nominal, on ranges up to 100 miles
  long) or indirect evidence. This is the main gap: at White Sands the smooth-earth fit, the terrain fit and the
  viewshed candidate disagree by 40 to 50 NM and nothing arbitrates.
- A viewshed stack that handles rough ground (several antenna heights per cell, or a finer elevation grid), so that it
  can be calibrated; then the sliver test as a term in the fit.
- A joint fit of several bursts or days from one source, and a calibrated shared-source test between bursts.
- Independent sensors: NOAA CORS ground stations (known positions, 1-30 s GPS C/N0) give sharp onsets and a location
  check without air traffic; they also distinguish surface from elevated sources.
- Find why HEXBIRD `default.traces` counts fewer affected aircraft than the snapshots for small events.
- Use OpenSky alongside ADSBX where coverage is thin (Stanford did).
- Denver, 21-23 January 2022, is the only event with a published error against a known source (Stanford: 4-6 km). It
  predates this archive (which starts 14 February 2022) and needs OpenSky data.
