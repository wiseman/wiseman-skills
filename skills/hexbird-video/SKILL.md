---
name: hexbird-video
description: >-
  Research, script, build, audit, render, and caption short documentary videos of
  aviation events using open data (Hexbird ADS-B/MLAT/TIS-B/ACARS, LiveATC radio,
  FAA NOTAMs/TFRs, USGS/NWS) rendered in HyperFrames over map imagery. Use when
  the user asks to make a Hexbird video, turn an aircraft incident or aviation
  investigation into a film, build a map-and-radio HyperFrames video, or audit
  and polish an aviation video cut.
compatibility: >-
  Needs HyperFrames CLI, uv, and ffmpeg/ffprobe. Network access is needed for
  remote map tiles or cloud TTS (e.g. ELEVENLABS_API_KEY), depending on the
  basemap and voice chosen. ATC radio search and transcription use the
  search-atc-audio and transcribe-audio skills from this repository.
---

# Hexbird video

Turn an open-source aviation investigation into a short, verifiable documentary film in
HyperFrames: real ADS-B/MLAT/TIS-B tracks over map imagery, real ATC radio with
synchronized captions, narration in the gaps, and a continuous map camera.

This workflow comes from building and auditing aviation films (such as *Two calls* and
*Before Air Force One lands*). Keep the **editorial and engineering guardrails**
(verified-vs.-inferred discipline, zero-overlap audio, MLAT smoothing, pre-render accuracy
audit) strict, and treat the **visual/audio defaults** (basemap, voice, fonts, aspect
ratio, palette) as flexible starting points to adapt per story.

## Prerequisites

Check tools before starting:

```bash
command -v uv ffmpeg ffprobe hyperframes
```

- **Tracks & datalink:** Hexbird MCP / HTTP API (`default.recent` retains ~48 hours;
  `default.traces` takes over a day or two later — pull raw CSVs/parquets into the
  project early so nothing ages out). Keep short-lived Hexbird tokens in environment
  variables or a session scratchpad, never in the project repo.
- **ATC audio:** Use the `search-atc-audio` and `transcribe-audio` skills. LiveATC free
  archives expire after 7 days; download approved slots before they roll off.
- **Narration:** `ELEVENLABS_API_KEY` in the environment (optional if making a
  radio-only cut).

## Project layout

Keep research, build scripts, and the HyperFrames project cleanly separated:

```text
<incident-dir>/
├── CLAUDE.md                 # Project brief, data expiry notes, pointers
├── STORYLINES.md             # "The one thing", verified fact table, what was not found
├── SCRIPT.md                 # Beat-by-beat shot list, editorial rules, QA timestamps
├── explore/<slice>/          # One folder per research slice (FINDINGS.md, tracks/, raw/)
├── data/tiles/esri/          # Cached Esri satellite tiles (reused across rebuilds)
├── scripts/
│   ├── film_assets.py        # Stitch/grade Esri plates + pack tracks/TFRs -> film/assets/data.js
│   ├── film_audio.py         # Trim, bandpass, loudnorm LiveATC clips -> radio/timings.json
│   ├── film_narration.py     # Hash-cached ElevenLabs TTS -> narration/timings.json
│   ├── build_film.py         # Single source of truth -> index.html + compositions/*.html
│   └── film_captions.py      # Build .en.srt and .en.vtt from rendered timings
├── film/
│   ├── hyperframes.json
│   ├── index.html
│   ├── compositions/         # map.html, titles.html, captions.html
│   ├── assets/               # plate_*.jpg, data.js, audio/{radio,narration}/
│   ├── audit/                # ACCURACY_AUDIT.md + re-transcribed radio checks
│   └── renders/              # cut-1.mp4 ... final.mp4, .en.srt, .en.vtt
└── notes/youtube_upload.md   # Title, description, chapters, credits, upload log
```

## Workflow

### 1. Investigate in slices and write `STORYLINES.md`

Split research into focused slices (`explore/<slice>/FINDINGS.md`), each with its own
scripts and raw exports. Before writing a script, distill everything into `STORYLINES.md`:

- **The one thing:** One sentence the viewer should remember.
- **What changed from the initial lead:** Explicitly correct any viral/social-post
  misconceptions found in the data.
- **Fact table:** Time (local), fact, and source file for every candidate beat.
- **Not found:** List what was checked and absent (e.g., no intercept, no ADS-B on
  Marine One, silent Guard frequency) so later drafts never invent it.
- **Privacy check:** Raw ACARS frequently contains airline staff names, employee numbers,
  and phone numbers. Redact before copying into scripts or `data.js`.

