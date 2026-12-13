# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy"]
# ///
"""Horizon-crossing check: an independent location estimate from aircraft that lost or regained GPS while
climbing or descending through the jammer's edge.

Each genuine crossing puts that aircraft at the jammer's effective reach, u = d / H(h_ac, h_src) ~ u0. For each
candidate source on the full fit's grid (fixed --height), fit log u ~ Normal(mu, s) over the crossings; the
profile log-likelihood is -n log s. Use the result as a CHECK on the snapshot fit (source_fit.py) (does it agree? which of two
peaks does it favour?), not to shrink the calibrated region: see references/method.md.

Crossing selection (all required):
  - a switch in y between runs of >= --k samples each (samples <= 40 s apart), inside [--start, --end]
    (default: the burst's instants minus the first and last 60 s, to leave out switch-on and switch-off)
  - the aircraft was climbing or descending at the switch itself: |rate| >= --min-rate ft/min over the 3 samples
    either side, losing GPS while climbing or regaining it while descending
  - the healthy run spans >= --min-span ft of altitude
  - position = the healthy-side ADS-B sample next to the switch (positions while jammed can be stale or MLAT)

Usage: uv run crossings.py LABELLED.json --fit fullfit_NAME.json [--point "name:lat:lon" ...] [--out FILE]
Prints the crossings, the crossing-only best fit and reach, an aircraft bootstrap of the best point, and
deficits (crossing and snapshot) at the snapshot best, the crossing best and any --point."""

import argparse
import collections
import json
import math
import numpy as np

K = 1.2287


def sec(ts):
    return int(ts[:2]) * 3600 + int(ts[2:4]) * 60 + int(ts[4:])


def dist_nm(glat, glon, lat, lon):
    p1, p2 = np.radians(glat)[:, None], np.radians(lat)[None, :]
    dl = np.radians(lon[None, :] - glon[:, None])
    h = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 2 * 3440.065 * np.arcsin(np.sqrt(np.clip(h, 0, 1)))


