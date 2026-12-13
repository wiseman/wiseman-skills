# /// script
# requires-python = ">=3.11"
# dependencies = ["requests"]
# ///
"""Per-minute GPS-integrity census over an area from the HEXBIRD archive, and burst detection.

For each UTC day it counts, per minute, aircraft above --min-alt reporting degraded integrity (NACp < 6 or NIC < 5),
among aircraft that reported NACp >= 9 at some point that day (so chronically low-accuracy aircraft do not count).
Missing NACp/NIC values are not counted as degraded (HEXBIRD trace points only include changed fields).

Bursts: minutes where degraded - rolling 121-minute median >= --jump, or >= 4 above the median while at least 15% of
aircraft are degraded (catches quiet night bursts); minutes within 3 minutes are merged. Each burst is labelled with any
schedule windows you pass with --window (for example NOTAM windows).

Token: get one with the HEXBIRD MCP tool issue_http_api_token (valid 60 minutes), write it to a file with owner-only
permissions and pass --token-file. Results are cached per day under --out/census/.

Example
  uv run find_bursts.py --token-file /tmp/hb-token --start 2026-09-01 --end 2026-09-24 \\
      --bbox 30 44 -127 -112 --out data \\
      --window "Point Mugu:2026-09-22:2026-09-24:1830-2029" --window "China Lake:2026-09-20:2026-09-25:0601-1300"
"""

import argparse
import json
import os
import statistics
import datetime as dt
from concurrent.futures import ThreadPoolExecutor
import requests
import hashlib
from pathlib import Path
from tempfile import NamedTemporaryFile

API = "https://hexbird.io/api/v1/tools/query_adsb_tracks"


def day_sql(d, bbox, min_alt):
    s, n, w, e = bbox
    nxt = (dt.date.fromisoformat(d) + dt.timedelta(days=1)).isoformat()
    box = f"latitude BETWEEN {s} AND {n} AND longitude BETWEEN {w} AND {e}"
    bad = "(nac_p < 6 OR nic < 5)"
    return f"""
WITH good AS (
  SELECT icao24 FROM default.traces WHERE timestamp >= '{d}' AND timestamp < '{nxt}' AND {box}
  GROUP BY icao24 HAVING max(nac_p) >= 9 AND max(baro_altitude) > {min_alt})
SELECT toStartOfMinute(timestamp) AS minute, uniqExact(icao24) AS aircraft, uniqExactIf(icao24, {bad}) AS degraded,
       round(avgIf(latitude, {bad}), 2) AS lat, round(avgIf(longitude, {bad}), 2) AS lon
FROM default.traces
WHERE timestamp >= '{d}' AND timestamp < '{nxt}' AND {box} AND on_ground = 0 AND baro_altitude > {min_alt} AND icao24 IN good
GROUP BY minute ORDER BY minute"""


def save_json(path, data):
    with NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as temp:
        json.dump(data, temp, indent=1)
    os.replace(temp.name, path)


def fetch(d, token, bbox, min_alt, outdir, refresh=False):
    sql = day_sql(d, bbox, min_alt)
    key = hashlib.sha256(sql.encode()).hexdigest()
    path = Path(outdir) / f"{d}-{key}.json"
    if path.exists() and not refresh:
        cached = json.loads(path.read_text())
        if cached["sql"] == sql:
            return cached["rows"]
    try:
        response = requests.post(
            API,
            headers={"Authorization": "Bearer " + token},
            json={"sql": sql, "format": "JSONEachRow"},
            timeout=300,
        )
        response.raise_for_status()
        rows = [json.loads(line) for line in response.text.splitlines() if line.strip()]
        for row in rows:
            if not {"minute", "aircraft", "degraded", "lat", "lon"} <= row.keys():
                raise ValueError("unexpected census response")
    except (requests.RequestException, ValueError, AttributeError) as exc:
        raise SystemExit(f"Incomplete coverage on {d}: {exc}. No new burst report generated.") from exc
    if rows:
        save_json(path, {"sql": sql, "rows": rows})
    return rows


