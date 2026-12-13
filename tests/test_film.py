"""Exercise the standalone starter without downloading imagery, fonts or speech."""

import json
from pathlib import Path
import tempfile
import unittest
import shutil
import sys
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/hexbird-video/scripts"))
import film
import track_utils


class FilmTests(unittest.TestCase):
    def test_bounds(self):
        for start in (0.9, 2, float("nan")):
            with self.assertRaises(ValueError):
                list(film.schedule([{"duration": 1}, {"duration": 1, "start": start}], 0, 2))

    def test_wrapping_and_timestamps(self):
        cues = list(film.schedule([dict(start=1.2, duration=4, text="one two three " * 18)], 0))
        srt = film.captions(cues)
        self.assertIn("00:00:01,200", srt)
        self.assertIn("00:00:05.200", film.captions(cues, True))
        for block in srt.strip().split("\n\n"):
            self.assertLessEqual(len(block.splitlines()), 4)
            self.assertLessEqual(max(map(len, block.splitlines())), 42)

    def test_project_tracks(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "fixes.csv"
            path.write_text("id,t,lat,lon,mlat\nflight,100,10,20,0\nflight,110,10.01,20,1\n")
            out = path.with_suffix(".js")
            track_utils.main(["pack", str(path), str(out)])
            self.assertEqual(track_utils.load_data_js(out)["tracks"]["flight"]["t"], [100, 110])
            with self.assertRaises(FileExistsError):
                track_utils.main(["pack", str(path), str(out)])

    @unittest.skipUnless(shutil.which("ffmpeg"), "Requires ffmpeg")
    def test_build_and_verify(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "project"
            shutil.copytree(film.STARTER, root)
            with wave.open(str(root / "test.wav"), "wb") as audio:
                audio.setparams((1, 2, 16000, 0, "NONE", ""))
                audio.writeframes(b"\x00\x10\x00\xf0" * 16000)
            cue = {"source": "test.wav", "kind": "radio", "length": 1, "text": "first"}
            cfg = {"title": "A & B", "cues": [cue, {**cue, "text": "second", "kind": "narration"}]}
            (root / "film.json").write_text(json.dumps(cfg))
            film.build(root)
            film.build(root, check=True)
            index = root / "film/index.html"
            self.assertIn("A &amp; B", index.read_text())
            self.assertIn("00:00:01,420", (root / "film/renders/cut.en.srt").read_text())
            cfg["cues"][1]["start"] = 0.1
            (root / "film.json").write_text(json.dumps(cfg))
            with self.assertRaisesRegex(ValueError, "overlap"):
                film.build(root)
            cfg["cues"][1].pop("start")
            (root / "film.json").write_text(json.dumps(cfg))
            film.build(root, check=True)
            index.write_text("bad timing")
            with self.assertRaisesRegex(ValueError, "differs"):
                film.build(root, check=True)
