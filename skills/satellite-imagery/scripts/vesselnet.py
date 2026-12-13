#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["requests", "pillow"]
# ///
"""Ai2's trained vessel detectors (the Skylight models in allenai/rslearn_projects) on whole
Sentinel-2 tiles and Sentinel-1 scenes, with predicted length, width, type, speed and heading.

  vesselnet.py setup                                    # one-off: clone, venv, weights (~6 GB, 10-20 min)
  vesselnet.py s2 ITEM [ITEM ...] [--min-length M] [--out DIR]
  vesselnet.py s1 ITEM [--historical ITEM] [--threshold 0.7] [--min-length M] [--out DIR]
  vesselnet.py sheet DIR [DIR ...] [--min-length M] [--top 24] [--sheet PNG]

S2 ITEM is an Earth Search L2A id from `s2tool.py scenes` (S2C_T31UCA_20261022T111153_L2A) or an
L1C product id (S2C_MSIL1C_20261022T111111_N0513_R137_T31UCA_20261022T114055); the model reads
L1C from Google's public Sentinel-2 bucket. S1 ITEM is a GRD id from `s1tool.py scenes`; the
target and one historical scene (same relative orbit, ~60 days earlier, picked automatically) are
downloaded as VV/VH GRD from Microsoft Planetary Computer (~1.6 GB per scene, cached).

The models live in $VESSELNET_HOME (default ~/.cache/vesselnet): rslearn_projects pinned to
RSLP_COMMIT, its own Python 3.12 venv (torch etc.), and the four public checkpoints. Runs use CUDA
or Apple MPS when present. On a Mac (M3 Pro) a Sentinel-2 tile takes ~3.5 min and a Sentinel-1
scene ~25 min. Three things in the upstream pipeline break on macOS and are patched at run time:
fork-safety crashes in worker processes, a hang in the 32-process window pool, and Lightning's
DDP strategy, which MPS does not support.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.parse
from datetime import datetime, timedelta

import requests

HOME = os.environ.get("VESSELNET_HOME") or os.path.join(os.path.expanduser("~"), ".cache", "vesselnet")
REPO = os.path.join(HOME, "rslearn_projects")
PY = os.path.join(REPO, ".venv", "bin", "python")
S1_CACHE = os.path.join(HOME, "s1")
RSLP_URL = "https://github.com/allenai/rslearn_projects.git"
RSLP_COMMIT = "0bae49abb76d1deee9b6b6ca2a59212611ebc6fe"  # 21 Oct 2026; the checkpoints below match it
GCS = "https://storage.googleapis.com/ai2-rslearn-projects-data/projects/"
# Paths are the ones the pipeline expects under $RSLP_PREFIX/projects/ (see docs/sentinel{1,2}_vessels.md).
WEIGHTS = {
    "sentinel2_vessels/data_20250213_02_all_bands/best.ckpt": "sentinel2_vessels/data_20250213_02_all_bands/checkpoints/best.ckpt",
    "2026_09_17_vessel_attribute_l1_01/sentinel2_l1/best.ckpt": "2026_09_17_vessel_attribute_l1_01/sentinel2_l1/best.ckpt",
    "20260626_num_historical/data_20250521_model_20250530_satlaspretrain_unfreeze4_13_1hist/best.ckpt": "20260626_num_historical/data_20250521_model_20250530_satlaspretrain_unfreeze4_13_1hist/best.ckpt",
    "2026_09_17_vessel_attribute_l1/sentinel1_l1/best.ckpt": "2026_09_17_vessel_attribute_l1/sentinel1_l1/best.ckpt",
}
EARTH_SEARCH = "https://earth-search.aws.element84.com/v1"
PC = "https://planetarycomputer.microsoft.com/api"
HTTP = requests.Session()
HTTP.headers["User-Agent"] = "hexbird-vesselnet/0.1"

# Runs inside the rslearn_projects venv: patch the pipeline for single-process, non-DDP runs, then
# hand over to rslp.main with the remaining arguments.
RUNNER = r"""
import importlib, runpy, sys
import torch
import rslp.utils.rslearn as ru
# import_module, not `import ... as`: each package's __init__ exports a function with the module's name.
p1 = importlib.import_module("rslp.sentinel1_vessels.predict_pipeline")
p2 = importlib.import_module("rslp.sentinel2_vessels.predict_pipeline")
_predict = ru.run_model_predict
def run_model_predict(cfg, ds_path, groups=[], extra_args=[]):
    extra = list(extra_args)
    if not torch.cuda.is_available():
        extra += ["--trainer.strategy", "auto"]   # DDP is not supported on MPS
    return _predict(cfg, ds_path, groups, extra)
