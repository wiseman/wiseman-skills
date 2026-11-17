# Locating a GPS interference source from ADS-B: method, lessons and interpretation

Developed on the California GPS-jamming bursts of 15–25 September 2026 (Point Mugu Sea Range and China Lake tests),
with two independent reviews (Codex gpt-5.6-sol and gpt-6-astra). Revised in November 2026 on the 9 November North Sea
burst, with two further reviews (Codex gpt-6.1-sol): the horizon-edge model and ADS-B-only positions replaced the
logistic model and MLAT positions as the default (see "The November 2026 revision").

## What the data can and cannot tell you

- The only direct observation is which aircraft lost GPS integrity (and where they were) versus which did not.
  No direction-finding, no signal strength, no timing difference. The source position and height are inferred
  through a propagation model, never measured.
- The observable "affected" is an avionics state (ADS-B NACp/NIC, or the ADSBX receiver-side `gpsOkBefore` flag),
  so receiver type, integration (GNSS/IRS hybrids), antenna placement and reporting behaviour all enter.
- Report results as a "fitted footprint centre" and a calibrated region, and say what is measured and what is modelled.

## Pipeline

1. **Find bursts** (`find_bursts.py`): per-minute count of degraded aircraft above 8,000 ft among aircraft that
   reported NACp >= 9 that day, against a rolling 2-hour median. Label with NOTAM windows. Check the burst's
   switch-on sharpness in ADSBX (`gpsOkBefore` onsets): a real transmitter switches on within seconds
   (for example 10 aircraft within 1.7 s at 18:00:05.9Z on 22 Sep 2026, six seconds after the hour).
2. **Get snapshots** from an ADS-B archive of ADS-B Exchange-style `aircraft.json` files (about 16 s cadence,
   ~560 KB each, `now` in ms). Copy only the windows you need with `rsync --files-from` (split big lists with
   `split -l`, not `split -n` on macOS). Trace archives such as HEXBIRD's strip spoofed and frozen positions and
   lack `gpsOkBefore`, so use the snapshots for labelling.
3. **Label** (`label_snapshots.py`): fixed pre-onset cohort, labels at each snapshot, same-instant positions,
   censoring counted (details in the script docstring). Typical censoring 2–8%. Jammed aircraft are positioned from
   their own ADS-B track (interpolated between good fixes before and after), never from MLAT.
4. **Fit** with the horizon-edge model (`edge_fit.py profile`, then `calibrate`). Use `fit_source.py` (logistic) only
   as a comparison and for height questions (`lowcheck`).

## The model

### Horizon-edge model (default, `edge_fit.py`)

- For a sea-level source, `P(affected) = p_in` for aircraft inside the jammer's reach, `p_shadow` inside one bearing
  sector (start every 15 deg, width 60/90/120 deg), and `p_out` beyond. Reach is `m x H` (horizon form; `m` profiled
  over 0.80–1.10) or `min(R, H)` (power-limited form; `R` in NM profiled). Rates are closed-form per cell; position,
  `m` or `R`, and sector are profiled on grids. Snapshots about a minute apart are pooled.
- Calibration simulates from the best fit while keeping each aircraft's jammed-or-healthy state through the burst
  (one draw for the main zone, one for the shadow), flips each snapshot with the measured flicker rate (~0.10 on
  9 Nov), and scales each aircraft's horizon distance by `exp(N(0, 0.03))`. Without persistence and flicker the
  simulations are far too clean. Cutoffs come from 300 simulations, coverage is checked on 200 fresh ones, and on
  200 from a second true source.

### Logistic model (legacy, `fit_source.py`)

- Radio horizon `H = 1.2287 * (sqrt(h_aircraft_ft) + sqrt(h_source_ft))` NM (4/3-earth refraction), `u = d / H`.
- `P(affected) = e` beyond the horizon; `e + (1 - e) * sigmoid(a + b*u)` with `b <= 0` inside. The floor `e`
  (background false positives) applies inside too, so the curve cannot jump up at the horizon.
- Fit by batched Fisher scoring over a lat/lon grid x heights {0 ... 50,000 ft}; constraints are projected; steps
  are halved when they do not improve. Coarse 0.2 deg grid, then 0.05 deg local refinement with 26 heights.
- Compare with a distance-only logistic (`b0 + b1*d/100 + b2*alt/10k`, `b1 <= 0`). AIC uses k = 6 (lat, lon,
  height, a, b, e) versus k = 5. In practice neither model was consistently better.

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

## Uncertainty: do not use textbook cutoffs

The likelihood surface is non-regular (discontinuous horizon membership, parameters at bounds, weak identifiability),
and aircraft on the same route are not independent. Textbook cutoffs (3.0 for location, 1.92 for height) under-covered:
a simulation recovery test gave 81% location coverage for a nominal 95% region, and 78% in one burst later.

What `full` does instead:
- simulate labels from the fitted model with a random effect per route cluster (logit sd 0.7), refit in a window
  around the truth, and take the 95th percentile of the log-likelihood deficit at the true location (profiled over
  height) and at the true height (profiled over location) as the cutoffs
- check the cutoffs on a fresh set of simulations (validation coverage; 88–98% was achieved in September 2026)
- route-cluster bootstrap of the observed labels (best location and height per resample)
- low-source test: likelihood ratio of best overall vs best with height <= 500 ft, referred to simulations from the
  best low fit

Cost: each windowed refit takes 8–20 s with 200–650 aircraft, and `full` runs about 400 of them per burst, so
1–2 hours per burst with several bursts in parallel. Reduce `--reps` for a first look.

For the edge model, use only the calibrated 95% cutoff: the 90% cutoff under-covered (84% in validation on 9 Nov)
while 95% gave 97%. Each `edge_fit.py calibrate` run takes about 30 minutes at 300/200/200 simulations on 8 cores.

## The November 2026 revision: what changed and why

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
  fit's calibrated region, with the crossings as an independent check.

## Known gaps and next improvements

- Inspect and optionally drop far-beyond-horizon affected aircraft; soft horizon with diffraction loss and two-ray
  sea reflection (antenna height); terrain line-of-sight masking (DEM viewshed) for lower aircraft; antenna elevation
  response; smoother directional patterns than one shadow sector; source height in the edge model.
- A calibration that also varies the model (edge shape, sector pattern), so the region covers model error.
- A selection-aware likelihood for horizon crossings, so they can be combined with the snapshot fit.
- Pool snapshots over 2–3 minutes for time-resolved tracks.
- Independent sensors: NOAA CORS ground stations (known positions, 1–30 s GPS C/N0) give sharp onsets and a location
  check without air traffic; they also distinguish surface from elevated sources.
- A calibrated shared-source test between bursts that accounts for shared aircraft.
