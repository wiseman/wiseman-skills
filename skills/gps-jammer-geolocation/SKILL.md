---
name: gps-jammer-geolocation
description: >-
  Locate the source of GPS/GNSS jamming from which aircraft lost GPS integrity in ADS-B data, with a
  simulation-calibrated region. Use when the user asks where a GPS jammer or interference source was, whether a GPS
  test or jamming burst came from a particular range, NOTAM centre, ship or platform, whether the jammer was airborne
  or at sea level, whether two bursts came from the same source, or wants to geolocate/triangulate/fit the source of a
  GPSJAM hotspot, a NOTAM'd GPS test (for example Point Mugu, China Lake, White Sands) or an unexplained burst of
  NACp/NIC degradation. Also use it to find GPS-interference bursts in an area over a date range and label them with
  NOTAM windows. Covers ADS-B Exchange snapshot labelling (gpsOkBefore, ADS-B-only positions, no MLAT, jammed
  aircraft placed by dead reckoning), one model for strong and weak jammers (radio horizon, power limit, a weakly
  jammed sector), bursts and jamming that lasts hours, simulation-based calibration, cross-checks, looking for the
  jammer's interference signature in satellite radar (NISAR), the record of tests against known sources, and the
  traps that made earlier versions mislocate sources.
---

# GPS jammer geolocation from ADS-B

This locates a GPS interference source from which aircraft lost GPS accuracy and which did not. It gives a best
position and a simulated 95% region. It is inference through a model, not measurement: say so in any write-up.

One fitter, `source_fit.py`, covers every case. Its model is a jammer whose reach is the smaller of a power limit and
the radio horizon, with a share of aircraft jammed inside it and one weakly jammed bearing sector. A strong jammer
comes out horizon-limited (the old "horizon-edge model"), a weak one power-limited (the old "distance model"), and a
middling one both. There is no model to choose by hand. The method was rebuilt on 17 November 2026 after a review
found flaws in the labelling and calibration: `references/evolution.md` records what changed and why, and
`references/method.md` has the reasoning, the physics, the worked cases and the tests against known sources. Read
`references/method.md` before interpreting results.

## Workflow

