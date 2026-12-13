---
name: sentinel-aircraft-ships
description: >-
  Find aircraft, ships and radio interference in Sentinel-2 optical, Sentinel-1 C-band
  radar and NISAR L-band radar imagery. Use for satellite pass lookup and imaging times;
  matching aircraft or colour-fringed streaks to ADS-B tracks (hex, registration or
  callsign); finding every aircraft in flight across a whole Sentinel-2 tile without ADS-B;
  ship detection and motion, including Ai2's trained vessel detectors over whole
  tiles with predicted length, type, speed and heading; distinguishing SAR targets from ghosts and
  sidelobes; inspecting parked aircraft in HH/HV; or investigating interference blobs,
  streaks, GPS/GNSS jammers, radar emitters, NISAR's RFI filter record, or locating an
  L-band radar or jammer from NISAR raw data. Accepts named
  passes and satellite-image screenshots, including Copernicus Browser. Covers data
  access, localization limits and evidence needed to interpret detections.
compatibility: >-
  Needs uv and network access. Imagery comes from public, no-account sources (Earth
  Search, Microsoft Planetary Computer, Copernicus Data Space catalogue, Copernicus DEM
  on AWS). ADS-B lookups by hex and `identify`, and OSM structure flags in radar ship
  detection, use the Hexbird HTTP API ($HEXBIRD_TOKEN); `find --track CSV` works with
  ADS-B from any source. NISAR search needs no account; reading NISAR data needs a free
  NASA Earthdata Login (~/.netrc or $EARTHDATA_USERNAME/$EARTHDATA_PASSWORD). The trained
  vessel detectors (vesselnet.py) need git, a one-off ~6 GB install, and preferably a CUDA GPU or
  Apple Silicon. The whole-tile aircraft detector (flying41.py) installs PyTorch through uv.
---

# Aircraft, ships and radio interference in Sentinel-2, Sentinel-1 and NISAR imagery

Which satellite for what:
- Sentinel-2 (optical, most of this guide): aircraft in flight, and ships in clear daylight.
- Sentinel-1 (C-band radar, "Sentinel-1" near the end): ships at dawn and dusk, at night and through
  cloud, but not aircraft in flight; C-band radar emitters as streaks.
- NISAR (L-band radar, "NISAR" near the end, details in `references/nisar.md`): parked aircraft and
  sites in HH/HV at 5-10 m; radio interference in the 1.2 GHz band (GPS L2, L-band radars), with
  the transmitter located to about 2 km from the raw echoes.
- Radio interference with either radar: `references/rfi.md`.

Sentinel-2 (S2A, S2B, S2C) images the Earth at 10 m per pixel in a 290 km swath, on daytime
descending passes around 10:00-11:30 local solar time, revisiting a given place every 2-5 days.
Moving aircraft show up as a short streak of separate blue, green and red copies (the bands are
imaged fractions of a second apart). Ships show up as bright hulls with wakes. With an ADS-B track
you can predict exactly where an aircraft should appear and check it to within a pixel.

## Tools and data sources

The main scripts are in `scripts/`, relative to this skill's base directory. Run them with `uv run`, which
installs their dependencies (numpy, scipy, pyproj, rasterio, requests, matplotlib; h5py and
earthaccess for NISAR) from the inline script header:

```
S2="<skill base directory>/scripts/s2tool.py"
S1="<skill base directory>/scripts/s1tool.py"
NI="<skill base directory>/scripts/nisartool.py"
uv run "$S2" scenes 50.719 -0.209 2026-10-13 2026-10-16
```

Where the data comes from:
- **Imagery** is all public and needs no account. Sentinel-2 L2A from the Earth Search STAC
  (Element84, collection `sentinel-2-c1-l2a`) and AWS open data; Sentinel-1 from Microsoft
  Planetary Computer (RTC, or GRD that the tool geocodes and calibrates itself); passes not yet
  processed are listed from the Copernicus Data Space catalogue; terrain and the land mask from
  the Copernicus GLO-30 DEM on AWS; the geoid from PROJ. NISAR from NASA's ASF archive: search is
  public, reading data needs a free Earthdata Login (see `references/nisar.md`).
- **ADS-B** for `s2tool.py find` can come from any source as a CSV: `--track track.csv` with
  columns `time,lat,lon,alt_geom_ft,alt_baro_ft` (time as ISO 8601 or epoch seconds; either
  altitude may be blank). This needs no account. `find --hex HEX` and `identify` fetch ADS-B from
  the Hexbird HTTP API (`$HEXBIRD_API_BASE`, default `https://hexbird.io`, and `$HEXBIRD_TOKEN`).
  `identify` searches every aircraft near a point, so it needs Hexbird; without a token, get the
  candidate tracks from your own source and run `find --track` on each.
