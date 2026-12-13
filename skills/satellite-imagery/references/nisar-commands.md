# NISAR (L-band radar): parked aircraft, sites, interference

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
`nisar.md` before aircraft or site work and `rfi.md` before interference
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
  `rfi.md` under "GPS jammers".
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
  untested against a known transmitter. Details and traps in `rfi.md`.
- Interference blobs (BETA): the brightest point was within ~8 km of known radars in 13 of 14
  tests. Hills inside a blob are most likely imprinted by the terrain correction; don't read them
  as evidence of reflected interference.
- For `rfimeta`, check each frequency's `flag_status` in the JSON. `no_frequency_bins` means the
  flag analysis was unavailable after tone exclusion, not that no emitter was present. The full
  spectrum and available level hotspots still help; interpretation is in `rfi.md`.
  The top frequency at a hotspot can be a background tone (1239.0 MHz) even over a radar: read all
  three `main_freqs_MHz`.
- Change between dates: compare passes of the same track. An ascending and a descending pass look
  from opposite sides, so buildings change brightness between them whatever happened on the ground.
  `scenes` shows adjacent frames of one pass as one pass ("also in frame ..."): use either.
- Streaming windows takes seconds to a couple of minutes; never download whole files (1.5-26 GB).
  Without a login, NASA Worldview/GIBS has daily 15.6 m false-colour mosaics of PROVISIONAL data
  (URL in `nisar.md`) that show aircraft rows and strong interference.
- Quad-pol (`QP`) passes have bands of missing data across the swath.
- Credit: "Contains NASA-ISRO NISAR data, NASA/JPL-Caltech/ISRO, distributed by ASF DAAC."
