# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Create an editable HyperFrames project and build an audio-first cut with sidecar captions."""

import argparse
import html
import json
import math
from pathlib import Path
import shutil
import subprocess
import textwrap
import tempfile
import wave

STARTER = Path(__file__).resolve().parents[1] / "assets" / "starter"


def seconds(value):
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"Invalid time: {value}")
    return number


def prepare(src, dst, offset, length, kind):
    """Re-encode the selected speech without changing its time origin."""
    filters = ["highpass=f=240", "lowpass=f=3600"] if kind == "radio" else []
    filters += ["loudnorm=I=-17:TP=-1.5:LRA=11", "afade=t=in:d=0.05"]
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", str(seconds(offset)), "-i", str(src)]
    if length is not None:
        length = seconds(length)
        if not length:
            raise ValueError("Empty trim window")
        filters.insert(0, f"atrim=duration={length}")
    subprocess.run(
        cmd
        + [
            "-map",
            "0:a:0",
            "-af",
            ",".join(filters),
            "-ac",
            "1",
            "-ar",
            "48000",
            "-c:a",
            "pcm_s16le",
            str(dst),
        ],
        check=True,
    )
    with wave.open(str(dst), "rb") as audio:
        duration = audio.getnframes() / audio.getframerate()
    if duration <= 0 or (length and duration < length - 0.02):
        raise ValueError(f"Missing or truncated audio: {src}")
    return duration


def schedule(cues, gap, limit=None):
    """Use integer milliseconds to keep media and both caption formats in sync."""
    end = 0
    gap = round(1000 * seconds(gap))
    for i, cue in enumerate(cues):
        start = round(seconds(cue["start"]) * 1000) if "start" in cue else end + (gap if i else 0)
        if start < end:
            raise ValueError(f"Cue {i + 1} overlaps the preceding cue")
        end = start + round(1000 * seconds(cue["duration"]))
        if end <= start or (limit is not None and end > round(seconds(limit) * 1000)):
            raise ValueError(f"Cue {i + 1} empty or outside the film")
        yield {**cue, "start": start / 1000, "duration": (end - start) / 1000}


def timestamp(ms, vtt):
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    sec, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{sec:02}{'.' if vtt else ','}{ms:03}"


def captions(cues, vtt=False):
    blocks = ["WEBVTT"] if vtt else []
    for cue in cues:
        text = " ".join(cue["text"].split())
        if not text:
            raise ValueError("Caption text is empty")
        speaker = cue.get("speaker")
        if speaker:
            label = f"[{speaker}, radio]" if cue["kind"] == "radio" else f"[{speaker}]"
            text = label.replace(" ", "\u00a0") + " " + text
        lines = textwrap.wrap(text, width=42, break_long_words=False, break_on_hyphens=False)
        if any(len(line) > 42 for line in lines):
            raise ValueError("Shorten the unbreakable caption token")
        pages = ["\n".join(lines[i : i + 2]).replace("\u00a0", " ") for i in range(0, len(lines), 2)]
        start = round(1000 * cue["start"])
        length = round(1000 * cue["duration"])
        total = sum(map(len, pages))
        elapsed = 0
        for page in pages:
            a = start + round(length * elapsed / total)
            elapsed += len(page)
            b = start + round(length * elapsed / total)
            if b <= a:
                raise ValueError("Caption page has no display time")
            prefix = "" if vtt else f"{len(blocks) + 1}\n"
            blocks.append(
                f"{prefix}{timestamp(a, vtt)} --> {timestamp(b, vtt)}\n{html.escape(page, quote=False)}"
            )
    return "\n\n".join(blocks) + "\n\n"


def plan(project, config, directory, *, encode):
    cues = []
    for i, cue in enumerate(config["cues"], 1):
        kind = cue["kind"]
        if kind not in ("radio", "narration"):
            raise ValueError(f"Unknown cue kind: {kind}")
        src = project / cue["source"]
        asset = f"assets/audio/{kind}/cue-{i:03}.wav"
        dst = directory / asset
        if encode:
            dst.parent.mkdir(exist_ok=True, parents=True)
            duration = prepare(src, dst, cue.get("offset", 0), cue.get("length"), kind)
        else:
            with wave.open(str(dst), "rb") as audio:
                duration = audio.getnframes() / audio.getframerate()
        cues.append({**cue, "asset": asset, "duration": duration})
    cues = list(schedule(cues, config.get("gap", 0.42), config.get("duration")))
    return cues


def render_files(project, config, cues):
    end = cues[-1]["start"] + cues[-1]["duration"] if cues else 0
    duration = round(seconds(config.get("duration", end)), 3)
    if not duration:
        raise ValueError("Specify a film duration or supply audio")
    tags = []
    for i, cue in enumerate(cues, 1):
        lane = 5 if cue["kind"] == "radio" else 6
        tags.append(
            f'<audio class="clip" id="cue-{i:03}" data-start="{cue["start"]}" data-duration="{cue["duration"]}" data-track-index="{lane}" src="{cue["asset"]}"></audio>'
        )
    outputs = {
        "renders/cut.en.srt": captions(cues),
        "renders/cut.en.vtt": captions(cues, True),
        "timings.json": json.dumps(cues, indent=2, ensure_ascii=False) + "\n",
    }
    for name, target in [("index", "index.html"), ("title", "compositions/title.html")]:
        template = (project / f"{name}.template.html").read_text(encoding="utf-8")
        outputs[target] = (
            template.replace("{{DURATION}}", str(duration))
            .replace("{{AUDIO}}", "\n    ".join(tags))
            .replace("{{TITLE}}", html.escape(config["title"]))
        )
    return outputs


def build(project, *, check=False):
    config = json.loads((project / "film.json").read_text(encoding="utf-8"))
    film = project / "film"
    # Stage the whole edit so a failed trim or overlap cannot damage an earlier cut.
    with tempfile.TemporaryDirectory(dir=project) as tmp:
        stage = Path(tmp)
        cues = plan(project, config, film if check else stage, encode=not check)
        outputs = render_files(project, config, cues)
        for target, text in outputs.items():
            if check:
                if (film / target).read_text(encoding="utf-8") != text:
                    raise ValueError(f"{target} differs from the edit. Rebuild from film.json and templates.")
            else:
                (stage / target).parent.mkdir(parents=True, exist_ok=True)
                (stage / target).write_text(text, encoding="utf-8")
        if not check:
            for path in stage.rglob("*"):
                if path.is_file():
                    dest = film / path.relative_to(stage)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    path.replace(dest)
    print(f"{'Checked' if check else 'Built'} {film} ({len(cues)} cues)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["init", "build", "check"])
    parser.add_argument("project", type=Path)
    args = parser.parse_args()
    root = args.project.resolve()
    if args.action == "init":
        shutil.copytree(STARTER, root)
    build(root, check=args.action == "check")


if __name__ == "__main__":
    main()
