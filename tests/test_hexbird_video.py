"""Offline tests for the hexbird-video track_utils script.

Run from the repository root with:
  uv run --with numpy python -m unittest tests/test_hexbird_video.py -v
"""

import importlib.util
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

try:
    import numpy as np
except ImportError:
    np = None

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/hexbird-video/scripts"


def load_track_utils():
    spec = importlib.util.spec_from_file_location("track_utils", SCRIPTS / "track_utils.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["track_utils"] = mod
    spec.loader.exec_module(mod)
    return mod


@unittest.skipIf(np is None, "numpy not installed")
class TestTrackUtils(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tu = load_track_utils()

    def test_mercator_roundtrip(self):
        lons = np.array([-118.4085, -77.305, 0.0, 139.7798])
        lats = np.array([33.9416, 38.502, 0.0, 35.5494])
        mx, my = self.tu.norm_xy(lons, lats)
        lon2, lat2 = self.tu.inv_norm_xy(mx, my)
        np.testing.assert_allclose(lon2, lons, atol=1e-9)
        np.testing.assert_allclose(lat2, lats, atol=1e-9)

    def test_tfr_radius_norm(self):
        r = self.tu.tfr_radius_norm(30.0, 33.9425)
        expected = (30.0 * 1852.0) / (40075016.686 * math.cos(math.radians(33.9425)))
        self.assertAlmostEqual(r, expected, places=10)

    def test_clean_outliers_drops_spike(self):
        # Steady 240 kt eastbound flight (4 NM/min = ~0.08 deg lon/min at lat 34) with one 100 NM jump
        t = np.arange(0.0, 120.0, 10.0)
        lat = np.full_like(t, 34.0)
        lon = -118.5 + (t / 60.0) * 0.08
        lat[5] += 1.5  # ~90 NM spike in 10 s (> 30,000 kt)
        ct, clat, clon = self.tu.clean_outliers(t, lat, lon, max_kt=700.0)
        self.assertEqual(len(ct), len(t) - 1)
        self.assertTrue(np.all(np.abs(clat - 34.0) < 0.01))

    def test_smooth_mlat_preserves_linear_and_reduces_jitter(self):
        # Unevenly spaced timestamps (3-10 s) on a constant-velocity straight approach
        rng = np.random.default_rng(42)
        dts = rng.choice([3.0, 5.0, 7.0, 10.0], size=40)
        t = np.concatenate([[0.0], np.cumsum(dts)])
        true_lat = 33.94 + 0.0005 * t
        true_lon = -118.40 - 0.0010 * t
        is_mlat = np.ones(len(t), dtype=bool)

        # Pure linear flight should stay exact
        slat, slon = self.tu.smooth_mlat(t, true_lat, true_lon, is_mlat, sigma=10.0)
        np.testing.assert_allclose(slat, true_lat, atol=1e-9)
        np.testing.assert_allclose(slon, true_lon, atol=1e-9)

        # Add along-track jitter and verify median |dspeed| drops substantially
        noisy_lat = true_lat + rng.normal(0.0, 0.0015, size=len(t))
        noisy_lon = true_lon + rng.normal(0.0, 0.0020, size=len(t))
        raw_pack = self.tu.pack_track(t, noisy_lat, noisy_lon, min_dt=1.0, mlat=None)
        mlat_pack = self.tu.pack_track(t, noisy_lat, noisy_lon, min_dt=1.0, mlat=is_mlat)
        raw_jit = self.tu.jitter_kt(raw_pack)
        mlat_jit = self.tu.jitter_kt(mlat_pack)
        self.assertIsNotNone(raw_jit)
        self.assertIsNotNone(mlat_jit)
        self.assertLess(mlat_jit, raw_jit * 0.6)

    def test_smooth_mlat_does_not_bridge_gaps(self):
        # Two segments separated by a 120 s gap (> 60 s) at different latitudes
        t = np.array([0.0, 5.0, 10.0, 15.0, 20.0, 140.0, 145.0, 150.0, 155.0, 160.0])
        lat = np.array([34.0] * 5 + [35.0] * 5)
        lon = np.full_like(t, -118.4)
        slat, _ = self.tu.smooth_mlat(t, lat, lon, np.ones(len(t), dtype=bool))
        np.testing.assert_allclose(slat[:5], 34.0, atol=1e-9)
        np.testing.assert_allclose(slat[5:], 35.0, atol=1e-9)

    def test_film_time_interpolation(self):
        rows = [[0.0, 100.0], [10.0, 200.0], [20.0, 400.0]]
        self.assertEqual(self.tu.film_time(rows, 150.0), 5.0)
        self.assertEqual(self.tu.film_time(rows, 300.0), 15.0)
        with self.assertRaises(ValueError):
            self.tu.film_time(rows, 500.0)

    def test_audit_lost_fix_and_gaps(self):
        def track(t, lat):
            x, y = self.tu.norm_xy(np.zeros(len(t)), lat)
            return dict(t=t, x=x.tolist(), y=y.tolist())

        a = track([0, 10, 20, 30, 40], [0, 0.01, 0.03, 0.03, 0.04])
        b = track([0, 10, 30, 40], [0, 0.01, 0.03, 0.04])
        self.assertAlmostEqual(self.tu.max_shift_nm(a, b), 0.6, places=5)
        c = track([100, 110, 300, 310, 500, 510], [0, 0.01, 0.03, 0.06, 0.08, 0.09])
        self.assertIsNone(self.tu.max_shift_nm(a, c))
        self.assertIsNone(self.tu.jitter_kt(c))
        with tempfile.TemporaryDirectory() as td:
            f, g = Path(td, "a"), Path(td, "b")
            f.write_text(json.dumps({"tracks": {"lost": a}}))
            g.write_text("{}")
            self.assertIn("tracks/lost REMOVED", self.tu.compare_data_js(f, g))

    def test_compare_data_js(self):
        t = np.arange(0.0, 100.0, 5.0)
        lat = 34.0 + 0.0005 * t
        lon = -118.4 - 0.0010 * t
        tr1 = self.tu.pack_track(t, lat, lon, min_dt=5.0)
        tr2 = self.tu.pack_track(t, lat + 0.001, lon, min_dt=5.0)
        with tempfile.TemporaryDirectory() as td:
            p1 = Path(td) / "old.js"
            p2 = Path(td) / "new.js"
            p1.write_text("window.FILM = " + json.dumps({"plates": {}, "tracks": {"af1": tr1}}) + ";\n")
            p2.write_text("window.FILM = " + json.dumps({"plates": {}, "tracks": {"af1": tr2}}) + ";\n")
            lines = self.tu.compare_data_js(p1, p2)
            self.assertTrue(any("plates identical: True" in ln for ln in lines))
            self.assertTrue(any("af1" in ln and "max shift 0.06 NM" in ln for ln in lines))


if __name__ == "__main__":
    unittest.main()
