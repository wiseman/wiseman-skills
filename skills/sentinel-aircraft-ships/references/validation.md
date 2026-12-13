# Validation notes

Background for the numbers in SKILL.md. Read this when you need to explain how far to trust a
result, or want a worked example of checking a radar image for ghosts.

## Sentinel-2 aircraft (13 tiles, 22 Sep - 14 Oct 2026, Channel / northern France / Belgium)

- Imaging-time model `SENSING_TIME + 0.3 s - 0.13 s/km north of tile centre`: rms 2.4 s, max
  5.6 s over 13 confirmed aircraft in 9 tiles (S2A/B/C). `find` searches +-7 s.
- Band spacing measured on one aircraft matched the band timing ratios (0 : 38 : 76 : 146 m).
- Band order reverses on even-numbered detectors (alternate detector modules are mounted
  reversed). Before this was modelled, every even-detector fringe pointed opposite to its ADS-B
  track; with it, all 22 confirmed detections agree in direction.
- 79 aircraft searched, 32 flagged, 25 confirmed by eye (22 aircraft + 3 contrail matches), 7 false.
  By height, flagged/searched: <1 km 5/13, 1-3 km 2/7, 3-6 km 0/7, 6-9 km 8/13, 9-14 km 17/39.
  Lowest: a Robin DR400 at 1,350 ft and a Tecnam twin at 950 ft over water.
- False matches were fields, roads, buildings and cumulus. Most had an imaging time more than 9 s
  from the model; the rest were low, slow aircraft over land or matches sitting on cloud with a
  plausible time. Hence the cloud and low-over-land flags.
- Many aircraft couldn't be tested: the ADS-B track didn't cover +-25 s of the imaging time
  (positions ~15-20 s apart) or the path left the tile.
- The same aircraft seen in two overlapping tiles comes out at the same absolute time (+-0.5 s).

### Ship found from a helicopter's ADS-B (14 Oct 2026)

A Wildcat helicopter's last position fix was 10:40Z at 50.736, -0.363; after that ADS-B was
altitude-only (100 ft at 10:44, 255-830 ft 11:08-11:28), consistent with a deck landing. The
frozen position was not its location. S2B at 11:07:04Z showed a ship with a wake at
50.7193, -0.2088, 11 km east of the last fix; S2A at 11:17:14Z showed it again at 50.6965, -0.2328:
3.05 km in 610 s, 9.7 kt on 214 deg, matching the wake axis and the bright (bow) end. Identity
unknown without AIS. Lessons: search the whole reachable disc between passes, use the wake axis and
bright end as a heading prior, and difference two scenes to reject turbines and platforms.

## Sentinel-1 ship detection (AIS benchmark, 15 Oct 2026)

Ground truth: Danish Maritime Authority AIS. Scene: S1D 12 Oct 2026 17:00-17:01Z ascending, five
60 km boxes (Læsø, Anholt, Storebælt, Samsø, Skagerrak), 15,200 km2 of open water, 99 AIS ships.

- Moving-target shift model (d = -R * v_range_rate / V_sat along track): detections sit a median
  26-48 m from the predicted position (90%: 57-114 m), against 86-103 m from the raw AIS
  position. Ships up to 470 m off their AIS position land in place.
- Detector progression (VV peak >= -6 dB, contrast >= 8 dB; false alarm = detection with no AIS
  ship within 300 m, an upper bound because some are ships without AIS):

  | change                                                       | ships found | FA per 1000 km2 |
  |--------------------------------------------------------------|-------------|-----------------|
  | block-median background, DEM land mask, merge blobs < 150 m  | 84/98       | 12.8            |
  | + fixed = seen in other passes                               | 83/98       | 3.4-3.8         |
  | + 3 same-orbit passes, 120 m radius (turbine smear)          | 83/98       | 3.2             |
  | + OSM structures within 150 m (bridges, turbines, seamarks)  | 83/98       | 2.7             |
  | + VH peak >= -20 dB                                          | 83/98       | 1.5             |