1. **Find and characterise the burst.**
   - `find_bursts.py` needs a [HEXBIRD](https://hexbird.io) account. Get an HTTP token with HEXBIRD's MCP tool
     `issue_http_api_token` (60 minutes), write it to a file with `umask 077`, and run
     `uv run scripts/find_bursts.py --token-file TOKEN --start D0 --end D1 --bbox S N W E --out DIR --window "name:D0:D1:HHMM-HHMM"`.
     This gives per-minute degraded counts and bursts labelled by the windows you pass (NOTAM schedules from
     HEXBIRD's `default.notams FINAL`, keyword 'GPS'; check the `notam_query_runs` crawl and remember the archive
     misses tests). Without HEXBIRD, use any per-minute count of aircraft reporting NACp < 6 over the area.
     The HEXBIRD API allows 5 concurrent queries per account: run long scans one query at a time.
   - Use a bbox much larger than the affected area: unaffected aircraft are what constrain the fit.
   - Check there is enough traffic. About 10 aircraft in the area at a time is too few (Jammertest, Norway).
2. **Get snapshots from an ADS-B archive from 12 minutes before the event to 10 minutes after it.** The labeller
   reads ADS-B Exchange-style `aircraft.json` snapshots (bz2, one every 15-16 s) laid out as
   `ROOT/<YYYY-MM-DD>/aircraft-YYYYMMDD-HHMMSS.json.bz2`. Copy only the minutes you need into the project directory,
   not a scratch directory that gets wiped. If the archive sits on a host that does other work, copy off it and
   compute locally.
3. **Run the event**: `uv run scripts/run_event.py --id ID --root SNAP --date YYYY-MM-DD --start HHMMSS --end HHMMSS
   --bbox S N W E --grid S N W E --point "candidate:LAT:LON" --land ne_10m_admin_0_map_units.shp --out DIR`
   (30 to 60 minutes with 5 workers at the default `--reps 300 200`; each worker needs 0.5 to 1 GB). It runs the
   steps below and writes `DIR/fit/ID_summary.json`. Run them by hand when you need to look at one.
   - **Label** (`label_snapshots.py`): one file per event. Jammed aircraft stay in the data for as long as they are
     seen. Default measure is accuracy (NACp < 6 affected, NACp >= 8 healthy); `--measure nic` or `any` for integrity.
     `--mode burst` (default) is for jamming that starts inside the window. `--mode continuous --ok-set ok.json`
     (`ok_set.py`) is for jamming that is already on, for example around Kaliningrad. Check the printed summary:
     eligible aircraft, censoring by reason (expect a few percent), how jammed aircraft were placed (`dr` = dead
     reckoning with the speed and track they kept reporting; `interp` = a curve between fixes, less accurate), the
     dead-reckoning miss, the detected switch-on and switch-off, and the recovery lag.
   - **Position hold-out** (`position_holdout.py`): how well jammed aircraft are placed in this traffic, for the
     simulations. Compare its dead-reckoning miss with the labeller's: a larger miss on the jammed aircraft means their
     positions are worse than the table says.
   - **Look before fitting** (`share_map.py data/ID.json --point "candidate:LAT:LON"`): the share of aircraft
     affected in each cell of a coarse map, with no model. The fit should land where this map says the footprint is.
     A one-sided footprint or a narrow band means a directional jammer, and the position along the beam will be weak.
   - **Fit** (`source_fit.py profile`, about 30 s): look at
     - `best`: position, `reach_nm` (none = limited only by the horizon), `edge` (fraction of the horizon),
       `source_height_ft`, `sector` and shares, `implied_eirp_w` (is the power plausible?)
     - `best_by_family`: how much worse the best pure-horizon and best power-limited fits are, and where they put it
     - the share tables by distance, by fraction of the horizon and by bearing: do they look like the model?
     - land sources: add `--source-heights 0 4000 9000` (feet above sea level) so the horizon allows for a
       transmitter on high ground. `--terrain DEM` (`terrain.py fetch`) is experimental: it measures each aircraft's
       fraction of the horizon over real terrain. At White Sands it fitted better than a smooth earth and four of
       five nights landed within 4 NM of each other, but its regions covered most of the grid, because a jammer
       3 NM from a candidate can see past a mountain the candidate cannot. Use it to see where the best fit goes
       and how much the answer depends on terrain, not for a region. A second terrain method (stacking the ground
       that came into view at each entry, 20 November 2026) gave a candidate site at White Sands, not a region,
       and is not in this skill: see "Viewsheds from entry points" in `references/method.md`
   - **Calibrate** (`source_fit.py calibrate`): simulates events on the real tracks from the best fit and refits each
     with the whole family. The simulations include one susceptibility per aircraft, measured flicker and recovery
     lag, position error from the hold-out, and a jammer that is not the same in every direction (`--ripple`, default
     2 dB of power and 2% of horizon). Report the 95% region, its validation coverage, and `goodness_of_fit` (the
     observed likelihood should sit inside the simulated range).
   - **Fit again with no sector** (`source_fit.py profile --no-shadow`; `run_event.py` does it and writes
     `without_sector` in the summary). A jammer further away that radiates mostly one way and a nearer one that
     radiates evenly can fit almost equally well, and the region does not cover that choice. In the November 2026
     tests the two fits were 20 to 65 NM apart on five of seven events. If the no-sector position is outside the
     region, report both positions and say the answer is no better than the distance between them.
   - **Fit again with entries and exits** (`source_fit.py profile --transitions both`; `run_event.py` does it and writes
     `with_entries_and_exits` in the summary). The moments aircraft lost or regained GPS place the edge without using
     the jammed shares or the sector, so this checks the position with a different feature of the same labels. Entries
     and exits of aircraft with another jammed spell, or surrounded by jammed aircraft, are left out by default
     (`--entry-filter pattern`): on 13 events that dropped 38% of them and removed one spurious move. Look
     at the fit with them and at the position from them alone (unstable below about 100 entries and exits). If the fit
     with them moves outside the region, the two disagree and the position is fragile: report both, and calibrate
     with `--fit-args "--transitions both"` to see that region. In the 18 November 2026 tests on 14 events this
     tightened no well-located fit. It moved four fits, all near-ties, and the two regions that had been suspiciously
     small grew most. Receivers take about 10 to 15 s to fail once in view of the jammer and 95% recover within 32 s
     of a switch-off; `--entry-back N` starts entries N rows earlier to allow for that, and changed nothing on 13
     events (the smooth-earth edge is blurred by more than an aircraft flies in a row).
4. **Cross-checks** (don't shrink the region with them):
   - `source_fit.py two-source`: is a second source needed?
   - `crossings.py DIR/NAME.json --fit FIT_calib.json`: aircraft that lost GPS climbing or regained it descending
     should switch at about the fitted edge, except inside the weak sector.
   - Per-aircraft checks of the aircraft that most favour one position over another; look for bad positions.
   - Repeat events: fit each day or burst separately. The scatter between them is the honest measure of precision.
5. **Satellite interference signatures.** Always look. A radar satellite that hears the jammer measures it directly
   and independently of ADS-B; it is the only evidence here that does not come from the same labels as the fit. Use
   the `sentinel-aircraft-ships` skill ("GPS jammers" in its `references/rfi.md`).
   - NISAR (L-band) hears GPS L2 (1227.6 MHz), not L1. A jammer shows as a blob tens of km across and a line near
     1227.6 MHz in the filter record. Sentinel-1 (C-band) does not hear GPS; use it for ships only.
   - Search every day of the event and the days either side, not only the bursts you fitted, and a point in the
     middle of your fits: `nisartool.py scenes LAT LON START END`. The blob shows only when the source is inside
     the image. NISAR passes at night and at dusk, when few aircraft fly, so a pass often falls where ADS-B is weakest.
   - Image products appear 2 to 3 days after a pass. `scenes` lists passes with raw data only. Search again 3 days
     after the event, and never write "no NISAR pass" for a date less than 3 days old (22 Nov 2026: we wrote that,
     and the pass of 02:51Z was published 56 hours later with the jammer in it).
   - Run the same track's earlier passes (12 days apart) as a baseline: a new source has no blob and no line there.
   - Comparing a blob with the fits: put them in time order and work out the speed a ship would need between the
     blob and the fits before and after it. Fits made at other times need not contain the blob, so don't count how
     many regions hold it unless the source is known to be fixed. Then look for ships inside the blob (radar
     targets, AIS at the moment it was imaged).
   - If no pass covers the area, say so, with the dates and area searched.
6. **Candidates**: ADS-B aircraft near the fit (patrol, military, exercise traffic; save the queries and results), ship
   positions (AIS, or published screenshots georeferenced from their graticule), and Sentinel-1 ship detection on
   passes near the burst (the `sentinel-aircraft-ships` skill). Check which AIS classes your feed carries: some
   (Finland's Digitraffic) are Class A only, so small and uncrewed craft are missing and "no AIS match" means no
   Class A match.

## Reporting rules

- Give the best position and the 95% region, and say the region holds only if there is one jammer and it behaves
  like the model family. Quote the test record in `references/method.md` for how far such fits have been from known
  sources.
- Give the no-sector position next to the best fit. If it lies outside the region, say the position depends on
  whether the jammer is directional and give both.
- Say whether the fit with entries and exits agrees with the best fit. Over land, don't call that independent
  confirmation: both use a smooth earth, so they can share a terrain bias.
- When estimates disagree (the fit, the no-sector fit, entries and exits, terrain), give them side by side. Do not
  average or multiply them: they are all made from the same labels, and there is no calibrated way to combine them
  yet. Only the calibrated fit has a region.
- No test so far has a known transmitter site. Say so when someone asks how accurate a position is.
- Keep the broad judgment (for example "at sea level, 80-110 NM north of a coast") separate from the precise region,
  and attach low confidence to the precise position unless independent evidence supports it.
- If the model or method changed after a candidate (a ship, aircraft or platform) became known, say so plainly.
- Say whether satellite radar was searched for the jammer's signature, over which dates, and what it showed. A NISAR
  blob shows a transmitter on GPS L2; that it also jams L1 is an inference from ADS-B. Its centre has been within
  about 8 km of known radars, but that has not been tested on a jammer.
- Mark measured counts (for example "0 of 372 aircraft beyond the horizon were affected at 17:09Z") separately from
  model values, and name the snapshots they come from.
- Heights: the fit tries only the source heights you give it. Do not write "the jammer was airborne" from this method.
- "Moving": only with a coherent within-burst track; otherwise "source areas shift between bursts".
- NOTAM centres are nominal; do not treat them as transmitter positions. FAA radii are worst-case horizon distances,
  not footprints.
- Searches for aircraft near a candidate: write "in ADS-B data we saw ...", and keep the queries and results.
- Don't say "ruled out" for a position the model only disfavours.
- Say which measure the labels used (NACp accuracy or NIC integrity). On 25 Dec 2023 switching from NACp to NIC
  moved the best fit about 25 NM.
- A region resting on fewer than about 20 affected aircraft can be too small: say how many aircraft it rests on.

## Gotchas

- `ProcessPoolExecutor` scripts need the `if __name__ == '__main__':` guard on macOS (spawn).
- Calibration workers use 0.5 to 1 GB each for a burst of minutes, but over 3 GB each (counting compressed memory;
  `ps` RSS under-reports it, use `top`'s MEM column) for an event of several hours with 100,000 or more rows. Five
  such workers put a 36 GB machine deep into swap. For long events pass `--stride 4` (one snapshot a minute) and use
  3-5 workers.
- ADSBX `now` is in milliseconds; `gpsOkBefore` is in seconds in the 2023 and 2026 files seen (the labeller accepts
  either). Snapshot files use the key `ac` or `aircraft`; both are read. Some files are truncated and are skipped.
- A position age (`seen_pos`) of exactly 0 is common (about 10% of aircraft). Test for missing values with
  `is None`, never with `or`: the old labeller dropped these rows as stale.
- MLAT positions of jammed aircraft can be 50-190 NM wrong (on 9 Nov 2026 many collapsed near 51.6N 1.9E), and the
  ADS-B positions some jammed aircraft still send can jump 35-60 NM. Neither is used; jammed aircraft are placed from
  their own track.
- HEXBIRD's `default.traces` has no `gpsOkBefore` and strips spoofed/frozen points; `default.recent` covers only
  about 48 hours. Counts of affected aircraft from `default.traces` can be well below the snapshots' for small
  events (29 Sep 2026: 5 against 13 above 10,000 ft; cause not found). Don't mix the two in one table without saying so.
- Grid bounds truncate uncertainty: if the region touches the grid edge, widen `--grid`.
- The HEXBIRD HTTP token expires after 60 minutes ("unauthorized"); do not overwrite result files with error responses.
- Older scripts are still here for comparison and for reproducing earlier reports: `edge_fit.py` (horizon-edge
  model), `distance_fit.py`, `distance_calibrate.py`, `compare_models.py`, `run_blocks.py` (distance model in blocks),
  `label_state.py` (now `label_snapshots.py --mode continuous`), `fit_source.py` (logistic model; `lowcheck` for
  height questions) and `region_outline.py`. Use `source_fit.py` for new work.