### 2. Write `SCRIPT.md` (or `film/SPEC.md`)

Set the creative and editorial plan before generating assets:

- **Audio rule:** Real ATC radio + narrator in the gaps only (**never narrate over
  radio**). Default is no music bed so the radio carries the tension, though you can
  change that if a story calls for it.
- **Basemap & look:** Choose a basemap that fits the story (dark-graded Esri satellite is
  a proven default, but VFR sectionals, dark cartographic/OSM tiles, shaded relief, or
  Sentinel/NISAR overlays all work with the same plate pipeline).
- **Verified vs. inferred:** State explicitly what is observed (ADS-B, radio, NOTAM,
  USGS) vs. what is inferred (likely cargo, likely CAP fighter, likely event purpose).
  Never state an inference as fact in narration, headlines, map labels, or legend entries.
- **Visual hygiene:** Prefer real geography over floating cards on a blank void; avoid
  decorative glow/particles, pulsing beacons, copyrighted news footage, and text that
  moves while being read.
- **QA table:** List 10–15 specific timestamps and what must be readable/visible in each.

See [references/visual-and-audio-spec.md](./references/visual-and-audio-spec.md) for the
default typography, color-blind-safe palette, safe zones, and motion patterns.

### 3. Build audio first (radio + narration)

Build audio before writing the film timeline so every beat duration is derived from real
measured clip lengths with zero overlap:

1. **Radio (`film_audio.py`):**
   - Always re-encode LiveATC mp3s (stream-copied cuts can come out silent).
   - Trim to exact speech windows, apply VHF bandpass (`highpass=f=240,lowpass=f=3600`),
     strip leading/trailing dead air (`silenceremove` + `areverse`), convert to mono,
     normalize with `loudnorm=I=-17:TP=-1.5:LRA=11`, add a 50 ms fade-in, and record exact
     `ffprobe` durations into `film/assets/audio/radio/timings.json`.
   - Use square brackets for words inferred from context (`landing [Point Mugu]`,
     `[Marine One] flight`) and ellipses where a clip starts or ends mid-phrase.
2. **Narration (`film_narration.py`):**
   - Any voice, TTS provider, or human recording works — or skip narration for a
     radio-only cut. A tested default is ElevenLabs `Chris` (`iP95p4xoKVk53GoZ742B`,
     `eleven_multilingual_v2`, `stability=0.55`, `similarity_boost=0.75`, `style=0.15`)
     via `/v1/text-to-speech/{voice_id}/with-timestamps`.
   - When using paid TTS, **cache by SHA-1 hash** of `(text, voice_id, model_id,
     settings, format)` in `raw/` so unchanged lines are never re-billed, and support
     `--dry-run` to preview character cost.
   - Spell out acronyms, numbers, and tricky place names phonetically for TTS (`L.A.X.`,
     `MV-twenty-two`, `four-point-zero`, `Seemee Valley`, `Point Magoo`) while keeping
     normal numerals and spellings for SRT/VTT captions.
   - Trim trailing silence using word-end timestamps (`end + 0.25 s`) and normalize to
     `-17 LUFS` to match radio. Write word-level timestamps to `narration/timings.json`.

### 4. Build map plates and track data (`film_assets.py`)

Use [scripts/track_utils.py](./scripts/track_utils.py) and follow
[references/map-and-tracks.md](./references/map-and-tracks.md):

- **Pre-stitched basemap plates:** Stitch static plates locally ahead of time (typically
  2–4 zoom tiers from regional/continental down to airport) and cache raw tiles in
  `data/tiles/<provider>/`. Esri World Imagery dark-graded once in Python is a good
  default, and any XYZ/WMTS basemap (cartographic, VFR sectional, shaded relief, custom
  imagery) plugs into the same plate-stitching pipeline. Avoid CSS filters at render time.
- **Normalized Web Mercator `[0, 1]`** for plates, tracks, places, and TFR radii.
- **Clean and smooth tracks properly:**
  - Drop implausible speed spikes (`> 700 kt` across `< 900 s`).
  - **MLAT fixes:** Never run index-based binomial smoothing on unevenly spaced MLAT fixes
    (it introduces along-track speed jitter). Use the Gaussian-weighted **local linear fit
    against time** (`smooth_mlat`, `sigma=10 s`) on MLAT fixes only, never bridging gaps
    `> 60 s` and leaving one-sided run ends untouched.
  - **Non-MLAT fixes:** Two-pass binomial smoothing on interior points `< 60 s` apart.
  - Verify track edits with `uv run scripts/track_utils.py compare old_data.js new_data.js`
    to check point counts, median `|dspeed|` jitter, and max position shift.