- By AIS length: <15 m 3/9, 15-50 m 19/26, 50-100 m 14/16, >=100 m 47/47. With `--min-db -12`:
  90/98 (7/9 small boats) at 5.6 FA per 1000 km2.
- The Anholt wind farm (111 turbines) was 109 of 143 bright false alarms before the fixed check.
- The Storebælt bridge (deck ~65 m up) is displaced towards the satellite by different amounts on
  different orbits, and its returns vary; only the OSM check removes it. Without OSM, the bridge
  area gave 46 unexplained targets.
- A ship at anchor in the same spot for days was flagged "fixed" (1 of 99).
- Near other countries' coasts, ships outside Danish AIS coverage show up as unexplained.
- End-to-end in `s1tool.py`: RTC and GRD inputs give the same scores; positions agree to 10-30 m.

## Azimuth-ambiguity ghosts (16 Oct 2026)

Ghost distance D = PRF * lambda * R / (2 * V_sat), per subswath: ~5.0 km (IW1), ~4.6 km (IW2),
~5.8 km (IW3).

- 2 of the 23 benchmark false alarms were ghosts. Each had a target ~30 dB brighter at D, within
  0-20 m along track of the prediction: one of a 398 m container ship at 12 kt (+31.5 dB, 4.74 km
  away), smeared along track to 410 m so that by its extent it read as a large ship with no AIS;
  one of a 299 m ship at anchor (+24.7 dB, 4.59 km away).
- Controls: at 0.6 D and 1.5 D, 0 of 23 false alarms had such a target. Among AIS-matched ships
  fainter than +5 dB, 1 of 28 had a brighter target at D, only 21 dB brighter. The ">= 25 dB
  brighter at D" rule flags both ghosts and no real ships.
- Ghosts sit ~30 dB below the parent, so only targets above about +24 dB make ghosts above the
  -6 dB threshold: big ships and big structures, not most turbines. At `--min-db -12` more show.
- Ghosts of land structures can land on open water near coasts.

### Worked example: "are these offset dots ghosts?" (S1C, 9 Jul 2026 18:30Z, 54.25 N, 11.5 W)

Two bright ships (+14.3 dB and +11.4 dB) each had a fainter dot ~6 km behind them in a shared
radar screenshot. Checked with the tools, they are not ghosts:
- Along track: 5.68 and 6.07 km, against D = 4.62 km here (IW2). Real ghosts matched D to ~10 m.
- Across track: 290 and 580 m, against 20-40 m for real ghosts.
- Brightness: only 9.6 and 10.8 dB fainter, against ~30 dB. A ghost of a +14 dB ship would be
  ~-16 dB, lost in the sea clutter.
- The two pairs had different offsets; ghosts in one scene share one offset.
- The previous day's pass was S1D on a different orbit (incidence 46 deg vs 38 deg). The same
  formation in a different geometry argues for real ships.

So they were probably smaller vessels keeping station behind the two ships. Answering from the
screenshot alone got the offsets wrong (2.8-4.5 km) and wrongly assumed the same orbit a day later;
running `scenes` and `ships` got it right in about two minutes.

## Ai2 vessel detectors (`vesselnet.py`, 22 Oct 2026)

Models: allenai/rslearn_projects at commit 0bae49a, Sentinel-2 detector `data_20250213_02_all_bands`
(L1C, all bands), Sentinel-1 detector `20260626_num_historical/..._1hist` (VV+VH plus one
historical scene), and the `2026_09_17_vessel_attribute_l1` attribute models. Run on an Apple M3
Pro (MPS). Truth positions are from Flattop Fiesta's Bluesky posts (Sentinel-2 and Sentinel-1
template fits), checked against our own crops.

