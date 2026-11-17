---
name: gps-jammer-geolocation
description: >-
  Locate the source of GPS/GNSS jamming from which aircraft lost GPS integrity in ADS-B data, with a
  simulation-calibrated region. Use when the user asks where a GPS jammer or interference source was, whether a GPS
  test or jamming burst came from a particular range, NOTAM centre, ship or platform, whether the jammer was airborne
  or at sea level, whether two bursts came from the same source, or wants to geolocate/triangulate/fit the source of a
  GPSJAM hotspot, a NOTAM'd GPS test (for example Point Mugu, China Lake, White Sands) or an unexplained burst of
  NACp/NIC degradation. Also use it to find GPS-interference bursts in an area over a date range and label them with
  NOTAM windows. Covers ADS-B Exchange snapshot labelling (gpsOkBefore, ADS-B-only positions, no MLAT), the
  horizon-edge model with a weakly jammed sector, a distance model for weak jammers, labelling for jamming that
  lasts hours, persistence-aware calibration, cross-checks, and the traps that made earlier versions mislocate
  sources.
---

# GPS jammer geolocation from ADS-B

This locates a GPS interference source from which aircraft lost GPS integrity and which did not. The current best
method is the **horizon-edge model** (`edge_fit.py`): inside the jammer's reach a fixed share of aircraft lose GPS,
beyond it almost none do, the reach sits near each aircraft's radio horizon, and one range of bearings may be jammed
weakly. It gives a best position and a simulation-calibrated 95% region that is valid only if the model is right. It
is inference through a model, not measurement: say so in any write-up.

Weak, power-limited jammers are different: their effect fades well inside the horizon, and the **distance model**
(`distance_fit.py`, `distance_calibrate.py`, driven by `run_blocks.py`) fits them better. In November 2026 it beat the
horizon-edge model on all 7 weak UK events tried (edge stuck at half the horizon), while the edge model won clearly on
the powerful 9 November jammer. Fit both and choose by fit (step 4). The method is still changing:
`references/evolution.md` records what changed, when and why.

Read `references/method.md` before interpreting results. It records why the method changed in November 2026 (the
earlier logistic model and MLAT positions moved a fit about 29 NM), the physics behind the edge model, and two worked
cases: US range tests off California (September 2026) and an unannounced burst over the southern North Sea
(9 November 2026).

## Workflow

