# Finding ships in Sentinel-2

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
   steps 4-6 on its longest detections (see `trained-detectors.md`).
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