| Scene | Ship (published size) | Distance | Score | Predicted size, type | Other detections |
| --- | --- | --- | --- | --- | --- |
| S2B 13 Oct 2026, T30UUB (51.010 N, 4.909 W) | HMS Queen Elizabeth, 284 x 73 m | 30 m | 1.00 | 275 x 48 m, "tanker" | 7, all 221 m or less |
| S1D 18 Oct 2026 17:49Z, orbit 132 (50.600 N, 1.012 W) | HMS Prince of Wales, 284 x 73 m | 70 m | 0.92 | 277 x 38 m, "passenger" | 296 others at score 0.5 (209 at the default 0.7); 11 others 230 m or more |

- Lengths were within 10 m for both carriers; widths were low, especially in radar.
- The type classes come from AIS and have no military class, so carrier types are meaningless.
- Rough sea, 22 Oct 2026 (four S2C tiles off north-east England, whitecaps everywhere): `s2tool.py
  ships` returned thousands of candidates per 30 km box; the detector returned 82 vessels for the
  four tiles. The longest were a 357 m ship under haze and a 245 m red-deck tanker; neither was
  the carrier, which we believe had left the area.
- Not measured: recall for small boats, false alarms per area, behaviour in harbours and ice.
  Ai2 reports 77.2% precision and 78.6% recall for the Sentinel-2 detector on its own validation
  set.
- Upstream pipeline problems on macOS that `vesselnet.py` patches at run time: forked workers crash
  (`OBJC_DISABLE_INITIALIZE_FORK_SAFETY`), the 32-process window pool hangs at the ingest step with
  no CPU or network use (run in-process instead), and Lightning's DDP strategy refuses MPS (use
  `--trainer.strategy auto`).

## NISAR (18 Oct 2026)

The supporting research scripts and data for these checks are unpublished and are not included
with the skill. The findings and limitations are summarized below.

Offline code regressions live in `tests/test_nisartool.py` in the repository; run
`uv run tests/test_nisartool.py`. Synthetic grids check that blob searches exclude sources outside
the requested square in UTM and polar projections and flag blobs cut by its boundary. Synthetic
RFI records check unavailable analysis when all bins are excluded, preservation of level analysis
and other frequency bands, and ordinary flag detection. Synthetic raw data check that `rawfix`
recovers a beam-shape vertex, finds the long pulse among more numerous fragments, flags clipped
pulses, puts a fix left of the track at the right place, and weights a joint fix by each pass's
spread; noise mode flags an envelope cut by the read and gives up on a profile with no excess power;
a restarted raw read doesn't trust the completion log of a deleted cache file; the raw-granule
lookup keeps the newest version of each acquisition; `scenes` counts adjacent frames of one pass
once, reads the release from the CRID, prefers a VALIDATED copy to a PROVISIONAL one and lists
recent raw-only passes. These verify software behavior, not emitter-localization accuracy or detection rates on
real passes.

### Interference blobs vs known emitters

- 42 FAA ARSR-4 sites (Wikipedia Joint Surveillance System list). In BETA (unfiltered) browse
  images, 11 of 40 covered sites showed a clear blob, 4 a faint one; none in recent PROVISIONAL.
- Search test at 14 sites, one BETA pass each (9-20 Jan 2026): window up to 120 km, offset at random
  up to 30 km east-west and north-south from the radar; brightest point of the 2 km-smoothed HV image
  found without the radar position. Brightest point within 1.4-8.2 km at 13 sites (median 6.1 km;
  6.2 km including the 14th). Key West: 20 km from the listed radar, 2.7 km from the Cudjoe Key
  tethered aerostat radar site (band unconfirmed). Brightness-weighted centre: 0.2-2.4 km at the 3
  sites where the bright area fitted inside the data; 1.2-19.4 km where it ran off or merged with
  bright coast. Small, selected sample; one pass per site.
- Pankovo test site (Novaya Zemlya), PROVISIONAL, 15 Oct 2026: blob centre 1-4 km from the village
  map point on ascending and descending passes (transmitter position unknown).