- **Mapped structures** (bridges, turbines, platforms, buoys) for `s1tool.py ships` come from
  OpenStreetMap through the Hexbird HTTP API. Without `$HEXBIRD_TOKEN`, `ships` says "OSM
  structures unavailable" and relies on the other-pass check for fixed objects. That check
  catches wind farms and platforms but not bridges, which move between orbits (see Sentinel-1
  below), so look harder at targets near bridges.

`s1tool.py` caches downloads in `$S1TOOL_CACHE`, or `~/.cache/s1tool` by default; `nisartool.py` in
`$NISARTOOL_CACHE`, or `~/.cache/nisartool`.

A fourth script, `scripts/vesselnet.py`, runs Ai2's trained vessel detectors on whole Sentinel-2
tiles and Sentinel-1 scenes (see "Trained vessel detectors" below). It needs a one-off
`vesselnet.py setup` that installs the models and their own Python environment (~6 GB) in
`$VESSELNET_HOME`, or `~/.cache/vesselnet` by default.

A fifth, `scripts/flying41.py`, finds aircraft in flight anywhere in a Sentinel-2 tile without
ADS-B (see "Which aircraft are in this tile?" below). It caches its 1.1 MB model and the L1C bands
in `$FLYING41_CACHE`, or `~/.cache/flying41`.

## Sentinel-2 commands

```
s2tool.py scenes LAT LON START END [--max-cloud 60]   # passes over a point, with the time the point was imaged
s2tool.py when ITEM LAT LON                           # imaging time, viewing angle and detector at a point
s2tool.py find ITEM --hex HEX [--out DIR]             # is this aircraft in the image? fit + overlay PNG
s2tool.py find ITEM --track track.csv                 # same with any ADS-B source (time,lat,lon,alt_geom_ft,alt_baro_ft)
s2tool.py identify ITEM LAT LON [--radius-km 15]      # which ADS-B aircraft made the streak near this point?
s2tool.py crop LAT LON SIZE_M ITEM [ITEM ...] [--grid N] [--nir] [--out PNG]   # images to look at; N = cells per side (e.g. 8), not metres
s2tool.py ships ITEM LAT LON SIZE_M [--compare ITEM2] [--out PNG]   # ship candidates as a contact sheet
s2tool.py ship-motion ITEM1 LAT1 LON1 ITEM2 LAT2 LON2 # speed and course from two sightings
```
ITEM is an Earth Search item id such as `S2B_T30UXA_20261014T110010_L2A`; get it from `scenes`.
`scenes` also lists passes already on Copernicus Data Space but not yet on Earth Search (the
first hour or two after a pass): the pass exists, but no tool can read it yet; try again later.
`find`/`identify` write a JSON result and an overlay PNG (to `s2out/` by default) that is good to
show people: the image, the ADS-B path where the satellite sees it, and the predicted band
positions. `crop` and `ships` write `crop.png` and `ships.png` in the working directory unless you
pass `--out`.

Typical times: `scenes` 5-15 s, `when` 3 s, `find` 10-30 s, `identify` 5-15 s per nearby aircraft
(keep the radius small in busy airspace), `crop` 5-15 s per scene at any size (wide crops are read
downsampled), `ships` 10-25 s for a 30 km box. Use these tools rather than writing your own
scanners: reading full-resolution bands over tens of km in your own script takes many minutes.

## Timing: the trap everyone falls into

- The time of a scene is the tile's `SENSING_TIME` (granule metadata; Earth Search's `datetime`).
  Never use the time in the datatake id (`GS2B_20261014T110009_...`) or the product name: that is
  when the satellite started imaging the whole strip, often thousands of km and many minutes away.
- A tile is 110 km tall and takes ~15 s to image; points further north are imaged earlier. The
  tool's model: `t = SENSING_TIME + 0.3 s - 0.126 s per km north of the tile centre`, good to
  ~2.4 s rms (worst 5.6 s). `scenes` and `when` print it. Use the fitted time from `find` when you
  have an aircraft: it is good to ~0.1 s.
- Compare against ADS-B at that moment, not at closest approach. An orbiting aircraft passes the
  same spot many times; only the pass at the imaging time counts, and its direction of travel must
  match the fringe.
- Two satellites can image the same place minutes apart (S2A/S2B/S2C overlap, adjacent orbits).
  Check which scene the user is looking at; an aircraft is usually in only one of them.
- Copernicus Browser shows the date and, with its time filter, roughly the pass time; find the
  matching item with `scenes`.

## How an aircraft appears (why the fringe looks the way it does)

