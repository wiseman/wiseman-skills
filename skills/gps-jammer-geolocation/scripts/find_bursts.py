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
import argparse, json, os, statistics, datetime as dt
from concurrent.futures import ThreadPoolExecutor
import requests

API = 'https://hexbird.io/api/v1/tools/query_adsb_tracks'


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


def fetch(d, token, bbox, min_alt, outdir):
    fn = os.path.join(outdir, f'{d}.jsonl')
    if os.path.exists(fn):
        return d, 'cached'
    r = requests.post(API, headers={'Authorization': 'Bearer ' + token},
                      json={'sql': day_sql(d, bbox, min_alt), 'format': 'JSONEachRow'}, timeout=300)
    if not r.ok:
        return d, f'HTTP {r.status_code} {r.text[:200]}'
    open(fn, 'w').write(r.text)
    return d, r.text.count('\n')


def windows_for(ts, wins):
    labs = []
    for name, d0, d1, hm in wins:
        a, b = hm.split('-')
        m = ts.hour * 60 + ts.minute
        lo, hi = int(a[:2]) * 60 + int(a[2:]), int(b[:2]) * 60 + int(b[2:])
        if d0 <= ts.date() <= d1 and lo <= m <= hi:
            labs.append(name)
    return '+'.join(labs) or 'none'


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--token-file', required=True)
    ap.add_argument('--start', required=True); ap.add_argument('--end', required=True)
    ap.add_argument('--bbox', nargs=4, type=float, required=True, metavar=('S', 'N', 'W', 'E'))
    ap.add_argument('--min-alt', type=int, default=8000)
    ap.add_argument('--jump', type=int, default=10, help='degraded aircraft above the rolling median to flag a minute')
    ap.add_argument('--window', action='append', default=[], help='"name:YYYY-MM-DD:YYYY-MM-DD:HHMM-HHMM" (UTC, daily)')
    ap.add_argument('--out', default='.')
    ap.add_argument('--workers', type=int, default=3)
    a = ap.parse_args()
    token = open(a.token_file).read().strip()
    outdir = os.path.join(a.out, 'census'); os.makedirs(outdir, exist_ok=True)
    d0, d1 = dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end)
    days = [(d0 + dt.timedelta(days=i)).isoformat() for i in range((d1 - d0).days + 1)]
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for d, n in ex.map(lambda d: fetch(d, token, a.bbox, a.min_alt, outdir), days):
            print(d, n, flush=True)
    wins = []
    for w in a.window:
        name, s0, s1, hm = w.rsplit(':', 3)
        wins.append((name, dt.date.fromisoformat(s0), dt.date.fromisoformat(s1), hm))
    rows = []
    for d in days:
        fn = os.path.join(outdir, f'{d}.jsonl')
        if os.path.exists(fn):
            rows += [json.loads(l) for l in open(fn) if l.strip()]
    rows.sort(key=lambda r: r['minute'])
    t = [dt.datetime.fromisoformat(r['minute']).replace(tzinfo=dt.UTC) for r in rows]
    deg = [r['degraded'] for r in rows]; ac = [r['aircraft'] for r in rows]
    base = [statistics.median(deg[max(0, i - 60): i + 61]) for i in range(len(rows))]
    flag = [(deg[i] - base[i] >= a.jump) or (deg[i] - base[i] >= 4 and ac[i] and deg[i] / ac[i] >= 0.15) for i in range(len(rows))]
    eps = []
    for i, f in enumerate(flag):
        if not f: continue
        if eps and (t[i] - t[eps[-1][-1]]).total_seconds() <= 180: eps[-1].append(i)
        else: eps.append([i])
    out = []
    print(f'\n{"start":17} {"end":6} {"min":>3} {"peak":>4} {"base":>4} {"ac":>4}  centroid        window')
    for e in eps:
        pk = max(e, key=lambda i: deg[i] - base[i])
        lab = ','.join(sorted({windows_for(t[i], wins) for i in e}))
        rec = {'start': t[e[0]].isoformat(), 'end': t[e[-1]].isoformat(), 'minutes': len(e), 'peak': deg[pk], 'median': base[pk],
               'aircraft': ac[pk], 'lat': rows[pk]['lat'], 'lon': rows[pk]['lon'], 'window': lab}
        out.append(rec)
        print(f"{t[e[0]]:%m-%d %H:%M} {t[e[-1]]:%H:%M} {len(e):>3} {deg[pk]:>4} {base[pk]:>4.0f} {ac[pk]:>4}  {rows[pk]['lat']:6.2f} {rows[pk]['lon']:8.2f}  {lab}")
    json.dump(out, open(os.path.join(a.out, 'bursts.json'), 'w'), indent=1)


if __name__ == '__main__':
    main()
