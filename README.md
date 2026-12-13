# wiseman-skills

Agent skills for [Claude Code](https://claude.com/claude-code),
[Codex CLI](https://developers.openai.com/codex/cli), and other tools that support
[Agent Skills](https://agentskills.io).

There are four plugins:

- **[atc-audio](#atc-audio)** — find, download and transcribe archived air traffic
  control radio (LiveATC), and match what was said to ADS-B tracks.
- **[satellite-imagery](#satellite-imagery)** — find aircraft, ships and radio
  transmitters in free Sentinel-2 (optical), Sentinel-1 (radar) and NISAR (L-band radar)
  satellite imagery.
- **[gps-jamming](#gps-jamming)** — work out where a GPS jammer was from which aircraft
  lost GPS and which didn't, using an ADS-B archive.
- **[hexbird-video](#hexbird-video)** — research, script, build, audit, render and
  caption short aviation documentary videos in HyperFrames from Hexbird tracks, LiveATC
  radio, ACARS, and NOTAMs over map imagery.

## Install with Codex

Choose a row and ask `$skill-installer` to install those paths from `wiseman/wiseman-skills`.
For a working branch, supply its GitHub tree URL or symlink the folders from a checkout as described below.

| Workflow | Skill directories under `skills/` |
| --- | --- |
| ATC audio | `search-atc-audio`, `transcribe-audio` |
| Satellite imagery | `satellite-imagery` (formerly `sentinel-aircraft-ships`) |
| GPS interference | `gps-jammer-geolocation` plus optional `satellite-imagery` for an independent check |
| Hexbird video | `hexbird-video`, `search-atc-audio`, `transcribe-audio` |

For example, from a local checkout at the repository root, link all five skills with

```sh
mkdir -p ~/.agents/skills
ln -s "$PWD"/skills/* ~/.agents/skills/
```

Skip existing installations and remove obsolete links to `sentinel-aircraft-ships` when upgrading.
Start a fresh Codex session and check `/skills`. For Claude Code, see each plugin's install section.
The GitHub marketplace commands use the default branch. To test an unmerged checkout, use
`/plugin marketplace add /absolute/path/to/wiseman-skills` in a separate test profile.

## atc-audio

Two skills for working with air traffic control radio:

- **`search-atc-audio`** — find the archived [LiveATC](https://www.liveatc.net) audio
  for an aircraft, airport and time, transcribe it, and work out what was said. It
  picks feeds and 30-minute archive slots from ADS-B times, matches transmissions to
  tracks, identifies unknown callsigns without biasing the model, and cuts clips for
  you to listen to.
- **`transcribe-audio`** — transcribe any audio or video file, either free and local
  (mlx-whisper) or through OpenAI's speech-to-text API. It can remove silence while
  keeping timestamps correct, map times to UTC from LiveATC filenames, write SRT
  subtitles, and handle files over the API's 25 MB limit.

`search-atc-audio` uses `transcribe-audio`'s script, so they ship together.

### Prerequisites

- [uv](https://docs.astral.sh/uv/getting-started/installation/) and
  [ffmpeg](https://ffmpeg.org/download.html) on your PATH. The transcription script
  declares its Python dependencies inline, and `uv run` installs them automatically.
- **Free local transcription** needs a Mac with Apple Silicon. The first run downloads
  the Whisper model from Hugging Face (about 1.5 GB for `large-v3-turbo`).
- **Anywhere else**, set `OPENAI_API_KEY` in your environment to use OpenAI's API
  (paid, roughly $0.006 per minute of audio).
- **If `OPENAI_API_KEY` is set**, transcription uses OpenAI's paid API by default, even
  on a Mac. Ask for local transcription if you'd rather keep audio on your machine.
- **LiveATC downloads** go through your own browser, using a browser tool your agent
  supports, such as [Claude in Chrome](https://claude.com/chrome). Without one, you can
  download the files yourself and give the agent their paths.
- **ADS-B data** makes `search-atc-audio` much more useful: any source of aircraft
  tracks for the time and place you're looking at.

### Install

#### Claude Code

In Claude Code:

```
/plugin marketplace add wiseman/wiseman-skills
/plugin install atc-audio@wiseman-skills
```

`atc-audio` is the plugin; it installs two skills, `search-atc-audio` and
`transcribe-audio`. Claude Code lists them with the plugin name in front, as
`atc-audio:search-atc-audio` and `atc-audio:transcribe-audio`.

#### Codex CLI

Ask Codex's built-in installer for both skills:

```text
$skill-installer install skills/search-atc-audio and skills/transcribe-audio from wiseman/wiseman-skills
```

Or, to use a clone of this repo so your edits take effect directly, link both skill
folders into Codex's user skills folder (use `<project>/.agents/skills` instead for a
single project):

```sh
mkdir -p ~/.agents/skills
ln -s "$PWD/skills/search-atc-audio" "$PWD/skills/transcribe-audio" ~/.agents/skills/
```

Run `/skills` in Codex to check they're there, then use them by asking, or with
`$search-atc-audio` and `$transcribe-audio`.

#### Where they run

These skills are built for an agent running on your own machine. They need local
ffmpeg, uv, a browser tool and (for free transcription) Apple Silicon, so they won't
work as uploaded skills in claude.ai's code-execution sandbox.

### Example prompts

- "What did N12345 say to Long Beach tower when it landed around 16:05Z yesterday?"
- "This TIS-B target left Van Nuys at 02:31Z. Find its callsign on LiveATC."
- "Transcribe this LiveATC file with UTC timestamps and remove the silence."
- "Make SRT subtitles for talk.mp4."

### About LiveATC

The skill downloads archive audio only when you ask for it, and asks you to approve
the specific files (names, count and size) before fetching anything. It doesn't
download in bulk or on speculation. LiveATC is a volunteer-fed service, so please
use it in line with the terms of use on [liveatc.net](https://www.liveatc.net).

## satellite-imagery

One skill, **`satellite-imagery`**, for finding aircraft, ships and radio
transmitters in free satellite imagery anywhere in the world:

- **Sentinel-2 (optical)** — find the passes over a place and the exact moment each
  pixel was imaged (not the misleading strip time), check whether an ADS-B-tracked
  aircraft appears in a scene, or work out which aircraft made a colour-fringed streak.
  It models the band-by-band timing and parallax that produce the red/green/blue
  fringe, fits the ADS-B track to within a pixel, flags false matches (fields, roads,
  cloud, contrails) and writes an overlay image. It also finds ship candidates, renders
  crops, and measures a ship's speed and course from two sightings.
- **Sentinel-1 (radar)** — detect ships by day or night and through cloud, flag fixed
  objects (seen in earlier passes, or at mapped bridges, turbines and platforms) and
  azimuth-ambiguity "ghosts", and predict where a moving ship lands in the image. It
  includes a recipe for checking whether something in a radar image is a real target
  or an artefact. In an AIS benchmark it found every ship of 100 m or more, with about
  1.5 unexplained detections per 1000 km².
- **NISAR (L-band radar)** — the NASA-ISRO radar launched in 2025. Find passes, look at
  airfields and sites north-up in HH and HV at 5-10 m (rows of parked aircraft show; aircraft
  at gates don't), and find radio-interference blobs and where they centre. In tests the
  brightest point of a blob was within about 8 km of 13 of 14 FAA long-range radars. It also
  reads the record NISAR's interference filter keeps, which still shows radars the filter
  removed from the image.
- **Trained vessel detectors** — run [Ai2's](https://github.com/allenai/rslearn_projects)
  Sentinel-2 and Sentinel-1 ship detectors (the models behind Skylight) over whole tiles and
  scenes, with each vessel's predicted length, width, type, speed and heading and a contact sheet
  of the longest ones. In tests they found both UK aircraft carriers and measured their length to
  within 10 m. Against AIS in Danish waters the Sentinel-1 detector found 87 of 99 ships with
  about 1.2 unexplained detections per 1000 km².
- **Whole-tile aircraft detection** — find aircraft in flight anywhere in a Sentinel-2 tile
  without ADS-B, using the flying-airplane detector of Segundo et al. (2021), then identify each
  one with ADS-B. Against ADS-B it found 32 of 36 airliners but few light aircraft; about 95% of
  its detections were real aircraft.
- **Radio interference** — how to detect and locate jammers and radars with Sentinel-1
  (streaks, C-band only: it cannot see GPS jammers) and NISAR (blobs; GPS L2 and L-band radars).

### Prerequisites

- [uv](https://docs.astral.sh/uv/getting-started/installation/) and network access. The
  scripts declare their Python dependencies inline, and `uv run` installs them
  automatically.
- **Sentinel imagery** needs no account: it comes from the Earth Search STAC (Element84) and AWS
  open data, Microsoft Planetary Computer, the Copernicus Data Space catalogue and the
  Copernicus DEM on AWS.
- **Trained vessel detectors** (optional) need git and a one-off `vesselnet.py setup` that
  installs Ai2's code, models and its own Python environment (~6 GB). A CUDA GPU or Apple Silicon
  makes them practical: on an M3 Pro a Sentinel-2 tile takes ~3.5 min and a Sentinel-1 scene ~25 min.
- **Whole-tile aircraft detection** (`flying41.py`, optional) installs PyTorch through `uv run`
  and downloads a 1.1 MB model; a Sentinel-2 tile takes about a minute on an M3 Pro.
- **ADS-B** for checking aircraft can come from any source: pass a CSV of
  `time,lat,lon,alt_geom_ft,alt_baro_ft` with `--track`. Looking aircraft up by ICAO hex,
  and `identify` (which aircraft made this streak?), use the
  [Hexbird](https://hexbird.io) HTTP API: set `HEXBIRD_TOKEN` (and optionally
  `HEXBIRD_API_BASE`).
- **Mapped structures** (OpenStreetMap bridges, turbines, platforms) in the radar ship
  detector also come from Hexbird. Without a token the detector says so and relies on
  comparing earlier passes to flag fixed objects.
- **NISAR** search needs no account, but reading the data needs a free
  [NASA Earthdata Login](https://urs.earthdata.nasa.gov): put
  `machine urs.earthdata.nasa.gov login USER password PASS` in `~/.netrc`, or set
  `EARTHDATA_USERNAME` and `EARTHDATA_PASSWORD`. The tool streams only the window it needs.

### Install

In Claude Code:

```
/plugin marketplace add wiseman/wiseman-skills
/plugin install satellite-imagery@wiseman-skills
```

Claude Code lists the skill as `satellite-imagery:satellite-imagery`.

### Example prompts

- "Did Sentinel-2 catch BAW123 over the Channel on 14 October? Here's its ADS-B track as
  a CSV."
- "This Copernicus Browser crop at 50.72, -0.21 shows a red-green-blue streak. Which
  aircraft was it?"
- "A helicopter's ADS-B went altitude-only offshore near Brighton around 10:40Z. Can you
  find the ship it landed on?"
- "Are these two faint dots behind the ships in this Sentinel-1 image ghosts or other
  vessels?"
- "Run the vessel detector on today's Sentinel-2 tiles off Northumberland and show me anything
  over 230 m."
- "When did Sentinel-1 last image 57.45, 11.45, and are there ships there?"
- "Is there a GPS jammer showing up in NISAR near Kaliningrad this month, and where is it?"
- "What's the bright glow in this NISAR image near Vladivostok? Why can I see hills inside it?"
- "Can NISAR show the aircraft parked at Davis-Monthan? Compare HH and HV."

Images made from the data should carry the credit "Contains modified Copernicus
Sentinel data [year]" or "Contains NASA-ISRO NISAR data, NASA/JPL-Caltech/ISRO, distributed by
ASF DAAC".

## gps-jamming

One skill, **`gps-jammer-geolocation`**, for working out where a GPS jammer was from which
aircraft lost GPS and which didn't:

- **Find bursts** — per-minute counts of aircraft with degraded GPS integrity over an area
  and date range, with bursts labelled by NOTAM or other schedule windows.
- **Label aircraft** — from ADS-B Exchange-style snapshots, mark each aircraft as affected
  or healthy at every snapshot for the whole event, using the receiver-side `gpsOkBefore`
  marker. Jammed aircraft are placed by dead reckoning from the speed and track they keep
  reporting, not from MLAT, which can be wrong by tens of miles. Works for bursts and for
  jamming that stays on for hours.
- **Fit the source** — one model covers strong and weak jammers: the reach is the smaller
  of a power limit and the radio horizon, a share of aircraft inside it lose GPS, and one
  range of bearings may be jammed weakly. A model-free map of the affected share is there
  to check the fit against.
- **Calibrate** — simulations on the real tracks (each aircraft with its own
  susceptibility, measured flicker and recovery lag, position error, and a jammer that is
  not the same in every direction) set a 95% region and check that it covers the true
  source.
- **Cross-checks** — a refit with no weak sector (to show whether the answer depends on
  the jammer being directional), a refit that also scores the moments aircraft lost and
  regained GPS (a second estimate from the same labels; in tests it did not tighten any
  well-located fit), a two-source test, and horizon crossings.
- **Interpretation notes** — what went wrong in earlier versions and how to avoid
  overclaiming, from US range tests, an unannounced burst over the North Sea, UK events
  and Baltic jamming, with a log of how the method has changed and a record of tests
  against known or nominal sources.

The location is inferred through a model, not measured, and the skill reports it that way.
In tests it found the right area for a strong jammer, but its regions were too small for
weak, directional or multiple jammers: see the test record in the skill's
`references/method.md`.

### Prerequisites

- [uv](https://docs.astral.sh/uv/getting-started/installation/). The scripts declare their
  Python dependencies inline, and `uv run` installs them automatically.
- **An ADS-B archive** of ADS-B Exchange-style `aircraft.json` snapshots (bz2, one every
  15–16 s) covering the burst and 10–12 minutes before it, laid out as
  `ROOT/<YYYY-MM-DD>/aircraft-YYYYMMDD-HHMMSS.json.bz2`. The snapshots must include the
  `gpsOkBefore` field.
- **Finding bursts** uses the [HEXBIRD](https://hexbird.io) HTTP API, with a token from
  HEXBIRD's MCP tool `issue_http_api_token`. Without it, bring per-minute counts of
  degraded aircraft from another source.
- A full fit with calibration takes 30–60 minutes per event on a laptop with several cores
  (0.5–1 GB of memory per worker).

### Install

In Claude Code:

```
/plugin marketplace add wiseman/wiseman-skills
/plugin install gps-jamming@wiseman-skills
```

Claude Code lists the skill as `gps-jamming:gps-jammer-geolocation`.

### Example prompts

- "Where was the GPS jammer that hit aircraft over the Netherlands at 17:08Z on 9 November?"
- "Did today's GPS outage over the Mojave come from China Lake's NOTAM'd test, or from
  somewhere else?"
- "Find GPS-interference bursts off southern California from 1 to 24 September and label
  them with the Point Mugu NOTAM windows."
- "Was this jammer on the ground or airborne?"

## hexbird-video

One skill, **`hexbird-video`**, for turning an open-source aviation investigation into a
short documentary film rendered in [HyperFrames](https://hyperframes.studio):

- **Research to script** — organize evidence in slices, build a sourced `STORYLINES.md`
  fact table (including what was *not* found), and lock verified-vs.-inferred rules and
  per-timestamp visual QA checks in `SCRIPT.md`.
- **Audio-first, zero-overlap timeline** — trim and VHF-bandpass LiveATC radio clips to
  `-17 LUFS`, add narration (ElevenLabs, another TTS voice, or recorded voiceover —
  hash-cached if paid TTS) in the gaps only, and derive every beat duration directly from
  measured audio timings.
- **Map plates & jitter-free tracks** — pre-stitch multi-tier basemap plates (dark-graded
  Esri satellite by default, or any XYZ/WMTS basemap such as sectionals or dark OSM),
  project tracks and TFR rings into normalized Web Mercator, smooth unevenly spaced MLAT
  fixes with Gaussian-weighted local linear regression against time
  (`scripts/track_utils.py`), and render aircraft callsign pills above place labels with
  automatic collision repulsion.
- **Mandatory accuracy audit** — re-transcribe every trimmed radio clip against its
  on-screen caption, verify the on-screen simulation clock against real radio timestamps,
  check verified-vs.-inferred phrasing and ACARS redaction, and emit `.en.srt` and
  `.en.vtt` closed captions.

### Start a cut

From a checkout, create a new project with `uv run skills/hexbird-video/scripts/film.py init cut`.
Edit `cut/film.json` to add speech windows and recorded narration. The
[production guide](skills/hexbird-video/references/production.md) covers rebuilding,
checking the timeline and exporting SRT/VTT captions. The starter renders a title
and audio. Compose the map and story scenes for each investigation.

### Prerequisites

- [uv](https://docs.astral.sh/uv/getting-started/installation/),
  [ffmpeg](https://ffmpeg.org/download.html), and the HyperFrames CLI (`hyperframes`).
- **Hexbird** (MCP or HTTP API) for ADS-B/MLAT/TIS-B tracks and ACARS.
- **`atc-audio`** plugin (`search-atc-audio` and `transcribe-audio`) for LiveATC clips
  and pre-render radio caption audits.
- **`ELEVENLABS_API_KEY`** only when using ElevenLabs for narration.

### Install

In Claude Code:

```
/plugin marketplace add wiseman/wiseman-skills
/plugin install hexbird-video@wiseman-skills
```

Claude Code lists the skill as `hexbird-video:hexbird-video`.

### Example prompts

- "Turn this incident folder into a 3-minute Hexbird video in HyperFrames."
- "Build the Esri map plates and `data.js` tracks for this flight, with MLAT smoothing."
- "Run a full accuracy audit on `film/` before our final render."
- "Generate `.en.srt` and `.en.vtt` captions from the rendered film timings."

## Development

Use Python 3.11+ and [uv](https://docs.astral.sh/uv/). The locked development environment
covers the offline tests. Each distributed script keeps its own inline dependencies.

```sh
uv sync --locked
uv run --locked ruff check
uv run --locked ruff format --check
uv run --locked python -m unittest discover -s tests -v
```

Before releasing, run `claude plugin validate .claude-plugin/marketplace.json` and bump the
version of **each plugin whose shipped files changed**. Bump the catalogue version when its
listing changes. A hosted plugin with an unchanged version may stay cached.

## License

MIT. See [LICENSE](LICENSE).