### 5. Generate HyperFrames compositions (`build_film.py`)

Generate `film/index.html`, `compositions/map.html`, `compositions/titles.html`, and
`compositions/captions.html` from a single Python script:

- **Zero-overlap audio schedule:** Walk beats sequentially using exact durations from
  `timings.json` (`+ 0.42 s` cue gap, `+ 0.55 s` beat-entry breath, `> 7 s` end card).
- **Single continuous map camera:** Tween `lon`, `lat`, and `lz = Math.log(world_px_width)`
  on one paused GSAP timeline (`window.__timelines["map"]`). Use `expo.out` on `lon`/`lat`
  during zoom dives so the target stays centered while zooming in, `power2.inOut` on pans
  and `lz`, and linear (`none`) slow drifts inside beats.
- **Piecewise-linear simulation clock (`SIM`):** Align clock keyframes directly to
  `cue_time[cid]` so radio calls happen at the real clock time they were spoken. Fade out
  a beat's tracks **before** `S.sim` jumps to a later hour or day.
- **Canvas & DOM layering:**
  - Satellite plates (DOM) → `#map-canvas` (z=1: solid TFR rings, VFR dots, tracks, place
    dots) → `.map-place` (z=2) → `#map-labels-canvas` (z=4: aircraft callsign pills with
    automatic vertical collision repulsion, always above place labels) → shades & ACARS
    cards (z=5) → clock, calendar strip, live counters, legend, credit (z=6).
  - For live counters (e.g., VFR aircraft inside a TFR ring), count directly from the
    rendered dots each frame so the number matches the screen 1-to-1.
  - Use `immediateRender: false` on chained GSAP `fromTo` tweens, bind
    `window.addEventListener("hf-seek", render)`, and call `render()` once on load.

### 6. Mandatory accuracy audit (after cut 1, before final render)

Never publish the first cut without an explicit audit saved to
`film/audit/ACCURACY_AUDIT.md`. Follow [references/accuracy-audit.md](./references/accuracy-audit.md):

1. **Re-transcribe every trimmed radio clip** in `film/assets/audio/radio/` with Whisper
   and diff against `captions.html` to catch clipped words or wrong trim offsets.
2. **Clock-to-radio sync check:** Compare every radio clip's real timestamp against the
   on-screen `SIM` clock while it plays. Check for unintended backward clock jumps.
3. **Verified vs. inferred audit:** Check every narration line, title, map label, legend
   color, and end-card stat against `STORYLINES.md` and `explore/*/FINDINGS.md`.
4. **Track & gap check:** Confirm `maxGap` on intermittent tracks (e.g., TIS-B radar-only
   targets) doesn't connect sightings across long gaps; confirm all referenced aircraft
   are actually on-screen during their beat.
5. **Visual QA:** Inspect rendered frames at every QA timestamp for plate edges,
   off-screen labels, caption/marker overlap, and text contrast.

### 7. Render, caption, and publish

- **Lint and render:**
  ```bash
  cd film
  hyperframes lint
  hyperframes render --output renders/cut-1.mp4
  ```
- **Closed captions (`film_captions.py`):** Generate `.en.srt` (YouTube) and `.en.vtt`
  (Bluesky/YouTube) from `film/index.html`, `narration/timings.json` word timestamps, and
  `compositions/captions.html`, with readable numerals, 42-char balanced line wrapping,
  non-breaking proper nouns, `[Speaker, radio]` prefixes, and a zero-overlap assertion.
- **Publish notes (`notes/youtube_upload.md`):** Record final title, description (noting
  which items are inferred), `0:00`-anchored chapter timestamps matching beat starts, full
  source/attribution credits, and upload metadata.

## References

- [references/visual-and-audio-spec.md](./references/visual-and-audio-spec.md) — house
  palette, typography, safe zones, camera moves, banned clichés, audio processing, and
  SRT/VTT caption formatting.
- [references/map-and-tracks.md](./references/map-and-tracks.md) — Esri tile stitching and
  grading, normalized Web Mercator math, MLAT local-linear smoothing, TFR rings, and
  aircraft label collision repulsion.
- [references/accuracy-audit.md](./references/accuracy-audit.md) — step-by-step audit
  checklist and real bug patterns caught in production cuts.
- [scripts/track_utils.py](./scripts/track_utils.py) — reusable track cleaning, MLAT
  smoothing, Web Mercator projection, and `data.js` jitter/shift comparison CLI.