- `rfimeta` ground positions vs known emitters (PROVISIONAL), mapped with the Doppler-centroid squint
  (~960 Hz; it reproduces Ajo's ~2 s raw-time offset exactly): strongest hotspot 24 km (Ajo), 97 km
  (Melbourne), 17 km (Riverhead), 11 km (Cudjoe Key). Mapping the centroid of the strongest
  smoothed patch per chunk instead gave 18, 19, 1.7 and 0.9 km in the best chunk, but other chunks
  gave 100+ km false patches, and choosing the right chunk needs the answer. The flag record is a
  rough indicator, not a locator.

- Boron FAA radar (CARSR), BETA, 23 and 29 Dec 2025, 4 Jan 2026: one dominant blob each, 22.7-23.4
  dB above background; brightest points 4.4-6.6 km from the radar, centres 2.2-3.9 km (the blobs ran
  off the 120 km window, so the tool flagged the centres as unreliable).
- `rfimeta` at Boron, all 48 PROVISIONAL passes 23 Nov 2025-19 Oct 2026 (25 descending, 23 ascending):
  a hotspot near Boron on every pass, 0.6-22 km from the radar (median 9.5 km). Top frequency
  1255.6-1255.9 MHz (the radar) on 39 passes, 1250.5 MHz (its short pulse) on 1, and the 1239.0 MHz
  tone on 8 (all ascending), with the radar second or third.

### Raw-data fixes (`rawfix`, Oct 2026)

- 8 FAA ARSR-4 sites (Ajo, San Clemente Island, Melbourne, Key West, Tyndall, Fort Fisher, Oklahoma
  City, Makah), one PROVISIONAL raw pass each (Jan 2026), read window offset at random by up to
  +-2 s and +-10 km from the radar. Research scripts: errors 0.35-3.50 km as measured (median 2.1);
  the range cue read short at 7 of 8 sites (mean 0.91 km, sd 0.70); beam-crossing time error mean
  +0.02 s, sd 0.21 s. With the range correction estimated leave-one-out: 0.14-2.69 km (median 2.0).
  The image-blob method on the same passes: median 6.5 km.
- `rawfix`'s own code on the same cached windows: 0.36-4.16 km as measured (median 2.0); with the
  0.91 km correction 0.0-2.70 km (median 1.8; in-sample, since the correction came from these sites).
  It found the radar's line at all 8 (at Makah and Oklahoma City a different channel of the same radar
  from the earlier scripts, with similar errors) and the 88 us pulse length at all 8.
- Split halves of each site's pulses gave ranges 0.2-1.7 km apart at 7 sites and 5.9-6.6 km at
  Tyndall (fix still 2.0 km off). Key West's pass started at the radar, so its envelope was cut by
  the granule start (flagged); its fix was 1.9 km off.
- Two sites failed in the research scripts: Deming (range fit diverged, flagged by its own uncertainty)
  and Cross City (a 470 kHz non-chirp signal, no pulses to detect).