- Band timing after the first band: B08 (NIR) +0.264 s, B03 (green) +0.527 s, B04 (red) +1.005 s.
  On odd-numbered detectors B02 (blue) comes first; on even-numbered detectors the order is
  reversed (B04 first). The 12 detectors are strips across the swath, so the colour order of a
  streak flips depending on where in the swath it is. `when` and `find` report the detector.
- Each band shows the aircraft where it was at that band's time, displaced away from the
  satellite by `height x tan(view zenith)` (view zenith 0-12 deg: ~0.7-1.3 km of displacement at
  FL350). The orthorectified image puts the ground right; aircraft are not on the ground.
- Height is above the terrain the image was orthorectified to: ADS-B geometric altitude (WGS84
  ellipsoid) minus geoid minus terrain. The tool does this. A fixed sea-level assumption is fine
  at sea and badly wrong over high ground (Denver is 1,600 m up).
- Fringe = motion during ~1 s plus inter-band parallax. The parallax runs roughly along the
  satellite's ground track (about north-south) with size ~height x 0.0095 (about 100 m at FL350),
  so a high aircraft flying east-west shows a fringe tilted 20-25 deg off its track, and a slow
  high one more. This is expected; `find` predicts the tilt and the measured fringe should match it.
- Typical streaks: airliners at cruise 200-350 m long (20-35 px); a light aircraft at 1,000 ft
  ~40 m (4 px). An aircraft on the ground has no fringe at all.
- High aircraft often trail a contrail. It shows as three colour-offset parallel stripes; the
  aircraft is the dot at the head. A match on the stripes means the aircraft is there but the fit
  locked onto its contrail.

## Workflows

**Did the satellite catch aircraft X?** `scenes` for the place and date (pick low-cloud scenes),
then `find ITEM --hex HEX` (or `--track` with your own ADS-B). Read the verdict and flags, then
look at the overlay PNG yourself.

**What made this streak?** (someone shares a Sentinel-2 crop with a colour fringe) Get the scene
(`scenes` at their coordinates and date; ask which pass if there are two), then `identify ITEM LAT
LON --radius-km 5-15`. A real match has its image position within ~100 m of the streak, time
within the model's +-7 s, four bands seen, a matching fringe direction, and few flags. If nothing
matches: aircraft without ADS-B (many military, some GA), a balloon, a bird flock, or a different
scene. Say what you checked.