def windows_for(ts, wins):
    labs = []
    for name, d0, d1, hm in wins:
        a, b = hm.split("-")
        m = ts.hour * 60 + ts.minute
        lo, hi = int(a[:2]) * 60 + int(a[2:]), int(b[:2]) * 60 + int(b[2:])
        # Dates specify the days on which the window starts.
        day = ts.date()
        if hi < lo:
            if m <= hi:
                day -= dt.timedelta(days=1)
                m += 1440
            hi += 1440
        if d0 <= day <= d1 and lo <= m <= hi:
            labs.append(name)
    return "+".join(labs) or "none"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--token-file", required=True)
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--bbox", nargs=4, type=float, required=True, metavar=("S", "N", "W", "E"))
    ap.add_argument("--min-alt", type=int, default=8000)
    ap.add_argument(
        "--jump", type=int, default=10, help="degraded aircraft above the rolling median to flag a minute"
    )
    ap.add_argument(
        "--window", action="append", default=[], help='"name:YYYY-MM-DD:YYYY-MM-DD:HHMM-HHMM" (UTC, daily)'
    )
    ap.add_argument("--out", default=".")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--refresh", action="store_true", help="ignore cached daily counts")
    a = ap.parse_args()
    token = open(a.token_file).read().strip()
    outdir = os.path.join(a.out, "census")
    os.makedirs(outdir, exist_ok=True)
    d0, d1 = dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end)
    if d1 < d0:
        ap.error("end precedes start")
    days = [(d0 + dt.timedelta(days=i)).isoformat() for i in range((d1 - d0).days + 1)]
    rows = []
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        results = ex.map(lambda d: fetch(d, token, a.bbox, a.min_alt, outdir, a.refresh), days)
        for day, counts in zip(days, results):
            if not counts:
                raise SystemExit(
                    f"Incomplete coverage on {day}: no observations. No new burst report generated."
                )
            print(day, len(counts), flush=True)
            rows.extend(counts)
    wins = []
    for w in a.window:
        name, s0, s1, hm = w.rsplit(":", 3)
        wins.append((name, dt.date.fromisoformat(s0), dt.date.fromisoformat(s1), hm))
    for row in rows:
        parsed = dt.datetime.fromisoformat(row["minute"])
        row["minute"] = parsed.astimezone(dt.UTC) if parsed.tzinfo else parsed.replace(tzinfo=dt.UTC)
    rows.sort(key=lambda r: r["minute"])
    t = [r["minute"] for r in rows]
    deg = [r["degraded"] for r in rows]
    ac = [r["aircraft"] for r in rows]
    base = [statistics.median(deg[max(0, i - 60) : i + 61]) for i in range(len(rows))]
    flag = [
        (deg[i] - base[i] >= a.jump) or (deg[i] - base[i] >= 4 and ac[i] and deg[i] / ac[i] >= 0.15)
        for i in range(len(rows))
    ]
    eps = []
    for i, f in enumerate(flag):
        if not f:
            continue
        if eps and (t[i] - t[eps[-1][-1]]).total_seconds() <= 180:
            eps[-1].append(i)
        else:
            eps.append([i])
    out = []
    print(f"\n{'start':17} {'end':6} {'min':>3} {'peak':>4} {'base':>4} {'ac':>4}  centroid        window")
    for e in eps:
        pk = max(e, key=lambda i: deg[i] - base[i])
        lab = ",".join(sorted({windows_for(t[i], wins) for i in e}))
        rec = {
            "start": t[e[0]].isoformat(),
            "end": t[e[-1]].isoformat(),
            "minutes": len(e),
            "peak": deg[pk],
            "median": base[pk],
            "aircraft": ac[pk],
            "lat": rows[pk]["lat"],
            "lon": rows[pk]["lon"],
            "window": lab,
        }
        out.append(rec)
        print(
            f"{t[e[0]]:%m-%d %H:%M} {t[e[-1]]:%H:%M} {len(e):>3} {deg[pk]:>4} {base[pk]:>4.0f} {ac[pk]:>4}  {rows[pk]['lat']:6.2f} {rows[pk]['lon']:8.2f}  {lab}"
        )
    save_json(Path(a.out) / "bursts.json", out)


if __name__ == "__main__":
    main()
