---
name: satellite-imagery
description: >-
  Find satellite passes and imaging times, match aircraft or colour fringes to ADS-B tracks,
  detect ships and inspect radar interference in Sentinel-2, Sentinel-1 and NISAR imagery.
  Use for scene IDs, satellite screenshots, map coordinates, whole-tile surveys and radar
  artefact checks.
---

# Aircraft, ships and radio interference in Sentinel-2, Sentinel-1 and NISAR imagery

## Choose the workflow

Use the command list below for Sentinel-2 pass times or crops. For other tasks read only the relevant guide.
Paths in the table are relative to this skill.

| Task | Guide |
| --- | --- |
| Match a streak to a track, verify a flight or survey a tile with `flying41.py` | [Sentinel-2 aircraft](references/sentinel-2-aircraft.md) |
| Inspect ships, wakes or motion in daylight | [Sentinel-2 ships](references/sentinel-2-ships.md) |
| Find radar passes or vessels through cloud, check ghosts and fixed objects | [Sentinel-1](references/sentinel-1.md) |
| Run whole-scene vessel detection on either Sentinel sensor | [Trained detectors](references/trained-detectors.md) |
| Search NISAR passes and select a product | [NISAR commands](references/nisar-commands.md) |
| Read radar imagery of sites or parked aircraft | [NISAR interpretation](references/nisar.md) |
| Interpret radio interference | [Radar interference](references/rfi.md) |
| Check benchmark results, limitations or a worked comparison | [Validation](references/validation.md) |

Keep the project as the working directory. Resolve script names in all guides against the loaded skill's
`scripts/` directory and run them with `uv run`. Record the product ID, imaging time at the point in UTC,
area searched, missing coverage, uncertainties and imagery credits. Distinguish an empty search from
incomplete catalogue results. Give UTC offsets in track CSVs. Naive ISO times are assumed UTC.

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
- **Sentinel imagery** needs no account. Sentinel-2 L2A from the Earth Search STAC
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
  catches wind farms and platforms but not bridges, which move between orbits (see the Sentinel-1
  guide), so look harder at targets near bridges.

`s1tool.py` caches downloads in `$S1TOOL_CACHE`, or `~/.cache/s1tool` by default; `nisartool.py` in
`$NISARTOOL_CACHE`, or `~/.cache/nisartool`.

A fourth script, `scripts/vesselnet.py`, runs Ai2's trained vessel detectors on whole Sentinel-2
tiles and Sentinel-1 scenes (see the trained detectors guide). It needs a one-off
`vesselnet.py setup` that installs the models and their own Python environment (~6 GB) in
`$VESSELNET_HOME`, or `~/.cache/vesselnet` by default.

A fifth, `scripts/flying41.py`, finds aircraft in flight anywhere in a Sentinel-2 tile without
ADS-B (see the aircraft guide). It caches its 1.1 MB model and the L1C bands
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

**Look at anything else** (an airfield, a carrier, a runway): `crop` with `--grid` and look. Use
`--nir` (NIR false colour) to separate vegetation and water.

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