**Which aircraft are in this tile?** (a survey, or aircraft that may not be on ADS-B) Run
`flying41.py ITEM [ITEM ...] [--min-score 0.5] [--out DIR]`. It runs the flying-airplane detector of
Segundo et al. (2021, MIT licence) over the whole 110 km tile and writes `detections.json` and
`sheet.png` (the tile with numbered detections and a 640 m chip of each) to `flying41_out/<ITEM>/`,
with each detection's position, score and per-pixel imaging time. Then run `identify ITEM LAT LON
--radius-km 3` on each detection; a detection with no ADS-B match is an unidentified moving object
until you have looked at its chip (three clean colour copies in a row).
- Tested on 8 tiles over the English Channel, northern France and Belgium (Sep-Oct 2026) against
  every airborne ADS-B aircraft in them. Found: airliners 32/36, business jets 4/6, turboprops
  0/3, light aircraft 2/12. Detections are mostly real: by eye, ~95% of those scoring >= 0.5 and
  ~99% of those >= 0.75 were aircraft; the false ones were farm buildings and villages.
- So an airliner it misses is worth a `find`, but a missing light aircraft, turboprop or helicopter
  means nothing. Use `find` for a known aircraft: it is far more sensitive.
- Neighbouring tiles overlap by ~10 km: the same aircraft can appear in two tiles' results.
- It needs L1C, which appears ~1-2 h after the pass; it downloads ~300 MB of bands per tile, then
  takes about a minute per tile on Apple Silicon (MPS).
**Find a ship** (for example the ship a helicopter was working with):
1. Use ADS-B for hints. Helicopters that descend to deck height offshore and stay there, tracks
   that end offshore, and low slow orbits mark ships. Read frozen positions correctly: when ADS-B
   goes altitude-only, the reported lat/lon stops updating (`seen_pos` grows). The last fix is a real
   position at the time it was received (if that is offshore, the aircraft was offshore). After it,
   the aircraft is somewhere it could reach from that fix in the time since; if altitude reports keep
   coming and stay low (a few hundred ft, or deck height), it is still close by and low, on or near a
   ship, and still in range of the same receivers. Start the ship search around the last fix, out to
   the distance it could fly before it went low, and say what the frozen data does and doesn't show.
   If the area is bigger than a few 30 km boxes, or the sea is rough (whitecaps swamp `ships`
   with thousands of candidates), run `vesselnet.py s2` on the whole tiles instead, and then use
   steps 4-6 on its longest detections (see "Trained vessel detectors").
2. Search the clue's own area, not some other aircraft's patch: run `scenes` at the clue's
   coordinates to get the tile(s) covering it. A box can run off a tile: the part outside shows as
   no data (black or blank) in crops and yields nothing in `ships`. If any of your area is missing,
   run `scenes` at a point in the missing part and search that neighbouring tile too (tiles overlap
   by ~10 km; the same pass images neighbouring tiles seconds apart).
3. Pick the search box from those clues (where a helicopter could have got to from its last fix,
   a track's end, a loiter), at most a few tens of km. Run `ships ITEM LAT LON SIZE_M --compare
   ITEM2` (ITEM2 = another scene of the same tile, to drop turbines and platforms) and look at the
   contact sheet it writes: it shows up to 24 one-km chips of bright compact objects on water away
   from cloud fields. Judge each one yourself; most are small clouds. Then `crop ... 1500` around a
   good candidate at full resolution to see the hull and wake. For context or big wakes, `crop` at
   6-40 km (downsampled: ships vanish at that scale, wakes don't always).
4. Ships are bright compact hulls with a wake trailing behind. In the case we checked, the
   brighter end of the streak was the bow; confirm the heading with a second sighting. Clouds are
   fluffy with dark shadows offset towards the sun's opposite side; wind turbines, platforms and
   buoys are fixed points (often with a long thin shadow) that appear in every scene.
5. With two scenes minutes apart (S2A/S2B/S2C overlaps), the ship has moved: at 10-20 kt about
   3-6 km in 10 min. Search the whole reachable disc, starting along the wake direction. Then
   `ship-motion` gives speed and course; it should agree with the wake heading. Run it before
   judging a candidate's speed or type: don't rule a ship in or out (as "a fast ferry" or "too
   fast/slow to be the one") from its wake or looks. A long, bright wake can come from a ship
   making 10 kt.
6. Size: hull length is hard to read at 10 m; the measured extent includes wake. Treat length as
   +-50 m at best and never name a ship from imagery alone. AIS or an official source names ships.

**Look at anything else** (an airfield, a carrier, a runway): `crop` with `--grid` and look. Use
`--nir` (NIR false colour) to separate vegetation and water.

## Judging a match

`find` sets `detected` only with 3+ bands, significance >= 6, a plausible time, not on cloud, and
a fringe in the predicted direction. Read the flags:
- `imaging time ... from the timing model`: almost always a false match (field edges, roads, cloud).
- `match sits on cloud`: false, even if the time looks fine.
- `low aircraft over land`: ground texture can mimic a fringe. Check the overlay by eye; real ones
  have three clean, equally spaced colour blobs on the predicted crosses.
- `ADS-B track does not cover`: positions are too sparse near the imaging time; the fit is weaker.
- `fit_rms_m` under ~15 m and measured fringe within ~10-15% and ~5 deg of the prediction are strong.

Always look at the overlay before saying an aircraft is or isn't there. An aircraft that isn't
found may be under cloud, over bright or busy ground, too low and slow, or outside the scene.

## Reporting

- State the scene and the moment: "Sentinel-2B, 14 Oct 11:07:15Z", and that this is the per-pixel
  time, not the strip time.
- Say what matched: position, direction and speed from the fringe vs ADS-B ("170 kt toward 035
  deg vs ADS-B 173 kt on 036"). If it fits to ~10 m with all bands, say it's a confident match;
  don't call it "plausible, not proof" when it isn't.
- If you only had the image and no ADS-B match, say it's an unidentified moving object.
- If someone else found the image, credit them.
- Include the overlay PNG (`find` / `identify` write it): it shows the match better than words do.
- Use the fitted time from `find` (e.g. 11:07:15Z) as the moment the aircraft was imaged, not the
  model estimate.
- Credit line for any image you share: "Contains modified Copernicus Sentinel data [year]".

## Sentinel-1 (radar): ships by day or night, through cloud

```
s1tool.py scenes LAT LON START END                      # radar passes over a point, imaging time there
s1tool.py when ITEM LAT LON [--sog KT --cog DEG [--at TIME]]   # geometry; where a moving ship appears
s1tool.py ships ITEM LAT LON SIZE_M [--min-db -6] [--out DIR]  # ship candidates, contact sheet + JSON
s1tool.py crop LAT LON SIZE_M ITEM [ITEM ...] [--pol vv|vh] [--out PNG]
```
ITEM is a GRD id such as `S1D_IW_GRDH_1SDV_20261012T170109_20261012T170134_004985_009693`, from
`scenes`. `ships` writes `s1_ships/s1_ships.png` and `s1_ships.json` unless you pass `--out`.
Typical times: `scenes` 10-30 s, `when` 2 s, `ships` 1.5-3 min for a 40 km box (it also reads
three earlier passes; `--compare 0` skips them), `crop` 20-60 s per scene up to ~20 km. Wider crops
read the whole GRD to geocode it and can take many minutes (a 150 km crop of two passes took ~15
min); for a wide overview use a smaller crop or the browse images.

When it helps: Sentinel-1C and 1D pass near 06:00 (descending) and 18:00 (ascending) local solar
time, never at Sentinel-2's ~10:30, and see a place every 1-3 days. Use it when Sentinel-2 is
cloudy or dark, or for a ship's position at dawn or dusk (with Sentinel-2, a track across the
day). It can't confirm a Sentinel-2 sighting at the same moment. NISAR also passes near 06:00 and
18:00, so the two radars can see a place within an hour or two of each other (44 min apart at
Anaheim on 14 Oct 2026; 2 h 15 min at 59N in the Baltic on 22 Nov 2026): use one to confirm a short-lived object in the other. Passes appear ~4 h after
imaging; `scenes` also lists ones so far only on Copernicus Data Space.

Reading it:
- VV (sent and received vertical) is the main channel: ships, platforms and turbines are bright, and
  a rough sea is brighter than a calm one. VH (cross-polarised) is darker and less affected by
  waves; ship superstructure shows well in it. A bright cross around a target is the radar's
  sidelobes, not its shape. Pixels are 10 m, resolution ~20 m: no colour, type or name.
- `ships` flags targets also seen in earlier passes (fixed, or a ship anchored there for days) and
  targets at mapped structures (bridges, turbines, platforms, buoys; needs Hexbird, see above).
  Look at the contact sheet: a ship is a compact blob or a streak; a moving one is often smeared
  along the satellite track. Report "fixed" as a flag rather than silently dropping the target.
- Bridges sit tens of metres up, so each orbit displaces them differently towards the satellite and
  their returns vary pass to pass; the other-pass check misses them and only OSM catches them.
- Ghosts: a very bright target (a big ship, a platform, a bridge, port cranes) makes faint copies
  ~4.6-5.8 km away along the satellite track, about 30 dB fainter and often smeared, so one can
  read as a long ship. A ghost is not an object. Over open water it looks exactly like a ship with
  no AIS. `ships` flags a candidate as a possible ghost when a target 25 dB or more brighter sits
  at that distance, and names it. Never report a flagged target as a ship, least of all a "dark"
  ship. In the benchmark 2 of 23 unexplained detections were ghosts of 300-400 m ships.
- Benchmark (99 AIS ships in Danish waters, Oct 2026): every ship >=100 m found, 14/16 at 50-100 m,
  19/26 at 15-50 m, 3/9 under 15 m; ~1.5 unexplained detections per 1000 km2. Small slow boats,
  ships alongside others and ships in harbour are often missed. `--min-db -12` finds more small
  boats at ~4x the false alarms, and more ghosts. A target with no AIS match may be a ship without
  AIS, or something the flags missed: say it is unexplained, not that it is a ship hiding.
- On the same benchmark Ai2's trained detector (`vesselnet.py s1`, below) did better: 87/99 at
  score >= 0.9 with 1.2 unexplained per 1000 km2, including 6/9 boats under 15 m. Use it to count
  or survey ships over a wide area, and `ships` for small boxes, ghost and fixed-object flags, and
  calibrated dB.
- Moving targets are displaced along the satellite track by ~120 m per 1 m/s of speed along the
  radar's line of sight (up to ~500 m for a ship at 20 kt). To check whether a known ship (from
  AIS, or from Sentinel-2 and `ship-motion`) is a given detection, run `when ITEM LAT LON --sog KT
  --cog DEG --at TIME`: it dead-reckons to the radar's imaging time and applies the shift. Within
  ~100 m is a good match. Imaging times from `when` and `ships` are good to ~0.01 s.
- Aircraft in flight are displaced by kilometres and smeared: don't look for them in radar images,
  and don't read "not there" as anything. Parked aircraft show as bright targets; for parked
  aircraft use NISAR (finer pixels, HH and HV) where it has a pass, see NISAR below. Don't run
  published SAR aircraft detectors (SARDet-100K/MSFA and similar, trained on ~1 m commercial or
  airborne SAR) on Sentinel-1 or NISAR: on ~1,000 parked aircraft at Davis-Monthan they found none
  at 10 m or 5 m, resampled or not, and reported "ships" on dry land.
- A bright stripe across the image is radio interference from a C-band emitter, not a feature on
  the ground: see `references/rfi.md`. Sentinel-1 cannot see GPS jammers.
- If someone shares a radar image (grey or false-colour, VV/VH labels, crosses around ships), the
  Sentinel-2 methods (bands, fringe, `s2tool`) don't apply to it.

**Checking a radar image**, for example "are these ghosts or other ships?". Run the tools before
answering; offsets and brightness read off a screenshot are unreliable:
1. Find the pass with `scenes`, from the place and the time on the image.
2. Run `ships` on a box covering the targets. It returns calibrated positions, dB and flags; the
   screenshot's stretch and scale are unknown.
3. For each pair (a bright target and a fainter one), compare their offset with the ghost
   geometry: `when` gives the track direction, and the ghost distance D is in the `ships`
   flags or ~4.6-5.8 km. A ghost is at D along track, within ~50 m across, and ~25-30 dB
   fainter, and all ghosts in one scene share the offset. Otherwise it's a real target.
4. Check other passes with `scenes`. Note which satellite and orbit each one is: S1C and S1D
   a day apart do not see from the same geometry, so an artefact won't repeat in the same
   place but ships travelling together will.

Multipath and sidelobe artefacts sit within ~100 m of the ship, never km away.
`references/validation.md` has a worked example of this recipe (two "offset dots" that turned out
to be real vessels) and the benchmark details.

Reporting radar results: "Sentinel-1D radar, 12 Oct 17:01:28Z", the target's position, and that
radar can't name a ship. Readers can't see the tool's numbering: give positions, or include
`s1_ships.png` if you refer to targets by number. Credit: "Contains modified Copernicus Sentinel
data [year]".

## Trained vessel detectors (vesselnet.py): whole tiles and scenes

```
vesselnet.py setup                                       # one-off: models + their venv (~6 GB, 10-20 min)
vesselnet.py s2 ITEM [ITEM ...] [--min-length M] [--out DIR]   # Sentinel-2 tiles (ITEM from s2tool scenes)
vesselnet.py s1 ITEM [--historical ITEM] [--threshold 0.7] [--min-length M] [--out DIR]   # Sentinel-1 GRD scene
vesselnet.py sheet DIR [DIR ...] [--min-length M] [--top 24] [--sheet PNG]   # redo the table and contact sheet
```
These are the detectors Ai2 runs for Skylight ([allenai/rslearn_projects](https://github.com/allenai/rslearn_projects),
Apache-2.0): Faster R-CNN on Swin backbones, plus a second model per satellite that predicts each
vessel's length, width, type, speed and heading. Use them for wide searches (whole 110 km tiles or
250 km scenes), rough seas, or a short list of big ships; use `s2tool.py ships` and `s1tool.py ships`
for small boxes, fixed-object and ghost flags, and calibrated radar values.

- Inputs: `s2` takes an Earth Search L2A id from `s2tool.py scenes` (it finds the matching L1C
  product, which the model reads from Google's public Sentinel-2 bucket) or an L1C product id. L1C
  appears ~1-2 h after the pass, earlier than L2A. `s1` takes a GRD id from `s1tool.py scenes`,
  picks a historical scene of the same relative orbit ~60 days earlier (the model compares the two
  to tell ships from fixed structures; override with `--historical`), and downloads both as VV/VH
  GRD from Planetary Computer (~1.6 GB per scene, cached in `$VESSELNET_HOME/s1`). GRD appears ~4 h
  after the pass.
- Output in `vesselnet_out/<scene>/` (or `--out`): `out.geojson` (one point per vessel with score
  and attributes), `crops/` (RGB or VV/VH chips), and `sheet.png`, a contact sheet of the longest
  detections with their predicted size, type, speed and heading. The table it prints is sorted by
  predicted length. Neighbouring S2 tiles overlap, so the same ship can appear in two runs; `sheet`
  over several directories merges them.
- Ai2 drops detections within 50 m of known marine infrastructure. The S1 score threshold
  defaults to Ai2's 0.7, which suits a search for one ship. Before calling any detection
  unexplained or a "dark" ship, use only those scoring >= 0.9: on the AIS benchmark that cost 3 of
  99 ships and cut unexplained detections from 4.8 to 1.2 per 1000 km2. The S2 detector reports
  nothing below a score of ~0.83, so it has no threshold to lower.
- Sentinel-2 misses ships near cloud, not only under it: thin cloud or cumulus within ~300 m hid
  more than half the ships it missed. A miss in a cloudy scene means nothing; use Sentinel-1.
- Ship types: `cargo`, `tanker`, `passenger`, `service`, `tug`, `pleasure`, `fishing`,
  `enforcement`, `sar`. They come from AIS training labels and there is no military class: a
  warship gets one of these (the two carriers below came out as "tanker" and "passenger"). Never
  report the type of a possible warship. Use the predicted length and the crop instead. For
  merchant ships and fishing boats the type is usually right (Sentinel-1 70/86 against AIS, all 20
  fishing boats; the usual error is tanker called cargo); say it is the model's guess.
- Length is the useful attribute. To shortlist a big ship, filter with `--min-length` (for a
  284 m carrier, 230 m) and look at the crops: a carrier is a wide, uniform grey block in
  Sentinel-2 and a broad diffuse patch in Sentinel-1 VH, while merchant ships are narrow, often
  with red or multicoloured decks, and show as bright lines with wakes in radar. Sentinel-1
  widths come out low (38 m for a 73 m wide carrier). Confirm candidates with `s2tool.py crop` or
  `s1tool.py ships`, and never name a ship from the model alone.
- Times on an Apple M3 Pro (MPS): ~3.5 min per Sentinel-2 tile, ~25 min per Sentinel-1 scene plus
  downloads. A CUDA GPU is much faster. If a run fails, the log is `log.txt` in the output
  directory.
- AIS benchmark (Danish waters, 12 Oct 2026; same boxes, open-water mask and matching as the
  `s1tool.py` benchmark). Sentinel-1 (99 ships, 15,200 km2): found at score >= 0.9 46/47 ships
  >= 100 m, 14/16 at 50-100 m, 21/26 at 15-50 m, 6/9 under 15 m; 1.2 unexplained per 1000 km2.
  Sentinel-2 (88 ships on 11,700 km2 of clear water): 17/35 with no cloud within 300 m (6/6
  >= 100 m, 3/4 at 50-100 m, 7/15 at 15-50 m, 0/8 under 15 m), 20/53 with cloud nearby; 0.6
  unexplained per 1000 km2. Attributes against AIS (S1 / S2): length median error 6 m / 4 m,
  heading 4 / 3 deg (no 180 deg flips), speed 0.8 / 0.3 kt. One pass each.
- Validation (two known carriers, Oct 2026, positions from a public Bluesky analyst): HMS Queen
  Elizabeth in Sentinel-2B, 13 Oct, tile T30UUB: found 30 m from the true position, score 1.00,
  275 x 48 m. HMS Prince of Wales in Sentinel-1D, 18 Oct 17:49Z: found 70 m away, score 0.92,
  277 x 38 m, one of 12 detections of 230 m or more out of 297. Ai2 reports 77% precision and 79%
  recall for the Sentinel-2 detector on its validation set. Details in `references/validation.md`.

## NISAR (L-band radar): parked aircraft, sites, interference

```
nisartool.py scenes LAT LON START END [--release any|validated|provisional|beta]   # passes; no login needed
nisartool.py crop LAT LON SIZE_M GRANULE [GRANULE ...] [--gcov] [--looks 10] [--markers CSV]   # north-up HH, HV, HV-HH
nisartool.py blobs LAT LON GRANULE [--size-km 120] [--max 3] [--min-db 6] [--pol HV|HH]   # interference blobs and where they centre
nisartool.py rfimeta GRANULE [--pol HV] [--height M] [--tone-frac 0.05]   # what NISAR's RFI filter flagged; rough ground positions
nisartool.py rawfix LAT LON GRANULE [GRANULE ...] [--kind auto|pulse|noise] [--freq-mhz F]   # emitter position from the raw echoes
```
`--markers` is a CSV with `lat` and `lon` columns (optional `label`), so the ADS-B track CSV used by
`s2tool.py find --track` works.
GRANULE is a name from `scenes` (any of GCOV, GSLC, RSLC; each command switches product). Read
`references/nisar.md` before aircraft or site work and `references/rfi.md` before interference
work: they hold the modes, releases, accuracy and traps. Key points:
- Pixels: 5 m (GSLC) in the 40 MHz mode over North America and parts of Asia; 10 x 5 m elsewhere on
  land. Passes near 06:00 and 18:00 local solar time at low latitudes (ascending about 04:15 at 59N),
  about twice per 12 days per area.
- Three releases: BETA (a subset of passes Oct 2025-Jan 2026: uncalibrated, nothing removed by the
  RFI filter), PROVISIONAL (17 June-21 Oct 2026 plus selected frames back to Oct 2025) and VALIDATED
  (every pass since 21 Oct 2026, being back-filled to Sep 2025). The last two are calibrated and RFI
  filtered; `scenes` shows a pass held in both once, as VALIDATED. No data 27 Jul-10 Aug 2026. The
  filter removes radar blobs from images but not always-on interference (Kaliningrad, Vladivostok,
  the Baltic GPS L2 jammer of Nov 2026); its record stays in RSLC and shows that a removed emitter
  was there and its frequency, but places it only roughly (tens of km).
- Image products appear 2-3 days after a pass (56 hours in the one case timed); raw data within
  hours. `scenes` lists a pass that has only raw data so far under "Imaged but not processed yet".
  Never report "no NISAR pass" for a date less than 3 days old unless that list is empty too, and
  run `scenes` again later. On 22 Nov 2026 we recorded "no NISAR pass" over the northern Baltic;
  the pass of 02:51Z was published 56 hours later and showed the jammer.
- GPS jammers: NISAR hears GPS L2 (1227.6 MHz) but not L1, the band aircraft and ships use. One
  case so far (northern Baltic, 22 Nov 2026): a 35 km blob that survived the filter, and in
  `rfimeta` a band about 1.5 MHz wide centred on 1227.6 MHz. The recipe (baseline passes, ADS-B at
  the pass time, comparing with ADS-B fits made at other times, ships inside the blob) is in
  `references/rfi.md` under "GPS jammers".
- Parked aircraft: rows of large aircraft in the open are visible; aircraft at gates are lost in
  building glare; a lone aircraft is a bright spot among other bright spots. Detection rates have
  not been measured, and there is no trained detector for it: published SAR aircraft models
  found none of ~1,000 aircraft at Davis-Monthan in 5 m GSLC (see Sentinel-1 above). Aircraft
  work in NISAR is visual. HV showed fewer bright spots than HH and fades some walls and fences; whether
  it helps or hurts aircraft detection is untested.
- Locating an emitter: `rawfix` reads the raw echoes, which the RFI filter never touches, so it
  works on every recent pass. Single-pass fixes were 0.1-2.7 km (median 2.0) from 8 known radars;
  passes from both directions combine into one fix. LAT LON is only a rough starting point (an
  `rfimeta` hotspot or a blob). It reads about 1.4 GB per pass (a few minutes); continuous
  interference such as jamming (`--kind noise`) streams the whole swath (tens of GB) and is
  untested against a known transmitter. Details and traps in `references/rfi.md`.
- Interference blobs (BETA): the brightest point was within ~8 km of known radars in 13 of 14
  tests. Hills inside a blob are most likely imprinted by the terrain correction; don't read them
  as evidence of reflected interference.
- For `rfimeta`, check each frequency's `flag_status` in the JSON. `no_frequency_bins` means the
  flag analysis was unavailable after tone exclusion, not that no emitter was present. The full
  spectrum and available level hotspots still help; interpretation is in `references/rfi.md`.
  The top frequency at a hotspot can be a background tone (1239.0 MHz) even over a radar: read all
  three `main_freqs_MHz`.
- Change between dates: compare passes of the same track. An ascending and a descending pass look
  from opposite sides, so buildings change brightness between them whatever happened on the ground.
  `scenes` shows adjacent frames of one pass as one pass ("also in frame ..."): use either.
- Streaming windows takes seconds to a couple of minutes; never download whole files (1.5-26 GB).
  Without a login, NASA Worldview/GIBS has daily 15.6 m false-colour mosaics of PROVISIONAL data
  (URL in `references/nisar.md`) that show aircraft rows and strong interference.
- Quad-pol (`QP`) passes have bands of missing data across the swath.
- Credit: "Contains NASA-ISRO NISAR data, NASA/JPL-Caltech/ISRO, distributed by ASF DAAC."

## Limits

Sentinel-2: 10 m pixels; nothing at night; cloud blocks it; tiles appear hours after the pass (Earth
Search L2A usually within ~2-6 h). Over land, bright or textured ground hides small aircraft. ADS-B
coverage and update rate limit the fit (17-20 s gaps are fine for straight flight, worse in turns).
Validated on 13 tiles over the English Channel, northern France and Belgium (S2A/B/C, Sep-Oct
2026; 22 aircraft from FL410 down to 950 ft, 7 false matches correctly flagged) and over Denver
(1,600 m terrain, land background, two low aircraft confirmed).

Sentinel-1: validated on one evening ascending pass over Danish waters (calm to moderate sea) plus
spot checks; small boats are under-sampled. See `references/validation.md`.

Trained vessel detectors (`vesselnet.py`): one AIS benchmark per satellite (Danish waters, one pass
each, ~90-100 ships), two known carriers and one rough-sea day.

Whole-tile aircraft detector (`flying41.py`): 8 tiles in one region (two passes) against ADS-B,
whose coverage there is thin; few turboprops and light aircraft, none over high or desert ground.

NISAR: raw-data fixes tested on 8 FAA ARSR-4 radars (one pass each) and the FAA radar at Boron
(4 passes); the continuous-interference mode has no ground truth, and neither does the one GPS L2
jammer case (Baltic, Nov 2026: blob only). Blob localization tested on 14 US
radars (one pass each) and one Arctic site; the RFI record's ground mapping is rough (11-97 km for the
strongest hotspot at 4 radars, 0.6-22 km over 48 passes at Boron). Aircraft work is
visual, at three sites, with no per-aircraft detection rates. Data needs an Earthdata Login. See
`references/validation.md`.
