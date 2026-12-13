#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "scipy", "pyproj", "rasterio", "requests", "matplotlib", "torch"]
# ///
"""Find aircraft in flight anywhere in a Sentinel-2 tile, without ADS-B, with the flying-airplane
detector of Segundo et al. (2021, "Measuring economic activity from space", MIT licence;
github.com/maups/covid19-custom-script-contest, model flying41).

  flying41.py ITEM [ITEM ...] [--min-score 0.5] [--top 40] [--out DIR]

ITEM is an Earth Search L2A id from `s2tool.py scenes` (S2B_T30UYA_20261004T110511_L2A). The model
reads the L1C true-colour bands (B04, B03, B02), downloaded from Google's public Sentinel-2 bucket
(~100 MB each, cached). Writes DIR/<ITEM>/detections.json and sheet.png (the tile with numbered
detections, and a 640 m true-colour chip of each), and prints a table with each detection's
position, score and imaging time (s2tool's per-pixel model, +-2.4 s). Identify a detection with
`s2tool.py identify ITEM LAT LON --radius-km 3`.

Weights (1.1 MB) and bands are cached in $FLYING41_CACHE (default ~/.cache/flying41). Runs on CUDA
or Apple MPS when present; a tile takes ~1-2 min plus the download.
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone

import numpy as np
import rasterio
import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import s2tool  # noqa: E402

CACHE = os.environ.get("FLYING41_CACHE") or os.path.join(os.path.expanduser("~"), ".cache", "flying41")
WEIGHTS_URL = (
    "https://raw.githubusercontent.com/maups/covid19-custom-script-contest/"
    "5bcda76785261c6c2bd870e27c0178d702e438e8/models/flying41.pytorch"
)
WEIGHTS_SHA256 = "ecce3fcad7f8a59d47243d675dc254a74c2884a4d1b1c793d6d86678020f0816"
GCS_LIST = "https://storage.googleapis.com/storage/v1/b/gcp-public-data-sentinel-2/o"
GCS = "https://storage.googleapis.com/gcp-public-data-sentinel-2/"
BLOCK, RADIUS = 512, 25  # inference tile and the model's receptive-field radius (px)
CHIP = 32  # chip half-size in 10 m pixels (640 m chips)


def die(msg):
    sys.exit(f"flying41: {msg}")


def fetch(url, path):
    if os.path.exists(path):
        return path
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with requests.get(url, stream=True, timeout=60) as r, open(path + ".part", "wb") as f:
        r.raise_for_status()
        for chunk in r.iter_content(1 << 22):
            f.write(chunk)
    os.replace(path + ".part", path)
    return path


def load_model(dev):
    import torch
    from flying41_model import FCN

    p = fetch(WEIGHTS_URL, os.path.join(CACHE, "flying41.pytorch"))
    import hashlib

    if hashlib.sha256(open(p, "rb").read()).hexdigest() != WEIGHTS_SHA256:
        os.remove(p)
        die("downloaded weights have the wrong checksum; removed them, try again")
    net = FCN()
    net.load_state_dict(torch.load(p, map_location="cpu"))
    return net.eval().to(dev)


def l1c_bands(scene):
    """Download B04/B03/B02 of the L1C product for this L2A scene (same satellite, tile, pass)."""
    m = re.match(r"(S2[ABCD])_T(\w{5})_(\d{8})T\d{6}_L2A$", scene.item_id)
    if not m:
        die(f"{scene.item_id}: expected an Earth Search L2A id like S2B_T30UYA_20261004T110511_L2A")
    sat, tile, day = m.groups()
    body = {
        "collections": ["sentinel-2-l1c"],
        "limit": 10,
        "datetime": f"{day[:4]}-{day[4:6]}-{day[6:]}T00:00:00Z/{day[:4]}-{day[4:6]}-{day[6:]}T23:59:59Z",
        "query": {"grid:code": {"eq": f"MGRS-{tile}"}},
    }
    feats = [
        f
        for f in requests.post(f"{s2tool.EARTH_SEARCH}/search", json=body, timeout=60)
        .json()
        .get("features", [])
        if f["properties"].get("s2:product_uri", "").startswith(sat)
    ]
    if not feats:
        die(
            f"{scene.item_id}: no L1C product on Earth Search yet (L1C usually appears within ~2 h of the pass)"
        )
    t = lambda f: abs(
        datetime.fromisoformat(f["properties"]["datetime"].replace("Z", "+00:00")).timestamp() - scene.sensing
    )
    safe = min(feats, key=t)["properties"]["s2:product_uri"]
    prefix = f"tiles/{tile[:2]}/{tile[2]}/{tile[3:]}/{safe}/GRANULE/"
    names = [
        o["name"]
        for o in requests.get(GCS_LIST, params={"prefix": prefix, "maxResults": 1000}, timeout=60)
        .json()
        .get("items", [])
    ]
    paths = {}
    for b in ("B04", "B03", "B02"):
        name = [n for n in names if n.endswith(f"_{b}.jp2") and "/IMG_DATA/" in n]
        if not name:
            die(f"{safe}: band {b} not in Google's Sentinel-2 bucket yet")
        print(f"  {b} ...", flush=True)
        paths[b] = fetch(GCS + name[0], os.path.join(CACHE, "l1c", os.path.basename(name[0])))
    baseline = float(re.search(r"_N(\d{4})_", safe).group(1)) / 100
    return safe, paths, baseline


def rgb_image(paths, baseline):
    """Model input: L1C reflectance x 2.5, clipped to 0-1 (processing baseline 04.00+ adds 1000 DN)."""
    ims = []
    for b in ("B04", "B03", "B02"):
        with rasterio.open(paths[b]) as r:
            a = r.read(1).astype(np.float32)
            transform = r.transform
        if baseline >= 4.0:
            a = np.where(a > 0, a - 1000, 0)
        ims.append(np.clip(a / 10000 * 2.5, 0, 1))
    return np.stack(ims, -1), transform


def detect(net, img, dev, min_score):
    import torch

    mask = np.zeros(img.shape[:2], np.float32)
    with torch.no_grad():
        for y in range(0, img.shape[0] - 2 * RADIUS, BLOCK - 2 * RADIUS):
            for x in range(0, img.shape[1] - 2 * RADIUS, BLOCK - 2 * RADIUS):
                crop = img[y : y + BLOCK, x : x + BLOCK]
                if not crop.any():
                    continue
                m = (
                    net(torch.from_numpy(crop.transpose(2, 0, 1).copy()).unsqueeze(0).to(dev))[0, 0]
                    .cpu()
                    .numpy()
                )
                mask[y + RADIUS : y + RADIUS + m.shape[0], x + RADIUS : x + RADIUS + m.shape[1]] = m
    # local maxima in a 51 px window; only the few pixels above the threshold need checking
    peaks = []
    for r, c in zip(*np.nonzero(mask > min_score)):
        if mask[r, c] >= mask[max(r - 25, 0) : r + 26, max(c - 25, 0) : c + 26].max():
            peaks.append((int(r), int(c), float(mask[r, c])))
    return peaks


def sheet(scene, img, dets, path, top):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    show = dets[:top]
    ncol = 8
    nrow = max(1, (len(show) + ncol - 1) // ncol)
    fig = plt.figure(figsize=(16, 9.5 + 2.3 * nrow), facecolor="white")
    mh = 9.5 / (9.5 + 2.3 * nrow)
    ax = fig.add_axes([0.25, 1 - mh + 0.01, 0.5, mh - 0.05])
    k = 10  # 100 m overview
    ax.imshow(np.clip(img[::k, ::k] * 1.3, 0, 1), interpolation="nearest")
    for i, d in enumerate(show, 1):
        ax.plot(d["col"] / k, d["row"] / k, "o", ms=12, mfc="#d6336c", mec="white", mew=1)
        ax.text(
            d["col"] / k,
            d["row"] / k,
            str(i),
            fontsize=7,
            ha="center",
            va="center",
            color="white",
            weight="bold",
        )
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_title(f"{scene.item_id}: {len(dets)} aircraft detections (flying41)", fontsize=12, loc="left")
    cw, ch = 0.94 / ncol, (1 - mh) / nrow
    for i, d in enumerate(show):
        r, c = divmod(i, ncol)
        a = fig.add_axes([0.03 + c * cw + 0.004, (1 - mh) - (r + 1) * ch + 0.25 * ch, cw - 0.008, ch * 0.62])
        y0, x0 = d["row"] - CHIP, d["col"] - CHIP
        chip = np.zeros((2 * CHIP, 2 * CHIP, 3), np.float32)
        ys, xs = (
            slice(max(y0, 0), min(y0 + 2 * CHIP, img.shape[0])),
            slice(max(x0, 0), min(x0 + 2 * CHIP, img.shape[1])),
        )
        chip[ys.start - y0 : ys.stop - y0, xs.start - x0 : xs.stop - x0] = img[ys, xs]
        a.imshow(chip, interpolation="nearest")
        a.set_xticks([])
        a.set_yticks([])
        a.set_title(f"#{i + 1}  {d['time'][11:19]}Z  {d['score']:.2f}", fontsize=9, loc="left", pad=3)
        a.text(
            0,
            -0.04,
            f"{d['lat']:.4f}, {d['lon']:.4f}",
            fontsize=7,
            transform=a.transAxes,
            va="top",
            color="#333",
        )
    fig.text(
        0.03,
        0.004,
        "Chips are 640 m across, L1C true colour. Times are the per-pixel imaging time (+-2.4 s). "
        "Contains modified Copernicus Sentinel data.",
        fontsize=8.5,
        color="#555",
    )
    fig.savefig(path, dpi=100)
    plt.close(fig)


def run(item, net, dev, a):
    print(f"== {item}", flush=True)
    scene = s2tool.Scene(item)
    safe, paths, baseline = l1c_bands(scene)
    img, transform = rgb_image(paths, baseline)
    dets = []
    for r, c, s in detect(net, img, dev, a.min_score):
        x, y = transform * (c + 0.5, r + 0.5)
        lat, lon = scene.latlon(x, y)
        t = datetime.fromtimestamp(scene.model_time(y), timezone.utc)
        dets.append(
            dict(
                lat=round(lat, 5),
                lon=round(lon, 5),
                score=round(s, 3),
                time=t.isoformat(timespec="seconds"),
                x=round(x, 1),
                y=round(y, 1),
                row=r,
                col=c,
            )
        )
    dets.sort(key=lambda d: -d["score"])
    out = os.path.join(a.out, item)
    os.makedirs(out, exist_ok=True)
    json.dump(
        dict(item=item, l1c=safe, min_score=a.min_score, detections=dets),
        open(os.path.join(out, "detections.json"), "w"),
        indent=1,
    )
    sheet(scene, img, dets, os.path.join(out, "sheet.png"), a.top)
    print(f"{len(dets)} detections (score > {a.min_score})")
    print(f"{'#':>3} {'score':>5}  {'imaged (UTC)':19}  {'lat':>9} {'lon':>10}")
    for i, d in enumerate(dets, 1):
        print(f"{i:>3} {d['score']:5.2f}  {d['time'][:19]}  {d['lat']:9.4f} {d['lon']:10.4f}")
    print(f"wrote {out}/detections.json and {out}/sheet.png")


def main():

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("items", nargs="+", metavar="ITEM")
    ap.add_argument("--min-score", type=float, default=0.5, help="peak threshold (default 0.5)")
    ap.add_argument("--top", type=int, default=40, help="chips on the contact sheet (default 40)")
    ap.add_argument("--out", default="flying41_out")
    a = ap.parse_args()
    import torch

    dev = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
    net = load_model(dev)
    for item in a.items:
        run(item, net, dev, a)


if __name__ == "__main__":
    main()
