"""Offline tests for the gps-jammer-geolocation scripts: synthetic snapshots with a planted jammer, no network.

Run from the repository root with:
  uv run --with numpy --with matplotlib --with pillow python -m unittest tests/test_gps_jammer.py -v
"""

import datetime as dt
import subprocess
from unittest import mock
import bz2
import importlib.util
import io
import json
import math
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path

try:
    import numpy as np
except ImportError:  # the fitters need numpy
    np = None

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/gps-jammer-geolocation/scripts"
sys.path.insert(0, str(SCRIPTS))


def load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


K = 1.2287
T0 = 1_800_000_000 - 1_800_000_000 % 86400 + 12 * 3600  # a day boundary + 12:00:00 UTC


def nm(a, b, c, d):
    p1, p2 = math.radians(a), math.radians(c)
    dl = math.radians(d - b)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 3440.065 * math.asin(math.sqrt(min(1, h)))


def make_snapshots(
    root,
    src=(54.0, 4.0),
    mode="horizon",
    n_ac=260,
    on=(600, 1500),
    dur=2100,
    seed=3,
    key="ac",
    reach=45.0,
    src_h=0.0,
    box=(50.5, 57.5, -1.5, 9.5),
):
    """Aircraft on straight tracks; a jammer at src between on[0] and on[1] s. Jammed aircraft send NACp 0 and no
    position, but keep sending speed and track. Returns {hex: [(t, lat, lon, jammed)]} (truth)."""
    import random

    rng = random.Random(seed)
    day = time.strftime("%Y-%m-%d", time.gmtime(T0))
    d = Path(root) / day
    d.mkdir(parents=True)
    ac = []
    for i in range(n_ac):
        ac.append(
            dict(
                hex=f"{0x400000 + i:06x}",
                lat=rng.uniform(box[0], box[1]),
                lon=rng.uniform(box[2], box[3]),
                trk=rng.uniform(0, 360),
                gs=rng.uniform(380, 480),
                alt=rng.choice([24000, 30000, 34000, 36000, 38000, 40000]),
                u=rng.random(),
                t=rng.choice(["B738", "A320", "A21N", "B77W", "A359"]),
            )
        )
    truth = {a["hex"]: [] for a in ac}
    lost = {}
    for t in range(0, dur + 1, 16):
        rows = []
        for i, a in enumerate(ac):
            dd = a["gs"] * t / 3600 / 60
            la = a["lat"] + dd * math.cos(math.radians(a["trk"]))
            lo = a["lon"] + dd * math.sin(math.radians(a["trk"])) / math.cos(math.radians(a["lat"]))
            dist = nm(src[0], src[1], la, lo)
            jam = False
            if on[0] <= t < on[1]:
                if mode == "horizon":
                    jam = dist < 0.95 * K * (math.sqrt(a["alt"]) + math.sqrt(src_h)) and a["u"] < 0.95
                else:
                    jam = a["u"] < 0.95 / (
                        1 + (dist / reach) ** 4
                    )  # each aircraft has its own threshold distance
            truth[a["hex"]].append((T0 + t, la, lo, jam))
            r = {
                "hex": a["hex"],
                "flight": "TST" + a["hex"][-3:],
                "t": a["t"],
                "alt_baro": a["alt"],
                "gs": round(a["gs"], 1),
                "track": round(a["trk"], 2),
                "seen": 0.3,
            }
            if jam:
                lost.setdefault(a["hex"], (T0 + t, la, lo))
                r.update(
                    type="mode_s",
                    nac_p=0,
                    nic=0,
                    gpsOkBefore=lost[a["hex"]][0],
                    gpsOkLat=lost[a["hex"]][1],
                    gpsOkLon=lost[a["hex"]][2],
                )
            else:
                lost.pop(a["hex"], None)
                r.update(
                    type="adsb_icao",
                    lat=round(la, 5),
                    lon=round(lo, 5),
                    nac_p=10,
                    nic=8,
                    seen_pos=0 if i % 3 == 0 else 0.4,
                )
            rows.append(r)
        name = time.strftime("aircraft-%Y%m%d-%H%M%S.json.bz2", time.gmtime(T0 + t))
        with bz2.open(d / name, "wt") as fh:
            json.dump({"now": (T0 + t) * 1000, key: rows}, fh)
    return day, truth


