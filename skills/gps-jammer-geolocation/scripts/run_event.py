# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy", "matplotlib", "pillow", "pyshp", "shapely"]
# ///
"""Locate one event end to end: label, measure position error, fit, calibrate, summarise.

1. label_snapshots.py: one file for the whole event (--mode burst for jamming that switches on inside the window,
   --mode continuous with --ok-set for jamming that is already on).
2. position_holdout.py on the same snapshots: how well jammed aircraft are placed, for the simulations.
3. source_fit.py calibrate: best fit over the whole model family and a simulated 95% region; then the same fit with no
   weakly jammed sector (source_fit.py profile --no-shadow), to show whether the position depends on that choice.
   Then the fit again with entries and exits scored (source_fit.py profile --transitions both), as a check on the position
   that uses different evidence. Pass --fit-args "--transitions both" to calibrate with them instead.
4. Summary: best fit, its model (horizon-limited or power-limited, reach, edge, sector, implied power), the region
   (extent, area, cells on land if --land is given, whether it touches the grid edge), each --point's deficit and
   whether it is inside, and how the labels were made (measure, eligible aircraft, censoring, position sources,
   recovery lag).

usage: uv run run_event.py --id ID --root SNAPROOT --date YYYY-MM-DD --start HHMMSS --end HHMMSS --bbox S N W E --grid S N W E
         [--mode burst|continuous] [--ok-set ok.json] [--measure nacp|nic|any] [--point name:lat:lon ...]
         [--terrain dem.npz | --source-heights FT ...] [--classes] [--land ne_10m_admin_0_map_units.shp]
         [--reps 300 200] [--point-reps 0] [--workers 8] [--out DIR] [--skip-label] [--fit-args "..."]
Writes DIR/data/ID.json, DIR/fit/ID_holdout.json, DIR/fit/ID_calib.json, DIR/fit/ID_nosector_profile.json, DIR/fit/ID_entryexit_profile.json,
DIR/fit/ID_region.geojson,
DIR/fit/ID_summary.json
and a log in DIR/fit/ID.log.
"""

import hashlib
from pathlib import Path
import label_snapshots
import argparse
import json
from event_summary import summarize
import os
import shlex
import subprocess
import sys

H = os.path.dirname(os.path.abspath(__file__))


def run(cmd, log, cwd):
    with open(log, "a") as fo:
        fo.write("$ " + " ".join(cmd) + "\n")
        fo.flush()
        r = subprocess.run(cmd, stdout=fo, stderr=subprocess.STDOUT, cwd=cwd)
    if r.returncode:
        sys.exit(f"failed: {' '.join(cmd)} (see {log})")


