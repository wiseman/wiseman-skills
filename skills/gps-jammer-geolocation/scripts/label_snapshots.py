# /// script
# requires-python = ">=3.11"
# ///
"""Label aircraft for GPS-interference source location from ADS-B Exchange snapshot files.

Snapshots: ADSBX-style aircraft.json dumps (bz2), one per ~16 s, named
  <root>/<YYYY-MM-DD>/aircraft-YYYYMMDD-HHMMSS.json.bz2   (the expected archive layout; "now" is in ms).
ADSBX fields used: hex, flight, t, lat, lon, alt_baro, gs, track, type (adsb_icao/mlat/...), seen, seen_pos,
nac_p, nic, gpsOkBefore (receiver-side "GPS was OK before" marker; seconds in 2023 and 2026 files, ms accepted), gpsOkLat, gpsOkLon.

Per burst:
  cohort      aircraft seen >= 3 times in the pre-onset window, always NACp >= 8, NIC >= 6, no gpsOkBefore
  labels      at each snapshot in the burst window, each cohort aircraft above --min-alt:
                affected   gpsOkBefore present, or fresh report (seen < 20 s) with NACp < 6 or NIC < 5
                unaffected no gpsOkBefore, fresh position (seen_pos < 10 s), NACp >= 8 and NIC >= 6
                censored   anything else, counted by reason
  positions   all at the same instant. Healthy = reported position. Affected (default, ADS-B only): interpolated
              in time between the aircraft's last good ADS-B fix before and first good fix after (good = adsb_icao,
              seen_pos < 10 s, NACp >= 8, NIC >= 6, no gpsOkBefore; fixes are read from --pre start to --post end,
              so copy snapshots for ~10 minutes after the burst), else extrapolated from the last good fix with its
              ground speed and track if <= 10 min old, else censored. MLAT positions are NOT used unless --allow-mlat:
              on 9 Nov 2026 many were 50-190 NM wrong and they biased the fit.
  --nacp-only accuracy only (our main measure since November 2026): cohort = NACp >= 8 throughout the pre-onset
              window (NIC ignored); affected = fresh report with NACp < 6 (gpsOkBefore alone is not enough);
              unaffected = no gpsOkBefore, fresh position, NACp >= 8; integrity-only losses are censored
  clusters    1-degree cell x 45-degree track sector, for dependence-aware uncertainty
Output: <out>/<id>.json with every instant in the burst window and "peak_ts" (instant with most affected).

Example
  uv run label_snapshots.py --root ~/data/adsbx --date 2026-09-22 --id s22b \
      --pre 194300 195450 --burst 195500 201300 --post 202300 --bbox 29 44 -130 -110 --out data/
"""
import argparse, bz2, json, glob, math, os, sys, collections

S, N, W, E = 29.0, 44.0, -130.0, -110.0


def epoch(v):
    return v / 1000 if v and v > 1e11 else v


def load(path):
    try:
        with bz2.open(path, 'rt') as fh:
            d = json.load(fh)
    except Exception:
        return None
    now = epoch(d.get('now'))
    rows = []
    for a in d.get('ac', []):
        la = a.get('lat'); lo = a.get('lon')
        gla, glo = a.get('gpsOkLat'), a.get('gpsOkLon')
        ref = (la, lo) if la is not None else (gla, glo)
        if ref[0] is None or not (S <= ref[0] <= N and W <= ref[1] <= E):
            continue
        rows.append({k: a.get(k) for k in ('hex', 'flight', 't', 'lat', 'lon', 'alt_baro', 'gs', 'track', 'type', 'seen', 'seen_pos',
                                           'nac_p', 'nic', 'gpsOkBefore', 'gpsOkLat', 'gpsOkLon')})
    return os.path.basename(path).split('-')[2][:6], now, rows


def dead_reckon(lat, lon, gs, trk, secs):
    if gs is None or trk is None:
        return lat, lon
    d = gs * secs / 3600 / 60  # degrees of arc
    return (lat + d * math.cos(math.radians(trk)),
            lon + d * math.sin(math.radians(trk)) / max(0.2, math.cos(math.radians(lat))))



def good_fix(r):
    return ((r['type'] or '') == 'adsb_icao' and r['lat'] is not None and (r['seen_pos'] or 99) < 10 and r['gpsOkBefore'] is None
            and (r['nac_p'] or 0) >= 8 and (r['nic'] or 0) >= 6)


def track_position(fixes, now, max_gap=1500, max_extrap=600):
    """ADS-B-only position at time now from an aircraft's good fixes [(t, lat, lon, gs, track)]: interpolate between
    the fixes either side (if they are <= max_gap s apart), else extrapolate from the last fix (<= max_extrap s)."""
    before = [f for f in fixes if f[0] <= now]; after = [f for f in fixes if f[0] > now]
    if before and after and after[0][0] - before[-1][0] <= max_gap:
        (t0, a0, o0, _, _), (t1, a1, o1, _, _) = before[-1], after[0]; f = (now - t0) / (t1 - t0)
        return (a0 + f * (a1 - a0), o0 + f * (o1 - o0)), 'interp'
    if before and now - before[-1][0] <= max_extrap and before[-1][3] is not None and before[-1][4] is not None:
        t0, a0, o0, gs, trk = before[-1]
        return dead_reckon(a0, o0, gs, trk, now - t0), 'extrap'
    return None, None


