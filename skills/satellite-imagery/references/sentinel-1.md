# Sentinel-1 (radar): ships by day or night, through cloud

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
  the ground: see `rfi.md`. Sentinel-1 cannot see GPS jammers.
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
`validation.md` has a worked example of this recipe (two "offset dots" that turned out
to be real vessels) and the benchmark details.

Reporting radar results: "Sentinel-1D radar, 12 Oct 17:01:28Z", the target's position, and that
radar can't name a ship. Readers can't see the tool's numbering: give positions, or include
`s1_ships.png` if you refer to targets by number. Credit: "Contains modified Copernicus Sentinel
data [year]".
