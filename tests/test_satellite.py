"""Offline catalogue, image preparation and vessel output checks."""

import sys
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/satellite-imagery/scripts"))
import s1tool
import s2tool
import flying41
import vesselnet


class SatelliteTests(unittest.TestCase):
    def test_csv_offsets(self):
        with TemporaryDirectory() as root:
            path = Path(root, "track.csv")
            path.write_text("time,lat,lon\n2026-01-01T10:00:00-08:00,1,2\n")
            self.assertEqual(s2tool.read_track_csv(path)[0]["t"], s2tool.parse_time("2026-01-01T18:00:00Z"))

    def test_stac_continuations(self):
        pages = [Mock() for _ in range(3)]
        for i, links in enumerate(
            [
                [dict(rel="next", href="search", method="POST", merge=True, body={"token": "2"})],
                [dict(rel="next", href="?page=3")],
                [],
            ]
        ):
            pages[i].json.return_value = dict(features=[i], links=links)
        with patch.object(s1tool.HTTP, "request", side_effect=pages) as fetch:
            self.assertEqual(s1tool.stac_search("test", 1, 2, "start", "end"), [0, 1, 2])
        self.assertEqual(fetch.call_args_list[1].kwargs["json"]["collections"], ["test"])
        self.assertEqual(fetch.call_args_list[1].kwargs["json"]["token"], "2")
        self.assertEqual(fetch.call_args.args[0], "GET")

    def test_rgb_baseline(self):
        with patch.object(flying41.rasterio, "open") as op:
            op.return_value.__enter__.return_value.read.return_value = np.array([[0, 3000, 6000]])
            rgb, _ = flying41.rgb_image(dict(B04="r", B03="g", B02="b"), 4)
            np.testing.assert_allclose(rgb[0, :, 0], [0, 0.5, 1])

    def test_overlapping_vessel_tiles(self):
        feature = {"geometry": {"coordinates": [2, 1]}, "properties": {"attributes": {"heading": 365}}}
        with TemporaryDirectory() as root:
            Path(root, "out.geojson").write_text(json.dumps({"features": [feature]}))
            rows = vesselnet.load([root, root])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["heading"], 5)
