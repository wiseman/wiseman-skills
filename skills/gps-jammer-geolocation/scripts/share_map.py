# /// script
# requires-python = ">=3.11"
# ///
"""A model-free look at an event: the share of aircraft affected in each cell of a coarse map, and where aircraft lost
and regained GPS. Run it before trusting a fit: the fitted position should sit where the map says the footprint is, and
if it does not, find out why (a directional jammer, terrain, a hole in the traffic, a second source).

usage: uv run share_map.py data/ID.json [--cell 1.0 1.5] [--min-alt 25000] [--t0 HHMMSS] [--t1 HHMMSS] [--point name:lat:lon ...]
Prints the percentage affected with the number of rows in brackets (every 4th instant with any affected aircraft, leaving out
the time after a detected switch-off, or --t0/--t1), then entries and exits away from switch-on and switch-off by direction of flight with
their median distance from each --point.
"""

import argparse
import collections
import json
import math


def nm(a, b, c, e):
    p1, p2 = math.radians(a), math.radians(c)
    dl = math.radians(e - b)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 3440.065 * math.asin(math.sqrt(min(1, h)))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("data")
    ap.add_argument("--cell", nargs=2, type=float, default=[1.0, 1.5], metavar=("DLAT", "DLON"))
    ap.add_argument("--min-alt", type=float, default=25000)
    ap.add_argument("--t0")
    ap.add_argument("--t1")
    ap.add_argument("--point", action="append", default=[])
    a = ap.parse_args()
    with open(a.data) as fh:
        d = json.load(fh)
    sw = d.get("switches") or {}
    on, off = sorted(sw.get("on", [])), sorted(sw.get("off", []))
    gaps = [(x, next((y for y in on if y > x), math.inf)) for x in off]
    spans = [(-math.inf, math.inf)]
    use = lambda i: (
        ((not a.t0 or i["ts"] >= a.t0) and (not a.t1 or i["ts"] <= a.t1))
        if (a.t0 or a.t1)
        else (i["affected"] > 0 and not any(x < i["now"] < y for x, y in gaps))
    )
    ins = [i for i in d["instants"] if use(i)]
    dla, dlo = a.cell
    grid = collections.defaultdict(lambda: [0, 0])
    for i in ins[::4]:
        for r in i["rows"]:
            if r["alt"] >= a.min_alt and not r.get("lag"):
                k = (math.floor(r["lat"] / dla) * dla, math.floor(r["lon"] / dlo) * dlo)
                grid[k][0] += r["y"]
                grid[k][1] += 1
    if not grid:
        raise SystemExit("no rows")
    lons = sorted({k[1] for k in grid})
    print(
        f"{d.get('burst')}: {ins[0]['ts']}-{ins[-1]['ts']}Z, aircraft above {a.min_alt:.0f} ft; % affected (rows); cells are {dla} x {dlo} deg, labelled by their south-west corner"
    )
    print("  lat\\lon " + " ".join(f"{lo:>9.1f}" for lo in lons))
    for la in sorted({k[0] for k in grid}, reverse=True):
        print(
            f"{la:>8.1f}  "
            + " ".join(
                (
                    f"{100 * grid[(la, lo)][0] // grid[(la, lo)][1]:>3}({grid[(la, lo)][1]:>4})"
                    if (la, lo) in grid
                    else " " * 9
                )
                for lo in lons
            )
        )
    pts = [(p.rsplit(":", 2)[0], float(p.rsplit(":", 2)[1]), float(p.rsplit(":", 2)[2])) for p in a.point]
    T = [
        t
        for t in d.get("transitions", [])
        if not t["near_on"]
        and not t["near_off"]
        and t["alt"] >= a.min_alt
        and t.get("track") is not None
        and any(x <= t["t"] <= y + 600 for x, y in spans)
    ]
    print(
        "entries (last healthy position before losing GPS) and exits (first healthy position after), away from switch-on and switch-off:"
    )
    for kind in ("entry", "exit"):
        for name, lo, hi in (
            ("northbound", 315, 45),
            ("eastbound", 45, 135),
            ("southbound", 135, 225),
            ("westbound", 225, 315),
        ):
            v = [
                t
                for t in T
                if t["kind"] == kind
                and ((lo <= t["track"] < hi) if lo < hi else (t["track"] >= lo or t["track"] < hi))
            ]
            if len(v) < 3:
                continue
            med = lambda xs: sorted(xs)[len(xs) // 2]
            extra = "  ".join(
                f"{n}: {med([nm(la, lo2, t['lat'], t['lon']) for t in v]):.0f} NM" for n, la, lo2 in pts
            )
            print(
                f"  {kind:5} {name:10} n={len(v):3d}  median position {med([t['lat'] for t in v]):.2f}, {med([t['lon'] for t in v]):.2f}  median distance from {extra}"
            )
