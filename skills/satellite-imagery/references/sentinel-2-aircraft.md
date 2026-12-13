# Matching aircraft in Sentinel-2

Sentinel-2 (S2A, S2B, S2C) images the Earth at 10 m per pixel in a 290 km swath, on daytime
descending passes around 10:00-11:30 local solar time, revisiting a given place every 2-5 days.
Moving aircraft show up as a short streak of separate blue, green and red copies (the bands are
imaged fractions of a second apart). Ships show up as bright hulls with wakes. With an ADS-B track
you can predict exactly where an aircraft should appear and check it to within a pixel.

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