def extract(data, k, t0, t1, min_rate, min_span):
    ser = collections.defaultdict(list)
    for ins in data["instants"]:
        for r in ins["rows"]:
            ser[r["hex"]].append((sec(ins["ts"]), r))
    out, n_stable = [], 0
    for hx, s in ser.items():
        s.sort(key=lambda x: x[0])
        runs = []
        for t, r in s:
            if runs and runs[-1]["y"] == r["y"] and t - runs[-1]["pts"][-1][0] <= 40:
                runs[-1]["pts"].append((t, r))
            else:
                runs.append({"y": r["y"], "pts": [(t, r)]})
        for a, b in zip(runs, runs[1:]):
            ta, tb = a["pts"][-1][0], b["pts"][0][0]
            if (
                a["y"] == b["y"]
                or tb - ta > 40
                or not (t0 <= tb <= t1)
                or len(a["pts"]) < k
                or len(b["pts"]) < k
            ):
                continue
            n_stable += 1
            clean = a if a["y"] == 0 else b
            tc, rc = clean["pts"][-1] if clean is a else clean["pts"][0]
            if rc["src"] != "adsb" or not rc["alt"] or rc["alt"] <= 0:
                continue
            alts = [r["alt"] or 0 for _, r in clean["pts"]]
            i = [j for j, (t, _) in enumerate(s) if t == tc][0]
            w = s[max(0, i - 3) : i + 4]
            rate = (w[-1][1]["alt"] - w[0][1]["alt"]) / max((w[-1][0] - w[0][0]) / 60, 1e-6)
            lost = a["y"] == 0
            if (lost and rate < min_rate) or (not lost and rate > -min_rate):
                continue
            if max(alts) - min(alts) < min_span or min(alts) >= rc["alt"] + 1:
                continue
            out.append(
                {
                    "hex": hx,
                    "cs": rc.get("cs", ""),
                    "type": rc.get("type", ""),
                    "ts": tc,
                    "dir": "lost" if lost else "regained",
                    "lat": rc["lat"],
                    "lon": rc["lon"],
                    "alt": rc["alt"],
                    "rate_fpm": round(rate),
                }
            )
    return out, n_stable


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("data")
    ap.add_argument(
        "--fit", required=True, help="source_fit.py calibration or profile JSON (needs a saved `surface`)"
    )
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--min-rate", type=float, default=300)
    ap.add_argument("--min-span", type=float, default=3000)
    ap.add_argument("--height", type=float, default=0.0, help="source height ft (default sea level)")
    ap.add_argument("--boot", type=int, default=500)
    ap.add_argument("--point", action="append", default=[])
    ap.add_argument("--out")
    a = ap.parse_args()
    data = json.load(open(a.data))
    F = json.load(open(a.fit))
    ts = sorted(sec(i["ts"]) for i in data["instants"])
    t0 = sec(a.start) if a.start else ts[0] + 60
    t1 = sec(a.end) if a.end else ts[-1] - 60
    X, n_stable = extract(data, a.k, t0, t1, a.min_rate, a.min_span)
    glat, glon = np.array(F["surface"]["lat"]), np.array(F["surface"]["lon"])
    snap = np.array(F["surface"]["deficit"])
    res = {"n_stable_switches": n_stable, "n_crossings": len(X), "crossings": X}
    if len(X) < 4:
        print(json.dumps(res, indent=1))
        print("too few crossings for a check")
        return
    lat = np.array([o["lat"] for o in X])
    lon = np.array([o["lon"] for o in X])
    alt = np.array([o["alt"] for o in X], float)
    LU = np.log(dist_nm(glat, glon, lat, lon) / (K * (np.sqrt(alt) + math.sqrt(a.height)))[None, :])
    prof = lambda idx: -len(idx) * np.log(LU[:, idx].std(1))
    L = prof(np.arange(len(X)))
    b = int(np.argmax(L))
    rdef = L.max() - L
    hexes = np.array([o["hex"] for o in X])
    ids = np.unique(hexes)
    mem = [np.where(hexes == h)[0] for h in ids]
    rng = np.random.default_rng(1)
    bl = []
    for _ in range(a.boot):
        idx = np.concatenate([mem[j] for j in rng.integers(0, len(ids), len(ids))])
        if len(np.unique(idx)) > 2:
            bl.append(int(np.argmax(prof(idx))))
    bl = np.array(bl)
    sb = F["best"]
    cal = F.get("calibration", {})
    cut = cal.get("cutoff95")
    pts = {"snapshot best": (sb["lat"], sb["lon"]), "crossing best": (glat[b], glon[b])}
    for p in a.point:
        n, la, lo = p.rsplit(":", 2)
        pts[n] = (float(la), float(lo))
    res.update(
        {
            "best": [float(glat[b]), float(glon[b])],
            "reach_u0": round(float(np.exp(LU[b].mean())), 3),
            "reach_spread_pct": round(float(LU[b].std()) * 100, 1),
            "by_direction": {
                d: {
                    "n": int(sum(o["dir"] == d for o in X)),
                    "u0": round(float(np.exp(LU[b][[o["dir"] == d for o in X]].mean())), 3)
                    if any(o["dir"] == d for o in X)
                    else None,
                }
                for d in ("lost", "regained")
            },
            "boot_best_lat_95": [float(np.quantile(glat[bl], 0.025)), float(np.quantile(glat[bl], 0.975))],
            "boot_best_lon_95": [float(np.quantile(glon[bl], 0.025)), float(np.quantile(glon[bl], 0.975))],
            "boot_best_in_fit_region": round(float((snap[bl] <= cut).mean()), 3) if cut is not None else None,
            "points": {},
        }
    )
    for n, (la, lo) in pts.items():
        j = int(np.argmin((glat - la) ** 2 + (glon - lo) ** 2))
        res["points"][n] = {
            "grid": [float(glat[j]), float(glon[j])],
            "crossing_deficit": round(float(rdef[j]), 2),
            "snapshot_deficit": round(float(snap[j]), 2),
            "u0_there": round(float(np.exp(LU[j].mean())), 3),
            "spread_pct_there": round(float(LU[j].std()) * 100, 1),
        }
    for o, u in zip(X, np.exp(LU[b])):
        o["u_at_best"] = round(float(u), 3)
    if a.out:
        json.dump(res, open(a.out, "w"), indent=1)
    for o in X:
        t = o["ts"]
        print(
            f"{o['cs']:9} {o['type']:5} {o['dir']:8} {t // 3600:02d}:{t // 60 % 60:02d}:{t % 60:02d} {o['alt']:>6} ft {o['rate_fpm']:+6} fpm  {o['lat']:.2f},{o['lon']:.2f}  u={o['u_at_best']}"
        )
    print(json.dumps({k: v for k, v in res.items() if k != "crossings"}, indent=1))


if __name__ == "__main__":
    main()
