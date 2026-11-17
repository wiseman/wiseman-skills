# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""State labelling for continuous jamming (on for hours), where the cohort labeller sees only aircraft entering it.

Unlike label_nacp.py there is no cohort: at each sampled snapshot, every aircraft >= 8,000 ft with a fresh ADS-B
(type adsb_icao) position in the bbox is a row. Its position is the one it reports, which for a jammed aircraft comes
from its inertial/FMS solution; MLAT positions are never used. Use --ok-set (ok_set.py) to drop aircraft whose
avionics always report poor quality: without a cohort they would count as jammed wherever they are.
  --measure nacp (default): y = 1 if NACp < 6, 0 if NACp >= 8, else skipped
  --measure nic           : y = 1 if NIC < 7 (the threshold Stanford use), 0 otherwise
Output has the same shape as label_snapshots.py (instants -> rows), so pooled_logit.py, calibrate_pooled.py,
compare_models.py and edge_fit.py read it. Keep the bbox close to the affected area plus a margin: a large box
picks up degraded aircraft from other sources.
usage: uv run label_state.py --root snap --date 2023-12-25 --start 150000 --end 151000 --id S1 --bbox 49.5 59.5 8.5 25.5 --ok-set ok.json --out data
"""
import argparse, bz2, glob, json, os

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    for k in ('root', 'date', 'start', 'end', 'id'): ap.add_argument('--' + k, required=True)
    ap.add_argument('--bbox', nargs=4, type=float, required=True); ap.add_argument('--measure', choices=['nacp', 'nic'], default='nacp')
    ap.add_argument('--min-alt', type=float, default=8000); ap.add_argument('--out', default='data')
    ap.add_argument('--ok-set', help='ok_set.py output; aircraft never good in its window are dropped')
    A = ap.parse_args(); s, n, w, e = A.bbox; d8 = A.date.replace('-', '')
    fs = [f for f in sorted(glob.glob(f'{A.root}/{A.date}/aircraft-{d8}-*.json.bz2')) if A.start <= f[-15:-9] < A.end]
    ok = set(json.load(open(A.ok_set))['ok_' + A.measure]) if A.ok_set else None; inst = []
    for fn in fs:
        try: d = json.load(bz2.open(fn))
        except Exception: continue
        rows = []
        for a in d.get('aircraft', d.get('ac', [])):
            if a.get('type') != 'adsb_icao' or 'lat' not in a or (a.get('seen_pos') or 99) >= 10: continue
            if ok is not None and a['hex'] not in ok: continue
            alt = a.get('alt_baro')
            if not isinstance(alt, (int, float)) or alt < A.min_alt or not (s <= a['lat'] <= n and w <= a['lon'] <= e): continue
            if A.measure == 'nacp':
                q = a.get('nac_p')
                if q is None or q in (6, 7): continue
                y = int(q < 6)
            else:
                q = a.get('nic')
                if q is None: continue
                y = int(q < 7)
            rows.append(dict(hex=a['hex'], cs=(a.get('flight') or '').strip(), type=a.get('t'), lat=a['lat'], lon=a['lon'], alt=alt, y=y, src='adsb', cl='state'))
        inst.append(dict(ts=fn[-15:-9], now=d.get('now'), n=len(rows), affected=sum(r['y'] for r in rows), censored={}, rows=rows))
    os.makedirs(A.out, exist_ok=True)
    json.dump(dict(id=A.id, date=A.date, measure=A.measure, instants=inst), open(os.path.join(A.out, A.id + '.json'), 'w'))
    print(A.id, 'instants', len(inst), 'rows', sum(x['n'] for x in inst), 'affected rows', sum(x['affected'] for x in inst),
          'affected aircraft', len({r['hex'] for x in inst for r in x['rows'] if r['y']}))
