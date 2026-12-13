# Starting a film

Use the bundled [film helper](../scripts/film.py) for a new cut. Set `VIDEO` to the
absolute path of this skill and run the commands from the incident directory.
Initialize a new folder. Keep existing production files in place.

```bash
uv run "$VIDEO/scripts/film.py" init cut
```

This copies the [starter](../assets/starter/film.json) and creates a six-second
editable title composition. The default template uses GSAP from a pinned CDN URL.
For offline rendering, supply a local copy in `film/assets/` and edit the script tag.
Edit `cut/film.json` and the two `*.template.html` files. Rebuilding regenerates
`film/index.html`, `film/compositions/title.html`, numbered audio, `film/timings.json`
and the two caption files. Put additional compositions in `film/compositions` and
mount them from `index.template.html`. Keep unredacted source data outside `film/`.

For a cut with two audio cues, use a manifest like this one.

```json
{
  "title": "Downwind and final",
  "gap": 0.42,
  "cues": [
    {"kind":"radio","source":"../tower.mp3","offset":12.4,"length":2.1,
     "start":0.5,"speaker":"Tower","text":"Continue downwind."},
    {"kind":"narration","source":"../voice.wav","text":"The flight turns east."}
  ]
}
```

The source path is relative to the folder containing `film.json`. Times are seconds.
`offset` selects the beginning in the source. Omit `length` to take the remainder.
`start` is film time. Omit it for automatic scheduling after the previous cue.
Set `duration` for a longer visual tail or omit it to stop at the last clip.
Choose verified speech boundaries. The helper preserves the selected window, applies
a radio bandpass only for radio, normalizes, fades in and measures the resulting WAV.
Provide recorded or previously synthesized narration. It makes no transcription or TTS calls.

```bash
uv run "$VIDEO/scripts/film.py" build cut
uv run "$VIDEO/scripts/film.py" check cut
cd cut/film
hyperframes lint
hyperframes render --output renders/cut.mp4
```

`check` compares measured WAV durations, non-overlapping timing, generated markup
and `renders/cut.en.srt` and `renders/cut.en.vtt` with the edit. Rebuild after replacing
a source file. Check the actual audio and frames separately. Long captions use
proportional timing. For exact word sync use aligned speech timestamps or divide
the source into shorter verified cues.

## Project tracks

Export CSV columns `id,t,lat,lon,mlat` with UTC epoch seconds and an optional 0/1
MLAT flag. Write into a new path to preserve the previous build.

```bash
uv run "$VIDEO/scripts/track_utils.py" pack fixes.csv cut/film/assets/data.js
uv run "$VIDEO/scripts/track_utils.py" compare old_data.js cut/film/assets/data.js
```

`pack` projects tracks only. Extend the template with a map composition using
[map and track guidance](map-and-tracks.md) for your imagery, coordinates and camera.
Verify coverage and removed fixes as well as the reported shift.

## Example layout for a custom production

These are example project-specific filenames for more complex edits. Create only the additional scripts you need.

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
