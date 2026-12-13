# Visual, motion, and audio defaults

Starting-point style from *Two calls* (`20261201-lafd-storm-river-patrol`) and
*Before Air Force One lands* (`20261204-trump-lax-visit`). Treat these as tested defaults
that you can adapt per project (different aspect ratios, basemaps, typefaces, palettes,
or voices) while keeping readability and contrast high.

## Canvas and framing

- **Default resolution & rate:** `1920 × 1080`, `30 fps`, SDR (adapt to `1080 × 1920` for
  vertical clips, adjusting safe margins and font sizes accordingly).
- **Background:** `#0d1114` (matches dark-graded satellite imagery so no flash appears
  before plates load).
- **Safe zones:**
  - Left editorial margin: `192px` (clock, week strip, beat headlines, end card).
  - Right HUD margin: `192px` (counters, legends).
  - Bottom caption zone: `bottom: 112px`, `max-width: 1360px` — keep ACARS cards and
    key map markers above `y = 680–860` when captions are active.
  - Persistent attribution credit: bottom-right (`right: 40px; bottom: 24px`).

## Typography

Default pairing (Google Fonts, resolved and cached automatically by the HyperFrames
compiler — swap freely if a project has its own look):

- **Display (`Oswald`, 700):**
  - Opening hero title: `74–76px`, uppercase, `line-height: 1.05`.
  - End-card headline: `80–84px`, uppercase.
  - Clock: `66–80px`, `font-variant-numeric: tabular-nums`, fixed-width `.clk-num` so the
    AM/PM suffix never jitters horizontally.
  - Large live counters (e.g., VFR count or river miles): `108–220px`, `tabular-nums`.
- **Body (`Inter`, 400 / 700):**
  - Beat headlines: `42–44px` bold, `width: 780px`, `text-wrap: balance`, over a soft
    top-left radial dark shade (`#map-topshade`) plus tight dark `text-shadow`.
  - Radio captions: speaker line `28px` bold (`#d6dde2`) with a `14px` role dot; quote
    `44–52px` bold (`#f4f6f7`) on `rgba(10, 12, 15, 0.86)` backing.
  - Map place labels: `28–30px` bold with `22px` subtitle, dark halo `text-shadow`.
  - Aircraft callsign pills (canvas): `700 21px Inter` on `rgba(9, 12, 15, 0.88)` rounded
    pill.
  - ACARS callout boxes: `26px` bold monospace on `rgba(10, 13, 16, 0.92)` with `20px`
    `Inter` header (`#9ec0d9`).
  - End-card credits: `28px`, `#cfd8de`.

## Color palette (role-based, color-blind safe on dark ground)

Assign colors strictly by **verified role** — never give an unknown aircraft an inferred
group's color.

| Role | Hex | Notes |
|---|---|---|
| Ink (primary text) | `#f4f6f7` | High contrast on dark ground |
| Secondary text | `#dfe6eb` / `#cfd8de` | Subtitles, credits |
| Primary / Presidential / Lead | `#ef5350` | Crimson / warm red |
| Helicopters / Tiltrotors | `#f5b041` | Amber / gold (also dashed rehearsal ghost) |
| Cargo / Airlift | `#5dade2` | Sky blue |
| Secondary group (e.g. Forum VIPs) | `#4db6ac` | Muted teal |
| Other military / command | `#b0bec5` | Cool slate |
| Commercial airliners / holds | `#cfd8dc` | Neutral light grey |
| Active TFR / alert | `#ff6b6b` / `#ff5252` | Coral red; `#b8c6d0` slate before active |
| VFR dots | `#ffe082` | Pale warm yellow with dark stroke |
| Caption speaker dot: ATC | `#8fb8d6` | Use consistently for controller calls |

For single-agency multi-ship stories (e.g., three fire helicopters), use a 3-way
color-blind-safe triad such as `#f0605a`, `#8b7af5`, `#1fa37a`.

## Motion rules