for m in (p1, p2):
    m.run_model_predict = run_model_predict
    m.ApplyWindowsArgs = (lambda A: lambda *a, **kw: A(*a, **{**kw, "workers": 0}))(m.ApplyWindowsArgs)
sys.argv = ["rslp.main"] + sys.argv[1:]
runpy.run_module("rslp.main", run_name="__main__")
"""


def die(msg):
    sys.exit(f"vesselnet: {msg}")


def run(cmd, **kw):
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, **kw)


def download(url, path):
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    with HTTP.get(url, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 22):
                f.write(chunk)
    os.replace(tmp, path)
    print(f"  {os.path.getsize(path) / 1e9:.2f} GB  {path}", flush=True)


def cmd_setup(a):
    os.makedirs(HOME, exist_ok=True)
    if not os.path.isdir(os.path.join(REPO, ".git")):
        run(["git", "clone", RSLP_URL, REPO])
    run(["git", "-C", REPO, "fetch", "--quiet", "origin", RSLP_COMMIT])
    run(["git", "-C", REPO, "checkout", "--quiet", RSLP_COMMIT])
    if not os.path.exists(PY):
        run(["uv", "venv", "-p", "3.12", os.path.join(REPO, ".venv")])
    run(
        [
            "uv",
            "pip",
            "install",
            "-p",
            PY,
            "-e",
            REPO,
            "-r",
            os.path.join(REPO, "requirements-extra.txt"),
            "rslearn[extra]",
        ]
    )
    for dst, src in WEIGHTS.items():
        download(GCS + src, os.path.join(REPO, "project_data", "projects", dst))
    print(f"ready: {REPO}")


def need_setup():
    missing = [d for d in WEIGHTS if not os.path.exists(os.path.join(REPO, "project_data", "projects", d))]
    if not os.path.exists(PY) or missing:
        die(f"models not installed in {HOME}; run `vesselnet.py setup` first (~6 GB, 10-20 min)")


def predict(workflow, tasks, extra, scratch, log):
    env = dict(
        os.environ, RSLP_PREFIX=os.path.join(REPO, "project_data"), OBJC_DISABLE_INITIALIZE_FORK_SAFETY="YES"
    )  # macOS: forked workers crash otherwise
    cmd = [
        PY,
        "-c",
        RUNNER,
        workflow,
        "predict",
        "--tasks",
        json.dumps(tasks),
        "--scratch_path",
        scratch + "/",
    ] + extra
    with open(log, "w") as f:
        r = subprocess.run(cmd, cwd=REPO, env=env, stdout=f, stderr=subprocess.STDOUT)
    if r.returncode:
        tail = open(log, errors="replace").read()[-1500:]
        die(f"{workflow} failed (exit {r.returncode}); log {log}:\n{tail}")


# --- scene lookup ------------------------------------------------------------------------------


def s2_l1c_id(item):
    """L2A Earth Search id -> L1C product id (same pass and tile), which the model needs."""
    if "_MSIL1C_" in item:
        return item.removesuffix(".SAFE")
    m = re.match(r"(S2[ABCD])_T(\w{5})_(\d{8})T\d{6}_L2A$", item)
    if not m:
        die(
            f"{item}: expected an Earth Search L2A id like S2C_T31UCA_20261022T111153_L2A or an L1C product id"
        )
    sat, tile, day = m.groups()
    d = datetime.strptime(day, "%Y%m%d")
    body = {
        "collections": ["sentinel-2-l1c"],
        "limit": 10,
        "datetime": f"{d:%Y-%m-%d}T00:00:00Z/{d:%Y-%m-%d}T23:59:59Z",
        "query": {"grid:code": {"eq": f"MGRS-{tile}"}},
    }
    feats = HTTP.post(f"{EARTH_SEARCH}/search", json=body, timeout=60).json().get("features", [])
    for f in feats:
        uri = f["properties"].get("s2:product_uri", "")
        if uri.startswith(sat):
            return uri.removesuffix(".SAFE")
    die(
        f"{item}: no L1C product for {sat} tile {tile} on {d:%Y-%m-%d} on Earth Search yet (L1C usually "
        "appears within ~2 h of the pass)"
    )


def pc_item(item_id):
    r = HTTP.get(f"{PC}/stac/v1/collections/sentinel-1-grd/items/{item_id}", timeout=60)
    if r.status_code == 404:
        die(f"{item_id}: not on Planetary Computer sentinel-1-grd (yet); GRD appears ~4 h after the pass")
    r.raise_for_status()
    return r.json()


def s1_historical(item):
    """Same relative orbit and direction, ~60 days earlier, best footprint overlap (as the model was trained)."""
    p = item["properties"]
    t = datetime.fromisoformat(p["datetime"].replace("Z", "+00:00"))
    body = {
        "collections": ["sentinel-1-grd"],
        "limit": 50,
        "intersects": item["geometry"],
        "datetime": f"{(t - timedelta(days=90)):%Y-%m-%dT%H:%M:%SZ}/{(t - timedelta(days=30)):%Y-%m-%dT%H:%M:%SZ}",
        "query": {
            "sat:relative_orbit": {"eq": p["sat:relative_orbit"]},
            "sat:orbit_state": {"eq": p["sat:orbit_state"]},
            "sar:instrument_mode": {"eq": "IW"},
        },
    }
    feats = HTTP.post(f"{PC}/stac/v1/search", json=body, timeout=60).json().get("features", [])
    if not feats:
        die(
            f"no historical scene for {item['id']} (relative orbit {p['sat:relative_orbit']}) 30-90 days earlier"
        )
    lo = [c[0] for c in item["geometry"]["coordinates"][0]]
    la = [c[1] for c in item["geometry"]["coordinates"][0]]

    def score(f):
        lo2 = [c[0] for c in f["geometry"]["coordinates"][0]]
        la2 = [c[1] for c in f["geometry"]["coordinates"][0]]
        ov = max(0, min(max(lo), max(lo2)) - max(min(lo), min(lo2))) * max(
            0, min(max(la), max(la2)) - max(min(la), min(la2))
        )
        dt = abs((t - datetime.fromisoformat(f["properties"]["datetime"].replace("Z", "+00:00"))).days - 60)
        return (-round(ov, 2), dt)

    return sorted(feats, key=score)[0]


def s1_files(item):
    out = {}
    for pol in ("vv", "vh"):
        path = os.path.join(S1_CACHE, f"{item['id']}_{pol}.tif")
        if not os.path.exists(path):
            href = item["assets"][pol]["href"]
            signed = HTTP.get(
                f"{PC}/sas/v1/sign?href=" + urllib.parse.quote(href, safe=""), timeout=60
            ).json()["href"]
            download(signed, path)
        out[pol] = path
    return out


# --- output ------------------------------------------------------------------------------------


def load(dirs):
    rows, seen = [], set()
    for d in dirs:
        gj = os.path.join(d, "out.geojson")
        if not os.path.exists(gj):
            continue
        with open(gj) as source:
            features = json.load(source)["features"]
        for f in features:
            p = f["properties"]
            a = p.get("attributes") or {}
            lon, lat = f["geometry"]["coordinates"]
            key = (round(lat, 3), round(lon, 3))  # overlapping S2 tiles report the same ship twice
            if key in seen:
                continue
            seen.add(key)
            crop = p.get("crop_fname") or (p.get("crop_fnames") or {}).get("vh")
            rows.append(
                dict(
                    lat=lat,
                    lon=lon,
                    score=p.get("score", 0),
                    crop=crop,
                    scene=p.get("scene_id"),
                    length=a.get("length", 0),
                    width=a.get("width", 0),
                    type=a.get("vessel_type", ""),
                    speed=a.get("speed", 0),
                    heading=(a.get("heading") or 0) % 360,
                )
            )
    return sorted(rows, key=lambda r: -r["length"])


def table(rows, min_length, top):
    shown = [r for r in rows if r["length"] >= min_length][:top]
    print(f"{len(rows)} detections; {len(shown)} shown (length >= {min_length:g} m, longest first)")
    print(
        f"{'length':>6} {'width':>5}  {'type':<11} {'score':>5} {'kt':>4} {'hdg':>4}  {'lat':>9} {'lon':>10}"
    )
    for r in shown:
        print(
            f"{r['length']:6.0f} {r['width']:5.0f}  {r['type']:<11} {r['score']:5.2f} {r['speed']:4.0f} "
            f"{r['heading']:4.0f}  {r['lat']:9.4f} {r['lon']:10.4f}"
        )


def sheet(rows, title, out, min_length=0, top=24, cols=6, size=200):
    from PIL import Image, ImageDraw, ImageFont

    rows = [
        r
        for r in rows
        if r["length"] >= min_length and r["crop"] and os.path.exists(os.path.join(REPO, r["crop"]))
    ][:top]
    if not rows:
        return None
    font = ImageFont.load_default(size=13)
    cell_h = size + 52
    img = Image.new("RGB", (cols * (size + 6) + 6, ((len(rows) + cols - 1) // cols) * cell_h + 34), "white")
    d = ImageDraw.Draw(img)
    d.text((8, 8), title, fill="black", font=ImageFont.load_default(size=16))
    for k, r in enumerate(rows):
        x, y = 6 + (k % cols) * (size + 6), 34 + (k // cols) * cell_h
        img.paste(
            Image.open(os.path.join(REPO, r["crop"])).convert("RGB").resize((size, size), Image.NEAREST),
            (x, y),
        )
        d.text(
            (x, y + size + 3), f"{r['length']:.0f}x{r['width']:.0f} m  {r['type']}", fill="black", font=font
        )
        d.text(
            (x, y + size + 18),
            f"score {r['score']:.2f}  {r['speed']:.0f} kt  hdg {r['heading']:.0f}",
            fill="black",
            font=font,
        )
        d.text((x, y + size + 33), f"{r['lat']:.4f}, {r['lon']:.4f}", fill="#555", font=font)
    img.save(out)
    return out


def report(dirs, title, a):
    rows = load(dirs)
    table(rows, a.min_length, a.top)
    out = a.sheet or os.path.join(dirs[0], "sheet.png")
    if sheet(rows, title, out, a.min_length, a.top):
        print(f"wrote {out}")


# --- commands ----------------------------------------------------------------------------------


def outdir(a, name):
    d = os.path.abspath(os.path.join(a.out or "vesselnet_out", name))
    os.makedirs(os.path.join(d, "crops"), exist_ok=True)
    return d


def cmd_s2(a):
    need_setup()
    dirs = []
    for item in a.items:
        scene = s2_l1c_id(item)
        d = outdir(a, scene)
        print(f"{item} -> {scene}", flush=True)
        predict(
            "sentinel2_vessels",
            [{"scene_id": scene, "geojson_path": f"{d}/out.geojson", "crop_path": f"{d}/crops/"}],
            [],
            os.path.join(d, "scratch"),
            os.path.join(d, "log.txt"),
        )
        subprocess.run(["rm", "-rf", os.path.join(d, "scratch")])  # ~2 GB of band rasters per tile
        dirs.append(d)
    report(dirs, f"Ai2 Sentinel-2 vessel detector: {', '.join(a.items)}", a)


def cmd_s1(a):
    need_setup()
    item = pc_item(a.item)
    hist = pc_item(a.historical) if a.historical else s1_historical(item)
    print(f"target {item['id']}\nhistorical {hist['id']} ({hist['properties']['datetime'][:10]})", flush=True)
    img, h = s1_files(item), s1_files(hist)
    d = outdir(a, a.item)
    predict(
        "sentinel1_vessels",
        [{"image": img, "historical1": h, "geojson_path": f"{d}/out.geojson", "crop_path": f"{d}/crops/"}],
        ["--score_threshold", str(a.threshold)],
        os.path.join(d, "scratch"),
        os.path.join(d, "log.txt"),
    )
    subprocess.run(["rm", "-rf", os.path.join(d, "scratch")])
    report([d], f"Ai2 Sentinel-1 vessel detector (VH crops): {a.item}", a)


def cmd_sheet(a):
    report(a.dirs, a.title or "Ai2 vessel detections", a)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup")
    s.set_defaults(fn=cmd_setup)

    def common(s):
        s.add_argument(
            "--min-length", type=float, default=0, help="only list/plot detections at least this long (m)"
        )
        s.add_argument("--top", type=int, default=24, help="list/plot at most this many, longest first")
        s.add_argument("--sheet", help="contact sheet PNG (default DIR/sheet.png)")

    s = sub.add_parser("s2")
    s.add_argument("items", nargs="+")
    s.add_argument("--out")
    common(s)
    s.set_defaults(fn=cmd_s2)
    s = sub.add_parser("s1")
    s.add_argument("item")
    s.add_argument("--historical")
    s.add_argument("--threshold", type=float, default=0.7, help="detector score threshold (Ai2 default 0.7)")
    s.add_argument("--out")
    common(s)
    s.set_defaults(fn=cmd_s1)
    s = sub.add_parser("sheet")
    s.add_argument("dirs", nargs="+")
    s.add_argument("--title")
    common(s)
    s.set_defaults(fn=cmd_sheet)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