1. **Find and characterise the burst.**
   - `find_bursts.py` needs a [HEXBIRD](https://hexbird.io) account. Get an HTTP token with HEXBIRD's MCP tool
     `issue_http_api_token` (60 minutes), write it to a file with `umask 077`, and run
     `uv run scripts/find_bursts.py --token-file TOKEN --start D0 --end D1 --bbox S N W E --out DIR --window "name:D0:D1:HHMM-HHMM"`.
     This gives per-minute degraded counts and bursts labelled by the windows you pass (NOTAM schedules from
     HEXBIRD's `default.notams FINAL`, keyword 'GPS'; check the `notam_query_runs` crawl and remember the archive
     misses tests). Without HEXBIRD, use any per-minute count of aircraft reporting NACp < 6 or NIC < 5 over the area.
     The HEXBIRD API allows 5 concurrent queries per account: run long scans one query at a time.
   - Use a bbox much larger than the affected area: unaffected aircraft are what constrain the fit.
2. **Get snapshots from an ADS-B archive for 10–12 minutes before the burst to 10 minutes after it.** The labeller
   reads ADS-B Exchange-style `aircraft.json` snapshots (bz2, one every 15–16 s) laid out as
   `ROOT/<YYYY-MM-DD>/aircraft-YYYYMMDD-HHMMSS.json.bz2`, with the receiver-side `gpsOkBefore` field. The minutes
   after the burst are needed to position jammed aircraft from their own ADS-B tracks. Copy only the minutes you need
   into the project directory, not a scratch directory that gets wiped. If the archive sits on a host that does other
   work, copy off it and compute locally.
3. **Label** each burst (ADS-B-only positions by default; MLAT is not used):
   `uv run scripts/label_snapshots.py --root LOCAL --date YYYY-MM-DD --id NAME --pre HHMMSS HHMMSS --burst HHMMSS HHMMSS --post HHMMSS --bbox S N W E --out DIR`.
   Jammed aircraft are placed by interpolating between their last good ADS-B fix before losing GPS and their first
   after regaining it. Check the cohort size, peak affected count and censoring, including "affected, position unknown".
   - `--nacp-only` labels by accuracy (NACp) alone: affected = NACp < 6, healthy = NACp >= 8; aircraft that lose only
     integrity (NIC) are censored. Use it when NACp is the measure you report.
   - Events longer than about 12 minutes: split into 10-minute blocks, each with its own cohort, and fit them
     together (`run_blocks.py` does this). One long window gives a cohort that no longer matches the later minutes.
   - Jamming that stays on for hours (for example around Kaliningrad): the cohort sees only aircraft flying into the
     jamming, because aircraft already inside were never healthy beforehand (4–9 per block on 25 Dec 2023). Use
     `label_state.py` (each aircraft's state and reported ADS-B position at each snapshot, no cohort) with
     `ok_set.py` to drop aircraft whose avionics always report poor quality, and a bbox close to the affected area.
4. **Profile the edge model**:
   `uv run scripts/edge_fit.py profile DIR/NAME.json --grid S N W E --out DIR/NAME --point "candidate:LAT:LON"` (under a
   minute). Look at:
   - `best` (position, edge as a fraction of the horizon, shadow sector, jammed shares inside and in the shadow)
   - `by_edge`: how the best position moves with the edge. It usually slides along a line; report that trade-off
   - `share_by_fraction_of_horizon` at the best fit: the share should stay high until near the edge and then drop
     sharply. A gradual decline from the source outwards suggests a wrong position or a weak, power-limited jammer
   - `share_inside_horizon_by_bearing`: a sector with a much lower share is a shadow (directional or masked jammer)
   Also run `--reach distance` (a fixed reach in NM, for a power-limited jammer) and say which fits better. An edge far
   inside the horizon (below about 0.85) points to a power-limited jammer; compare the two forms directly.
   **Choose the model.** Run `compare_models.py ID FILES --grid S N W E` (seconds): it scores the distance model
   (share affected falls smoothly with distance), a fixed-reach step and a horizon step on exactly the same rows,
   and prints the share affected by distance from the best fit. Use the horizon-edge model when it fits better with
   its edge near the horizon (about 0.85 or more; 9 Nov 2026: 0.95, better by 222). Use the distance model when the
   horizon edge sits far inside the horizon (UK weak events: stuck at 0.5). Log-likelihood differences are inflated by
   pooling the same aircraft across snapshots; read them as rough.
5. **Calibrate** for anything you will report:
   `uv run scripts/edge_fit.py calibrate DIR/NAME.json --grid S N W E --out DIR/NAME --reps 300 200 200 --alt-truth LAT LON --point ... --workers 8`
   (about 30 minutes at these reps on 8 cores). It simulates events from the best fit with each aircraft's
   jammed-or-healthy state held through the burst, the measured per-snapshot flicker and a 3% horizon error, refits
   each, and sets the cutoffs. Report the **95% region** (`_region.geojson`) and its validation coverage; on 9 Nov the
   90% level under-covered (84%). Use `--alt-truth` at the edge-at-horizon position (from `by_edge`) or a candidate to
   check coverage elsewhere.
   For the distance model, `run_blocks.py --id ID --root SNAPROOT --date D --burst HHMM HHMM --bbox ... --grid ...
   --point name:lat:lon ... [--labels state --ok-set ok.json] [--land ne_10m_admin_0_map_units.shp]` labels the blocks,
   compares models, fits, calibrates (300 simulations per trial truth, each aircraft's state held through each block)
   and writes `fit/ID_summary.json`: the 95% region, how many of its 0.1-degree cells are on land, whether it touches
   the grid edge, and each named point's deficit, simulated p-value and whether it is inside. 10 minutes to 1 hour per
   event on 8 cores. Or run `distance_fit.py` then `distance_calibrate.py` by hand; the calibration reads stride,
   offset and minimum altitude from the fit so the rows match.
6. **Cross-checks** (don't shrink the region with them):
   - `crossings.py DIR/NAME.json --fit FIT.json`: aircraft that lost GPS climbing or regained it descending should
     switch at about the fitted edge, except inside the shadow sector.
   - `fit_source.py quick` (the older logistic model) for comparison and for height: the edge model assumes a sea-level
     source. Use `fit_source.py lowcheck` before saying anything about height or "airborne".
   - Per-aircraft checks of the aircraft that most favour one position over another; look for bad positions.
7. **Candidates**: ADS-B aircraft near the fit (patrol, military, exercise traffic; save the queries and results), ship
   positions (AIS, or published screenshots georeferenced from their graticule), and satellite passes during the burst
   (the `sentinel-aircraft-ships` skill; Sentinel-1 ship detection, NISAR interference).

## Reporting rules

- Give the best position and the calibrated 95% region, and say the region holds only if the model is right. State
  how far the best fit moves if the edge sits exactly at the horizon.
- Keep the broad judgment (for example "at sea level, 80–110 NM north of a coast") separate from the precise region,
  and attach low confidence to the precise position unless independent evidence supports it.
- If the model or method changed after a candidate (a ship, aircraft or platform) became known, say so plainly.
- Mark measured counts (for example "0 of 372 aircraft beyond the horizon were affected at 17:09Z") separately from
  model values, and name the snapshots they come from.
- Heights: the edge model fixes the source at sea level. Do not write "the jammer was airborne" from this method.
- "Moving": only with a coherent within-burst track; otherwise "source areas shift between bursts".
- NOTAM centres are nominal; do not treat them as transmitter positions.
- Searches for aircraft near a candidate: write "in ADS-B data we saw ...", and keep the queries and results.
- Horizon crossings are a check, not a measurement. Don't say "ruled out" for a position the model only disfavours.
- Locating several events: use the same procedure for all, choose the model per event by fit, and say which model each
  result came from. Report whether the region is at sea or on land (the cell count) as a broader judgment than the
  position itself.
- Say which measure the labels used (NACp accuracy or NIC integrity). On 25 Dec 2023 switching from NACp to NIC
  moved the best fit about 25 NM.
- A region resting on fewer than about 20 affected aircraft can be too small: check coverage at other truths in the
  calibration output (29 Sep 2026: 72–83% for a nominal 95%) and say so.

## Gotchas

- `ProcessPoolExecutor` scripts need the `if __name__ == '__main__':` guard on macOS (spawn).
- ADSBX `now` is in milliseconds; `gpsOkBefore` is in seconds in the 2023 and 2026 files seen (the labeller accepts
  either). Old snapshot files use the key `ac`, not `aircraft`, and some are truncated: skip files that fail to parse.
- MLAT positions of jammed aircraft can be 50–190 NM wrong (on 9 Nov 2026 many collapsed near 51.6N 1.9E). Never use
  them for fitting; `label_snapshots.py --allow-mlat` exists only for comparison.
- HEXBIRD's `default.traces` has no `gpsOkBefore` and strips spoofed/frozen points; `default.recent` covers only
  about 48 hours. Counts of affected aircraft from `default.traces` can be well below the snapshots' for small
  events (29 Sep 2026: 5 against 13 above 10,000 ft; cause not found). Don't mix the two in one table without saying so.
- State labelling over a large bbox picks up degraded aircraft from other sources and aircraft whose avionics always
  report poor quality; both pull the distance model (which has no background rate) off to the grid edge. Use
  `--ok-set` and a bbox close to the affected area.
- Grid bounds truncate uncertainty: if the region touches the grid edge, widen `--grid`.
- `edge_fit.py` holds distance and bearing arrays for grid x aircraft-snapshots in memory (about 0.5 GB per worker for
  2,500 cells x 7,000 rows); reduce `--workers` or the grid if memory is tight.
- The HEXBIRD HTTP token expires after 60 minutes ("unauthorized"); do not overwrite result files with error responses.