- **One camera, never cut.** Every beat transition is a continuous zoom/pan across the
  map.
- **Log-zoom interpolation:** Animate `lz = Math.log(world_px_width)` rather than linear
  zoom so scale changes feel constant-speed.
- **Dive easing:** During a deep zoom-in (`kind === "dive"`), use `expo.out` on
  `lon`/`lat` and `power2.inOut` on `lz`. Linear or symmetric easing on `lon`/`lat`
  during a 30× zoom dive makes the target drift off-center mid-move.
- **In-beat drift:** Linear (`ease: "none"`), subtle pan or slight zoom-in.
- **Text transitions:**
  - Beat headlines: blur-in `8px -> 0` + opacity `0 -> 1` in `0.22 s` (`power2.out`); exit
    opacity `1 -> 0` in `0.16 s`. First frame (`t=0`) starts already visible (`opacity: 1`).
  - Radio captions: opacity `0 -> 1` in `0.12 s`, fade out `0.12 s` before clip end.
  - Nothing bounces. Landed text does not move while being read.

## Things to generally avoid

- Dark void with floating UI cards instead of real geography
- Glow filters, bloom, or drawn rain/snow/spark particles
- Decorative gradients (prefer functional readability shades like `#map-topshade` and
  `#map-endshade`)
- Glassmorphism / frosted cards
- Extra HUD telemetry beyond the clock and story-specific counters
- Perpetual pulsing markers (a single expanding ring at an exact event timestamp like an
  earthquake works well; constant pulsing distracts)
- Copyrighted news photos or video clips

## Audio mixing and leveling

- **Target loudness:** `-17 LUFS` (`loudnorm=I=-17:TP=-1.5:LRA=11`), `44.1 kHz`, mono,
  `160k` MP3 for both radio and narration so neither overpowers the other.
- **Radio filter chain:**
  ```text
  highpass=f=240,lowpass=f=3600,
  silenceremove=start_periods=1:start_duration=0.05:start_threshold=-38dB,
  areverse,silenceremove=start_periods=1:start_duration=0.05:start_threshold=-38dB,areverse,
  aformat=channel_layouts=mono,loudnorm=I=-17:TP=-1.5:LRA=11,
  afade=t=in:st=0:d=0.05
  ```
- **Timeline spacing:**
  - `0.40 s` lead-in before first cue
  - `0.42 s` silence between consecutive cues in a beat
  - `0.55 s` breathing room at beat boundaries for the camera move
  - `0` overlap between any two audio tracks (narration on track 6, radio on track 5)
  - End card held for `>= 7 s` total so credits are readable

## Closed captions (`.en.srt` and `.en.vtt`)

Generate sidecar captions from the rendered timing sources (`index.html`,
`narration/timings.json`, `compositions/captions.html`):

- Use normal written numerals and spellings (`MV-22`, `LAX`, `4.0`, `Simi Valley`) instead
  of the phonetic spellings sent to TTS.
- Assert that the word count in each narration caption split equals the aligned word count
  in `narration/timings.json`.
- Wrap to at most 2 balanced lines of `<= 42` characters; split longer cues near the
  middle (preferring punctuation breaks) with time distributed proportionally by length.
- Glue speaker labels (`[Burbank Tower, radio]`) and multi-word proper nouns (`Air Force
  One`, `Marine One`, `Simi Valley`, `Nighthawk 1`) with non-breaking spaces during
  wrapping, then restore normal spaces on output.
- For single-speaker radio lines, strip outer quotation marks and prefix `[Speaker, radio]`.
  Keep quotation marks for two-speaker exchanges.
- Assert strictly non-overlapping cue intervals (`prev_end <= next_start`).

## Optional narration preset

A tested default is ElevenLabs `Chris` (`iP95p4xoKVk53GoZ742B`,
`eleven_multilingual_v2`, `stability=0.55`, `similarity_boost=0.75`, `style=0.15`)
via `/v1/text-to-speech/{voice_id}/with-timestamps`.