def quiet(fn, *a, **k):
    with redirect_stdout(io.StringIO()):
        return fn(*a, **k)


class CensusTests(unittest.TestCase):
    def test_queries_are_isolated(self):
        b = load("find_bursts")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(b.requests, "post") as post:
            post.return_value.text = json.dumps(
                dict(minute="2026-01-01 12:00", aircraft=4, degraded=0, lat=0, lon=0)
            )
            for box, alt in [([0, 1, 2, 3], 8), ([0, 1, 2, 3], 8), ([4, 5, 6, 7], 8), ([4, 5, 6, 7], 10)]:
                b.fetch("2026-01-01", "fake", box, alt, tmp)
            self.assertEqual(post.call_count, 3)
            post.return_value.raise_for_status.side_effect = b.requests.HTTPError("expired")
            with self.assertRaisesRegex(SystemExit, "Incomplete coverage"):
                b.fetch("2026-01-02", "fake", box, alt, tmp)

    def test_overnight_window(self):
        b = load("find_bursts")
        start = dt.datetime(2026, 1, 1, 23)
        windows = [("test", start.date(), start.date(), "2300-0100")]
        for hours, expected in [(-1, "none"), (0, "test"), (2, "test"), (3, "none"), (24, "none")]:
            self.assertEqual(b.windows_for(start + dt.timedelta(hours=hours), windows), expected)


class LabelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.L = load("label_snapshots")
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.day, cls.truth = make_snapshots(root / "snap")
        cls.res = quiet(
            cls.L.build,
            str(root / "snap"),
            cls.day,
            "ev",
            "120950",
            "122530",
            (49, 59, -4, 12),
            str(root / "data"),
            workers=1,
        )

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_run_event(self):
        root = Path(self.tmp.name)
        args = [
            sys.executable,
            str(SCRIPTS / "run_event.py"),
            "--id",
            "integration",
            "--root",
            str(root / "snap"),
            "--date",
            self.day,
            "--start",
            "120950",
            "--end",
            "122530",
            "--bbox",
            "49",
            "59",
            "-4",
            "12",
            "--grid",
            "53",
            "55",
            "3",
            "5",
            "--workers",
            "1",
            "--every",
            "5",
            "--fit-args",
            "--step 1",
            "--reps",
            "3",
            "2",
            "--out",
            str(root),
        ]
        result = subprocess.run(args, cwd=root, capture_output=True, text=True, timeout=150)
        self.assertEqual(
            result.returncode, 0, result.stderr + (root / "fit/integration.log").read_text()[-1500:]
        )
        report = json.loads((root / "fit/integration_summary.json").read_text())
        self.assertIn("region95", report)
        self.assertEqual(report["date"], self.day)

    def test_jammed_aircraft_stay_in_the_data(self):
        ins = self.res["instants"]
        first = {r["hex"] for r in ins[8]["rows"] if r["y"]}
        late = {r["hex"] for r in ins[-8]["rows"] if r["y"]}
        self.assertGreater(len(first), 15)
        # aircraft jammed early that are still truly jammed late must still be rows (the per-block cohorts dropped them all)
        still = {h for h in first if self.truth[h][int((ins[-8]["now"] - T0) // 16)][3]}
        self.assertGreater(len(still), 5)
        self.assertTrue(still <= late)

    def test_each_snapshot_once_and_exact_zero_seen_pos_is_fresh(self):
        ts = [x["now"] for x in self.res["instants"]]
        self.assertEqual(len(ts), len(set(ts)))
        self.assertLess(sum(self.res["censoring"].values()), 0.02 * sum(x["n"] for x in self.res["instants"]))

    def test_jammed_positions_follow_the_track(self):
        errs = []
        for x in self.res["instants"]:
            for r in x["rows"]:
                if r["y"]:
                    t, la, lo, jam = self.truth[r["hex"]][int(round((x["now"] - T0) / 16))]
                    errs.append(nm(la, lo, r["lat"], r["lon"]))
                    self.assertTrue(jam)
        self.assertGreater(len(errs), 500)
        self.assertLess(sorted(errs)[int(0.95 * len(errs))], 1.0)

    def test_switches_lag_and_transitions(self):
        sw = self.res["switches"]
        self.assertEqual(len(sw["on"]), 1)
        self.assertEqual(len(sw["off"]), 1)
        self.assertLess(abs(sw["on"][0] - (T0 + 600)), 40)
        self.assertLess(abs(sw["off"][0] - (T0 + 1500)), 40)
        self.assertLess(self.res["recovery_lag_s"]["q90"], 40)  # recovery is immediate in the synthetic data
        kinds = {(t["kind"], bool(t["near_on"] or t["near_off"])) for t in self.res["transitions"]}
        self.assertIn(("entry", False), kinds)
        self.assertIn(("exit", False), kinds)
        self.assertIn(("entry", True), kinds)

    def test_reads_the_aircraft_key(self):
        with tempfile.TemporaryDirectory() as t:
            day, _ = make_snapshots(Path(t) / "snap", n_ac=40, dur=400, on=(9999, 9999), key="aircraft")
            res = quiet(
                self.L.build,
                str(Path(t) / "snap"),
                day,
                "k",
                "120300",
                "120600",
                (49, 59, -4, 12),
                str(Path(t) / "data"),
                workers=1,
            )
            self.assertGreater(res["cohort"], 20)


@unittest.skipIf(np is None, "numpy not installed")
class FitTests(unittest.TestCase):
    def run_fit(self, mode, src, extra=(), bbox=(49, 59, -4, 12), **kw):
        L = load("label_snapshots")
        SF = load("source_fit")
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            day, _ = make_snapshots(root / "snap", src=src, mode=mode, **kw)
            quiet(
                L.build,
                str(root / "snap"),
                day,
                "ev",
                "120950",
                "122530",
                bbox,
                str(root / "data"),
                workers=1,
            )
            argv = [
                "source_fit.py",
                "profile",
                str(root / "data/ev.json"),
                "--grid",
                str(src[0] - 1.2),
                str(src[0] + 1.2),
                str(src[1] - 2),
                str(src[1] + 2),
                "--step",
                "0.1",
                "--out",
                str(root / "fit"),
                *extra,
            ]
            old = sys.argv
            sys.argv = argv
            try:
                quiet(SF.main)
            finally:
                sys.argv = old
            with open(root / "fit_profile.json") as fh:
                return json.load(fh)

    def test_horizon_limited_source_is_recovered(self):
        out = self.run_fit("horizon", (54.0, 4.0))
        b = out["best"]
        self.assertLess(nm(54.0, 4.0, b["lat"], b["lon"]), 9)
        self.assertIsNone(b["reach_nm"])
        self.assertAlmostEqual(b["edge"], 0.95, delta=0.03)

    def test_power_limited_source_is_recovered(self):
        out = self.run_fit("power", (54.0, 4.0), n_ac=700, reach=45.0)
        b = out["best"]
        self.assertLess(nm(54.0, 4.0, b["lat"], b["lon"]), 20)
        self.assertIsNotNone(b["reach_nm"])
        self.assertLessEqual(b["reach_nm"], 90)
        self.assertGreater(out["best_by_family"]["horizon_limited"]["deficit"], 5)

    def test_entries_and_exits_lie_at_the_edge(self):
        # a box much wider than the footprint (about 220 NM), so that aircraft fly into it as well as out of it
        out = self.run_fit(
            "horizon",
            (54.0, 4.0),
            extra=["--transitions", "both"],
            n_ac=700,
            box=(47.0, 61.0, -9.0, 17.0),
            bbox=(46, 62, -11, 19),
        )
        b = out["best"]
        tr = out["transitions"]
        self.assertLess(nm(54.0, 4.0, b["lat"], b["lon"]), 9)
        self.assertGreaterEqual(tr["entries"], 5)
        self.assertGreaterEqual(tr["exits"], 5)
        # every aircraft in the synthetic event fails and recovers exactly at the edge
        self.assertGreaterEqual(
            tr["share_better_explained_by_the_fitted_edge_than_by_the_floor"]["entries"], 0.8
        )
        self.assertGreaterEqual(
            tr["share_better_explained_by_the_fitted_edge_than_by_the_floor"]["exits"], 0.8
        )
        t = tr["best_transitions_only_coarse_grid"]
        self.assertLess(nm(54.0, 4.0, t["lat"], t["lon"]), 25)  # entries and exits alone find it
        self.assertGreater(tr["score_at_best"], tr["score_if_no_bracket_fitted"] + tr["entries"])

    def test_pattern_tests_for_entries_and_exits(self):
        SF = load("source_fit")
        A = SF.A
        A.clear()
        # one instant: eight jammed aircraft on a ring round 54N 4E, one more far to the east, a healthy one in the middle, one outside
        ang = np.radians(np.arange(8) * 45)
        lat = np.r_[54 + np.cos(ang), 54.0, 54.0, 54.0]
        lon = np.r_[4 + 1.7 * np.sin(ang), 12.0, 4.0, 8.0]
        y = np.r_[np.ones(9, bool), False, False]
        n = len(y)
        A.update(
            lat=lat,
            lon=lon,
            alt=np.full(n, 30000.0),
            inv=np.arange(n),
            t=np.zeros(n),
            tid=np.zeros(n, int),
            tu=np.zeros(1),
            byt=[np.arange(n)],
        )
        keep = np.ones(n, bool)
        self.assertGreater(SF.surrounded(9, y, keep), 30)  # in the middle: surrounded, so it crossed no edge
        self.assertLess(
            SF.surrounded(10, y, keep), 0
        )  # between the ring and one stray jammed aircraft: not surrounded
        A["alt"] = np.r_[np.full(9, 38000.0), 30000.0, 30000.0]
        self.assertLess(
            SF.surrounded(9, y, keep), 0
        )  # jammed aircraft well above it say nothing about a lower one
        # two aircraft, five rows each: affected rows before and after every row
        o = np.arange(10)
        gs = np.repeat([0, 5], 5)
        ge = np.repeat([4, 9], 5)
        A["ord"] = (o, gs, ge)
        before, after = SF.jammed_before_after(np.array([0, 1, 1, 0, 1, 0, 0, 0, 1, 1], bool))
        self.assertEqual(before.tolist(), [0, 0, 1, 2, 2, 0, 0, 0, 0, 1])
        self.assertEqual(after.tolist(), [3, 2, 1, 1, 0, 2, 2, 2, 1, 0])
        A.clear()

    def test_transitions_are_off_by_default(self):
        out = self.run_fit("horizon", (54.0, 4.0))
        self.assertNotIn("transitions", out)
        self.assertNotIn("transitions", out["config"])

    def test_elevated_source_needs_a_source_height(self):
        out = self.run_fit(
            "horizon", (54.0, 4.0), extra=["--source-heights", "0", "3000", "10000"], src_h=10000.0
        )
        b = out["best"]
        self.assertLess(nm(54.0, 4.0, b["lat"], b["lon"]), 9)
        self.assertEqual(b["source_height_ft"], 10000)


@unittest.skipIf(np is None, "numpy not installed")
class TerrainTests(unittest.TestCase):
    def test_ridge_blocks_low_aircraft_behind_it(self):
        T = load("terrain")
        Z = np.zeros((600, 800), np.float32)
        step = 0.01
        Z[:, 470:476] = 2000.0  # a 2,000 m ridge about 50 km east of the source
        dem = {"lat0": 30.0, "lon0": -110.0, "step": step, "Z": Z}
        glat, glon = np.array([33.0]), np.array([-106.0])
        z0 = np.array([10.0])
        psi = T.horizon_tables(dem, glat, glon, z0)
        lat = np.array([33.0, 33.0, 33.0])
        lon = np.array([-104.4, -104.4, -107.6])
        alt = np.array([3000.0, 11000.0, 3000.0])  # east low, east high, west low
        vis = T.visible(psi, glat, glon, z0, lat, lon, alt)[0]
        self.assertFalse(vis[0])
        self.assertTrue(vis[1])
        self.assertTrue(vis[2])

    def test_flat_sea_gives_the_radio_horizon(self):
        T = load("terrain")
        dem = {"lat0": 30.0, "lon0": -110.0, "step": 0.01, "Z": np.zeros((600, 800), np.float32)}
        glat, glon, z0 = np.array([33.0]), np.array([-106.0]), np.array([0.0])
        psi = T.horizon_tables(dem, glat, glon, z0)
        H = K * math.sqrt(35000) / 60  # degrees of latitude to the horizon of an aircraft at 35,000 ft
        vis = T.visible(
            psi,
            glat,
            glon,
            z0,
            np.array([33.0 + 0.93 * H, 33.0 + 1.07 * H]),
            np.array([-106.0, -106.0]),
            np.array([35000 / 3.28084] * 2),
        )[0]
        self.assertTrue(vis[0])
        self.assertFalse(vis[1])

    def test_soft_horizon_fraction_matches_the_radio_horizon_over_sea(self):
        T = load("terrain")
        dem = {"lat0": 30.0, "lon0": -110.0, "step": 0.01, "Z": np.zeros((600, 800), np.float32)}
        for z0m in (10.0, 300.0):
            glat, glon, z0 = np.array([33.0]), np.array([-108.0]), np.array([z0m])
            psi, at = T.horizon_tables(dem, glat, glon, z0, with_range=True)
            D = K * (math.sqrt(10000) + math.sqrt(z0m * 3.28084))
            want = np.array([0.8, 0.9, 0.96, 1.0, 1.04, 1.08])
            lon = -108.0 + want * D / (60 * math.cos(math.radians(33.0)))
            u = T.horizon_fraction(
                psi, at, glat, glon, z0, np.full(len(want), 33.0), lon, np.full(len(want), 10000 / 3.28084)
            )[0]
            self.assertLess(float(np.abs(u - want).max()), 0.01)

    def test_soft_horizon_fraction_behind_a_ridge(self):
        T = load("terrain")
        Z = np.zeros((600, 800), np.float32)
        Z[:, 470:476] = 2000.0  # the same ridge, 65 km east of the source
        dem = {"lat0": 30.0, "lon0": -110.0, "step": 0.01, "Z": Z}
        glat, glon, z0 = np.array([33.0]), np.array([-106.0]), np.array([10.0])
        lat = np.full(4, 33.0)
        lon = np.array([-104.4, -104.4, -104.4, -107.6])
        alt = np.array([3000.0, 5000.0, 11000.0, 3000.0])  # east: low, middle, high; west: low
        psi, at = T.horizon_tables(dem, glat, glon, z0, with_range=True)
        u = T.horizon_fraction(psi, at, glat, glon, z0, lat, lon, alt)[0]
        self.assertGreater(u[0], u[1])
        self.assertGreater(u[1], 1.0)  # deeper in the shadow is further past the horizon
        self.assertLess(u[2], 1.0)
        self.assertLess(u[3], 1.0)  # above the ridge, and on the open side: in view
        self.assertAlmostEqual(float(at[0, 18, -1]), 65.0, delta=4.0)  # due east, the ridge sets the horizon
        psi, at = T.horizon_tables(
            dem, glat, glon, z0, near_km=70.0, with_range=True
        )  # the ridge counts as near ground: left out
        self.assertLess(float(T.horizon_fraction(psi, at, glat, glon, z0, lat, lon, alt)[0][0]), 1.0)


if __name__ == "__main__":
    unittest.main()