def build(root, date, bid, pre, burst, post, bbox, out, min_alt, allow_mlat=False, nacp_only=False):
    global S, N, W, E
    S, N, W, E = bbox
    p0, p1 = pre; b0, b1 = burst
    if not post:
        t = int(b1[:2]) * 3600 + int(b1[2:4]) * 60 + int(b1[4:]) + 600; post = f'{t // 3600 % 24:02d}{t // 60 % 60:02d}{t % 60:02d}'
    files = sorted(f for f in glob.glob(os.path.join(root, date, '*.bz2')) if p0 <= f.split('-')[-1][:6] <= max(b1, post))
    if not files:
        sys.exit(f'no snapshot files for {date} {p0}-{b1} under {root}')
    snaps = [x for x in map(load, files) if x]
    fixes = collections.defaultdict(list)
    for ts, now, rows in snaps:
        for r in rows:
            if good_fix(r):
                fixes[r['hex']].append((now - (r['seen_pos'] or 0), r['lat'], r['lon'], r['gs'], r['track']))
    for h in fixes: fixes[h].sort()
    pre_seen = collections.defaultdict(lambda: [0, True])
    for ts, now, rows in snaps:
        if not (p0 <= ts < p1):
            continue
        for r in rows:
            c = pre_seen[r['hex']]; c[0] += 1
            ok = r['gpsOkBefore'] is None and (r['nac_p'] is not None and r['nac_p'] >= 8) and (nacp_only or (r['nic'] is not None and r['nic'] >= 6))
            c[1] = c[1] and ok
    cohort = {h for h, (n, ok) in pre_seen.items() if n >= 3 and ok}
    instants = []
    for ts, now, rows in snaps:
        if not (b0 <= ts <= b1):
            continue
        lab, cen = [], collections.Counter()
        for r in rows:
            if r['hex'] not in cohort:
                continue
            alt = r['alt_baro']
            if not isinstance(alt, (int, float)) or alt < min_alt:
                continue
            g = epoch(r['gpsOkBefore'])
            fresh = r['seen'] is not None and r['seen'] < 20
            if nacp_only:
                lowq = fresh and r['nac_p'] is not None and r['nac_p'] < 6
            else:
                lowq = fresh and ((r['nac_p'] is not None and r['nac_p'] < 6) or (r['nic'] is not None and r['nic'] < 5))
            if lowq or (g is not None and not nacp_only):
                typ = r['type'] or ''
                pos, src = track_position(fixes.get(r['hex'], []), now)
                if pos is None and allow_mlat and typ.startswith('mlat') and r['lat'] is not None and (r['seen_pos'] or 99) < 20:
                    pos, src = (r['lat'], r['lon']), 'mlat'
                if pos is None:
                    cen['affected, position unknown'] += 1; continue
                y = 1
            elif (r['lat'] is not None and (r['seen_pos'] or 99) < 10 and (r['nac_p'] or 0) >= 8
                  and (g is None if nacp_only else (r['nic'] or 0) >= 6)):
                pos, src, y = (r['lat'], r['lon']), 'adsb', 0
            else:
                cen['stale or missing quality'] += 1; continue
            trk = r['track'] if r['track'] is not None else -1
            cl = f"{round(pos[0])}:{round(pos[1])}:{int(trk // 45) if trk >= 0 else 'x'}"
            lab.append({'hex': r['hex'], 'cs': (r['flight'] or '').strip(), 'type': r['t'] or '', 'lat': round(pos[0], 4),
                        'lon': round(pos[1], 4), 'alt': alt, 'y': y, 'src': src, 'cl': cl})
        instants.append({'ts': ts, 'now': now, 'n': len(lab), 'affected': sum(x['y'] for x in lab), 'censored': dict(cen), 'rows': lab})
    if not instants:
        sys.exit('no snapshots inside the burst window')
    peak = max(instants, key=lambda x: x['affected'])
    os.makedirs(out, exist_ok=True)
    fn = os.path.join(out, f'{bid}.json')
    json.dump({'burst': bid, 'day': date, 'cohort': len(cohort), 'peak_ts': peak['ts'], 'instants': instants}, open(fn, 'w'))
    print(fn, 'cohort', len(cohort), 'peak', peak['ts'], 'n', peak['n'], 'affected', peak['affected'], 'censored', peak['censored'], 'instants', len(instants))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--root', required=True, help='snapshot root directory containing YYYY-MM-DD subdirectories')
    ap.add_argument('--date', required=True)
    ap.add_argument('--id', required=True, help='burst identifier (output file name)')
    ap.add_argument('--pre', nargs=2, required=True, metavar=('HHMMSS', 'HHMMSS'), help='pre-onset window (10-12 minutes before onset)')
    ap.add_argument('--burst', nargs=2, required=True, metavar=('HHMMSS', 'HHMMSS'), help='burst window')
    ap.add_argument('--post', metavar='HHMMSS', help='read good ADS-B fixes up to this time (default burst end + 10 min) to place affected aircraft')
    ap.add_argument('--allow-mlat', action='store_true', help='fall back to MLAT positions when no ADS-B track position exists (not recommended)')
    ap.add_argument('--bbox', nargs=4, type=float, default=[29, 44, -130, -110], metavar=('S', 'N', 'W', 'E'),
                    help='area to keep aircraft from (much larger than the affected area, so unaffected aircraft count)')
    ap.add_argument('--min-alt', type=float, default=8000)
    ap.add_argument('--nacp-only', action='store_true', help='label by accuracy (NACp) only; see docstring')
    ap.add_argument('--out', default='.')
    a = ap.parse_args()
    build(os.path.expanduser(a.root), a.date, a.id, a.pre, a.burst, a.post, a.bbox, a.out, a.min_alt, a.allow_mlat, a.nacp_only)


if __name__ == '__main__':
    main()