def label_signature(args, root):
    """Identify inputs shared by labelling and holdout, including the snapshot inventory."""
    t0, t1 = (label_snapshots.hhmmss(args.date, t) for t in (args.start, args.end))
    if t1 <= t0:
        t1 += 86400
    digest = hashlib.sha256()
    for filename in label_snapshots.snapshot_files(root, t0 - 720, t1 + 600):
        stat = os.stat(filename)
        digest.update(json.dumps([filename, stat.st_size, stat.st_mtime_ns]).encode())
    for script in ("label_snapshots.py", "position_holdout.py"):
        digest.update(Path(H, script).read_bytes())
    if args.ok_set:
        digest.update(Path(args.ok_set).read_bytes())
    return {
        **{key: getattr(args, key) for key in ("date", "start", "end", "bbox", "measure", "mode", "every")},
        "root": root,
        "inputs": digest.hexdigest(),
        "ok_set": bool(args.ok_set),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for k in ("id", "root", "date", "start", "end"):
        ap.add_argument("--" + k, required=True)
    ap.add_argument("--bbox", nargs=4, required=True)
    ap.add_argument("--grid", nargs=4, required=True)
    ap.add_argument("--mode", choices=["burst", "continuous"], default="burst")
    ap.add_argument("--ok-set")
    ap.add_argument("--measure", default="nacp")
    ap.add_argument("--every", default="1")
    ap.add_argument("--point", action="append", default=[])
    ap.add_argument("--terrain")
    ap.add_argument("--source-heights", nargs="+")
    ap.add_argument("--classes", action="store_true")
    ap.add_argument("--land")
    ap.add_argument("--reps", nargs=2, default=["300", "200"])
    ap.add_argument("--point-reps", default="0")
    ap.add_argument("--workers", default="8")
    ap.add_argument("--out", default=".")
    ap.add_argument("--skip-label", action="store_true")
    ap.add_argument("--fit-args", default="", help="extra arguments for source_fit.py")
    a = ap.parse_args()
    O = os.path.abspath(a.out)
    os.makedirs(f"{O}/data", exist_ok=True)
    os.makedirs(f"{O}/fit", exist_ok=True)
    root = os.path.abspath(os.path.expanduser(a.root))
    log = f"{O}/fit/{a.id}.log"
    py = lambda s: os.path.join(H, s)
    data = f"data/{a.id}.json"
    stamp = Path(O, "fit", f"{a.id}_inputs.json")
    signature = label_signature(a, root)
    if not (
        a.skip_label
        and stamp.exists()
        and json.loads(stamp.read_text()) == signature
        and Path(O, data).is_file()
        and Path(O, "fit", f"{a.id}_holdout.json").is_file()
    ):
        stamp.unlink(missing_ok=True)
        run(
            [
                sys.executable,
                py("label_snapshots.py"),
                "--root",
                root,
                "--date",
                a.date,
                "--id",
                a.id,
                "--start",
                a.start,
                "--end",
                a.end,
                "--bbox",
                *a.bbox,
                "--measure",
                a.measure,
                "--mode",
                a.mode,
                "--every",
                a.every,
                "--workers",
                a.workers,
                "--out",
                "data",
            ]
            + (["--ok-set", os.path.abspath(a.ok_set)] if a.ok_set else []),
            log,
            O,
        )
        run(
            [
                sys.executable,
                py("position_holdout.py"),
                "--root",
                root,
                "--date",
                a.date,
                "--start",
                a.start,
                "--end",
                a.end,
                "--bbox",
                *a.bbox,
                "--measure",
                a.measure,
                "--every",
                a.every,
                "--workers",
                a.workers,
                "--out",
                f"fit/{a.id}_holdout.json",
            ],
            log,
            O,
        )
        stamp.write_text(json.dumps(signature, indent=2))
    cmd = (
        [
            sys.executable,
            py("source_fit.py"),
            "calibrate",
            data,
            "--grid",
            *a.grid,
            "--out",
            f"fit/{a.id}",
            "--holdout",
            f"fit/{a.id}_holdout.json",
            "--reps",
            *a.reps,
            "--point-reps",
            a.point_reps,
            "--workers",
            a.workers,
        ]
        + [f"--point={p}" for p in a.point]
        + shlex.split(a.fit_args)
    )
    if a.terrain:
        cmd += ["--terrain", os.path.abspath(a.terrain)]
    if a.source_heights:
        cmd += ["--source-heights", *a.source_heights]
    if a.classes:
        cmd.append("--classes")
    run(cmd, log, O)
    # the same fit with no weakly jammed sector: a jammer further off with a directional pattern and a nearer one that radiates
    # evenly can fit almost equally well, and the simulated region does not cover that choice
    run(
        [
            sys.executable,
            py("source_fit.py"),
            "profile",
            data,
            "--grid",
            *a.grid,
            "--out",
            f"fit/{a.id}_nosector",
            "--no-shadow",
        ]
        + cmd[cmd.index("--workers") + 2 :],
        log,
        O,
    )
    with open(f"{O}/fit/{a.id}_calib.json") as fh:
        c = json.load(fh)
    # and with entries and exits scored: the moments aircraft lost or regained GPS place the edge without using the jammed
    # shares or the sector. In the November 2026 tests this moved three of fourteen fits and tightened none usefully.
    tr_in_calib = (
        c["config"].get("transitions", "none") != "none"
    )  # what the calibration actually used, however it was asked for
    if not tr_in_calib and not a.terrain:
        run(
            [
                sys.executable,
                py("source_fit.py"),
                "profile",
                data,
                "--grid",
                *a.grid,
                "--out",
                f"fit/{a.id}_entryexit",
            ]
            + cmd[cmd.index("--workers") + 2 :]
            + ["--transitions", "both"],
            log,
            O,
        )
    summ = summarize(a, O, data, c, tr_in_calib)
    with open(f"{O}/fit/{a.id}_summary.json", "w") as fh:
        json.dump(summ, fh, indent=1)
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