- Boron CARSR (non-linear sweep), 4 PROVISIONAL passes 25 Sep-13 Oct 2026, starting from each pass's
  `rfimeta` hotspot: single-pass fixes 1.5, 2.3, 2.4 and 5.3 km from the radar (the 5.3 km one is the
  7 Oct ascending pass, whose envelope has a flat top and an abrupt drop we can't explain). Joint fix
  of all 4: 1.3 km from the radar. Ranges read short by 0.9-2.5 km before correction (more than in
  validation) and beam-crossing times scattered about twice as much. End to end through the CLI on the
  13 Oct pass (raw granule found from the GCOV name, its own window): 1.5 km.
- Kaliningrad (continuous interference, noise mode), PROVISIONAL Oct 2026, no ground truth: tracks
  028 (ascending) and 080 (descending) gave fixes 16.6 km apart on different dates; 100 and 152
  had the power hump cut by the swath edge (flagged). The tool's noise mode (no range correction)
  reproduced the research fixes to 0.15-0.3 km.

### GPS L2 jammer, northern Baltic (22 Nov 2026, no ground truth)

Not a validation: nobody surveyed the transmitter. Recorded so later cases can be compared.
- Pass 22 Nov 2026 02:51:32-02:52:08Z, track 71 ascending, frame 32, 20+5 MHz, VALIDATED (P05036).
  `blobs`: centre 59.245N 20.688E, brightest point 59.276N 20.686E (3.5 km apart), +14.6 dB,
  2,900 km2 above +6 dB, 37 x 33 km within 3 dB of the peak. `rfimeta`: hump about 1.5 MHz wide
  centred on 1227.6 MHz; level hotspot +12.3 dB placed 7.6 km from the blob centre.
- Baseline: no blob and no 1227.6 MHz line on the same track on 5, 17 and 29 Oct and 10 Nov
  (`rfimeta` run on the last two). The same three land "blobs" (+7 to +9 dB, 70-100 km2) on all five.
- ADS-B: 3 of the 4 aircraft airborne in 57.5-61.5N 16-26E between 02:30 and 03:00Z lost GPS, but so did 50 of
  75 in the same box and half hour on the 14 nights before, so ADS-B does not confirm the jammer at the pass time.
- ADS-B fits (gps-jammer-geolocation, 15 calibrated fits over the two days, none within 2 hours of
  the pass): best positions 16-101 km from the blob centre, median 47 km, most to its north-east;
  the centre inside 4 of 15 regions; the fit ending 3.7 h before the pass 31 km away with the centre
  inside its region. A source moving at under 10 kt fits the blob and every region.
- Ships: no AIS ship (Finnish feed, Class A) within 28 km at the imaging time. One NISAR HH target
  (+11.4 dB over three 30 m cells) 3.9 km from the blob centre; Sentinel-1 targets with no AIS match
  3.6 km (2 h 14 min later) and 6.8 km (13.5 h later) from it. Unexplained, not identified.
- `scenes` after the 24 Nov fix: lists this pass, lists a pass of 24 Nov 03:03Z (13 h old) as raw
  data only, and shows a pass held as both P05023 and P05036 once (checked at 13.09S 69.28W,
  2 Sep 2026).

### RFI filter (tone-rank) impact

- Same acquisitions in BETA and PROVISIONAL: no visible radar blob after filtering at Ajo, San
  Clemente Island, Melbourne, Key West, Riverhead; Mount Laguna and Morales had no blob either way.
  Ajo's filter record still shows the radar as a patch about 7 s long near 1241.5 MHz.
- Kaliningrad (track 028 A, BETA 12 Nov 2025 vs PROVISIONAL 14 Oct 2026, during GPS degradation in
  ADS-B on both dates): a blob ~150 km across survives filtering; `signalMean` rises 25-30 dB over
  it while flags drop. All 6 recent PROVISIONAL Vladivostok passes checked show large blobs.

### Parked aircraft

- Davis-Monthan storage yard, 40 MHz GSLC (BETA), 3 and 7 Nov 2025: rows of large aircraft appear as
  rows of distinct returns in HH and HV on both pass directions, matching Sentinel-2 (4 Nov). No
  per-aircraft truth (Sentinel-2 at 10 m could not label grey aircraft on bright desert reliably).
  Bright spots >12 dB over a 200 m median, 3 km box: HH 1,703, HV 1,128 (ascending); 94% of HV spots
  are >=6 dB in HH.
- Helsinki-Vantaa, 20 MHz GSLC (BETA), 12 Jan 2026 02:35Z, ADS-B: 13 aircraft with before/after
  positions within 15 m, 10 at the piers, none separable from the pier return. A remote-stand 737:
  15-19 dB above its 300 m surroundings in HH depending on smoothing, but not unique nearby.
- Memphis FedEx hub: only 7 aircraft with ADS-B ground positions bracketing the pass: no test.
- Rogachevo (PROVISIONAL, Oct 2026): compact returns persist across two descending passes 12 days
  apart; identity unknown (paired optical image cloudy).
