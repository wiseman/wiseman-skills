# Pre-render accuracy audit

Run this audit on the first complete cut (before final polish and publishing) and save
findings to `film/audit/ACCURACY_AUDIT.md` grouped by **Critical**, **Moderate**,
**Minor**, and **Checked and correct**.

Every item below catches a real error that slipped into an early cut.

## 1. Radio trim vs. caption audit

**Why:** Trim offsets (`s0`, `s1`) drift easily when copied from long transcripts, and
`silenceremove` can clip soft initial or final syllables. A caption showing words that
were cut from the audio is a critical defect.

**How:**
1. Run local Whisper (`transcribe-audio`) on every **trimmed** mp3 in
   `film/assets/audio/radio/` (including WAV or MP3) and save transcripts to `film/audit/radio_check/`.
2. Compare each fresh transcript word-for-word against the caption in
   `compositions/captions.html` or the starter’s `renders/cut.en.srt`.
3. Check for:
   - Missing key phrase (wrong trim window — inspect the source clip with segment
     timestamps in `film/audit/src_segments/`).
   - Clipped first or last word (pad `s0`/`s1` by 0.2–0.5 s or add ellipses `…`).
   - Words not actually audible in the clip: wrap context-supplied words in square
     brackets (`landing [Point Mugu]`, `[Marine One] flight`) or remove them.
   - Uncertain single words where two Whisper models disagree: never build a beat title
     or headline around an uncertain word (e.g., "ramp [freeze]" vs. "ramp, please").
   - Consistent speaker-dot roles (`atc` for controller-only calls, `vip` / `helo` for
     aircraft or exchanges involving them).
   - Unused clips left in `film_audio.py` or inaccurate docstrings.

## 2. Clock-to-radio sync audit

**Why:** Even a 3–12 minute clock offset makes a go-around call play while the aircraft is
already on its second approach, or makes a tower call play before the aircraft takes off.

**How:**
1. For every radio clip, compute its real UTC/local timestamp (`archive slot start +
   clip offset + trim start`).
2. Evaluate the film's `SIM` piecewise-linear clock at the clip's `[start, end]` film time.
3. Build a comparison table (`Clip | Real time | Clock while it plays`) and flag any
   mismatch > 1–2 minutes (or any out-of-order pair of clips).
4. Check every beat boundary for unintended backward clock jumps.

## 3. Verified vs. inferred audit

Check every line of narration, every beat headline, every map label, every legend entry,
and every end-card statistic against `STORYLINES.md` and `explore/*/FINDINGS.md`:

- **Tracking vs. radar:** If ATC says "radar service terminated" or asks an aircraft to
  "ident", it was **not** "invisible on radar" — say "absent from public tracking" (ADS-B
  and MLAT).
- **Inferred roles and cargo:** Phrase inferred cargo ("likely carrying…"), inferred
  event attendance ("likely the annual…"), and unidentified radar targets ("likely a
  combat air patrol fighter") explicitly as *likely* or *unidentified*.
- **Legend & color honesty:** Never draw an aircraft whose purpose is unknown in a
  thematic group's color (e.g., an FBI 757 colored as "Defense Forum VIP").
- **Exact wording on statistics:**
  - "One landing in 49 minutes" is accurate; "49-minute gap" is wrong if the VIP landed
    inside it.
  - "No other airliner lands" if the detector excludes helicopters.
  - Distinguish **landing clearance time** (from radio) from **touchdown time** (from
    ADS-B/MLAT).
  - Don't say "exact path" if a track deviates by several nautical miles or ends 10 NM
    short of the destination; say "a similar path".
  - Match nautical miles vs. statute miles consistently.
- **Unidentified tracks:** Don't label a track with a radio callsign (`NIGHTHAWK 1`) if
  its squawk/ADS-B does not confirm which ship in the formation it was.

## 4. Track, geometry, and visual QA

- **Intermittent tracks:** Verify `maxGap` does not bridge long gaps (e.g., 90 min) with
  a straight line.
- **On-screen presence:** Confirm every aircraft or city mentioned in narration is
  actually inside the camera frame during that beat (no labels at `y < 0` or `y > 1080`).
- **Trigger timing:** Place labels and event markers (e.g., an intermediate fuel stop or
  earthquake epicenter) should appear when the event happens, not 7 seconds early.
- **ACARS anchoring & redaction:** Verify no staff names, employee IDs, or phone numbers
  appear; don't join two separate messages with `/` so they read as one; if a map anchor
  would cover the aircraft or sit in the caption zone, park the card at a clean fixed
  screen `xy`.
- **Attribution credits:** Every data source used on screen must be credited (e.g.,
  LiveATC.net, airplanes.live, airframes.io, FAA NOTAMs, USGS, NWS, Esri/Maxar,
  ElevenLabs, HEXBIRD).
- **Frame inspection:** Render or snapshot every timestamp in `SCRIPT.md`'s QA list and
  inspect for plate edges, clipped text, label collisions, and bottom-caption overlap.
