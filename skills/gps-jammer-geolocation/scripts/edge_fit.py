# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy", "matplotlib"]
# ///
"""Horizon-edge model for locating a GPS jammer (sea-level source), with a persistence-aware simulation calibration.

Model, per candidate source position on a grid:
  inside  (aircraft within the jammer's reach)  P(affected) = p_in, or p_shadow inside one weakly jammed bearing sector
  outside                                        P(affected) = p_out (near zero)
  reach   --reach horizon : edge at m x the aircraft's radio horizon H = 1.2287 sqrt(h_ft) NM (m profiled on a grid)
          --reach distance: edge at min(R, H) for a fixed range R in NM (a power-limited jammer; R profiled)
p_in, p_shadow and p_out have closed-form estimates; position, edge (m or R) and sector (start, width) are profiled.
Snapshots about a minute apart are pooled (--stride), so the same aircraft appear many times: absolute log-likelihood
differences overstate certainty and must only be used through the calibration below.

Why this model: a jammer strong enough to reach aircraft 150-250 NM away (tens to hundreds of watts is enough at
J/S 20-30 dB) reaches nearly to the radio horizon, so the jammed share should be flat inside an edge near the horizon.
The skill's logistic model lets the share fall gradually towards each aircraft's horizon, which is not physical and on
9 Nov 2026 moved the fit ~29 NM towards busy airspace. See references/method.md.

Modes
  profile    best position for each edge value and overall; tables of jammed share by fraction of horizon and by
             bearing at the best fit and at any --point; writes PREFIX_profile.json
  calibrate  simulate events from the best fit (per-aircraft jammed state, per-snapshot flicker, per-aircraft horizon
             error), refit each, set 90/95% cutoffs, check coverage on fresh simulations and at --alt-truth; writes
             PREFIX_calib.json and PREFIX_region.geojson (95% region; the 90% level under-covered on 9 Nov)

Examples
  uv run edge_fit.py profile   data/nl1708.json --grid 53.6 55.6 3.6 6.6 --out fit/nl
  uv run edge_fit.py calibrate data/nl1708.json --grid 53.6 55.6 3.6 6.6 --out fit/nl --reps 300 200 200 \\
      --alt-truth 54.95 5.1 --point "convoy:54.87:5.29" --workers 8
"""
import argparse, json, math, os, sys
import numpy as np
from concurrent.futures import ProcessPoolExecutor

K = 1.2287
A = {}   # shared state (filled by setup; rebuilt in worker processes)


def dist_nm(glat, glon, lat, lon):
    p1, p2 = np.radians(glat)[:, None], np.radians(lat)[None, :]; dl = np.radians(lon[None, :] - glon[:, None])
    h = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return (2 * 3440.065 * np.arcsin(np.sqrt(np.clip(h, 0, 1)))).astype(np.float32)


def bearing(glat, glon, lat, lon):
    p1, p2 = np.radians(glat)[:, None], np.radians(lat)[None, :]; dl = np.radians(lon[None, :] - glon[:, None])
    return (np.degrees(np.arctan2(np.sin(dl) * np.cos(p2), np.cos(p1) * np.sin(p2) - np.sin(p1) * np.cos(p2) * np.cos(dl))) % 360).astype(np.float32)


def setup(cfg):
    if A.get('cfg') == cfg: return
    A.clear(); A['cfg'] = cfg
    rows = []
    for path in cfg['data']:
        d = json.load(open(path))
        rows += [r for ins in d['instants'][cfg['offset']::cfg['stride']] for r in ins['rows'] if r.get('src') != 'mlat']
    A['lat'] = np.array([r['lat'] for r in rows], np.float32); A['lon'] = np.array([r['lon'] for r in rows], np.float32)
    A['alt'] = np.array([max(r['alt'], 1) for r in rows], np.float32); A['y'] = np.array([r['y'] for r in rows], np.float32)
    A['ids'], A['inv'] = np.unique(np.array([r['hex'] for r in rows]), return_inverse=True)
    S, N, W, E = cfg['grid']; st = cfg['step']
    la, lo = np.meshgrid(np.round(np.arange(S, N + 1e-9, st), 4), np.round(np.arange(W, E + 1e-9, st), 4), indexing='ij')
    A['GL'], A['GO'] = la.ravel(), lo.ravel()
    A['H'] = (K * np.sqrt(A['alt'])).astype(np.float32)
    A['D'] = dist_nm(A['GL'], A['GO'], A['lat'], A['lon']); A['B'] = bearing(A['GL'], A['GO'], A['lat'], A['lon'])
    A['edges'] = np.round(np.arange(*cfg['edge_range']), 3)
    A['secs'] = [(None, None)] if not cfg['shadow'] else [(s0, w) for s0 in range(0, 360, 15) for w in (60, 90, 120)]


def inside_mask(edge):
    if A['cfg']['reach'] == 'horizon': return A['D'] < edge * A['H'][None, :]
    return (A['D'] < edge) & (A['D'] < A['H'][None, :])


def bern(k, n):
    p = np.clip(k / np.maximum(n, 1), 1e-4, 1 - 1e-4); return k * np.log(p) + (n - k) * np.log(1 - p)


def profile(y):
    """Returns per-cell best LL (over edge and sector), its arguments, and per-edge best (LL, cell)."""
    y = y.astype(np.float32); G = len(A['GL'])
    best = np.full(G, -np.inf); arg = np.zeros((G, 3)); per_edge = []
    ins = [inside_mask(e) for e in A['edges']]; kos = [(~x) @ y for x in ins]; nos = [(~x).sum(1) for x in ins]
    pe = [np.full(G, -np.inf) for _ in A['edges']]
    for s0, w in A['secs']:
        sm = None if s0 is None else (((A['B'] - s0) % 360) < w)
        for j, (e, x, ko, no) in enumerate(zip(A['edges'], ins, kos, nos)):
            if sm is None: L = bern(x @ y, x.sum(1)) + bern(ko, no)
            else:
                sh = x & sm; ns = x & ~sm
                L = bern(sh @ y, sh.sum(1)) + bern(ns @ y, ns.sum(1)) + bern(ko, no)
            up = L > best; best[up] = L[up]; arg[up] = (e, -1 if s0 is None else s0, -1 if w is None else w)
            pe[j] = np.maximum(pe[j], L)
    per_edge = [(float(p.max()), int(np.argmax(p))) for p in pe]
    return best, arg, per_edge


def params_at(t, arg):
    e, s0, w = arg[t]; x = inside_mask(e)[t]
    sh = x & (((A['B'][t] - s0) % 360) < w) if s0 >= 0 else np.zeros_like(x)
    y = A['y']
    return {'lat': float(A['GL'][t]), 'lon': float(A['GO'][t]), 'edge': float(e), 'sector': None if s0 < 0 else [float(s0), float(w)],
            'p_in': float(y[x & ~sh].mean()) if (x & ~sh).any() else 0.0, 'p_shadow': float(y[sh].mean()) if sh.any() else 0.0,
            'p_out': max(float(y[~x].mean()), 1e-3)}


def tables(la, lo):
    d = dist_nm(np.array([la]), np.array([lo]), A['lat'], A['lon'])[0]; u = d / A['H']; b = bearing(np.array([la]), np.array([lo]), A['lat'], A['lon'])[0]; y = A['y']
    ub = [(0, .5), (.5, .7), (.7, .8), (.8, .9), (.9, .95), (.95, 1.0), (1.0, 1.05), (1.05, 1.1), (1.1, 1.3), (1.3, 99)]
    by_u = {f'{a}-{c if c < 99 else "+"}': f'{int(y[(u >= a) & (u < c)].sum())}/{int(((u >= a) & (u < c)).sum())}' for a, c in ub}
    by_b = {f'{k}-{k + 30}': f'{int(y[(u < 1) & (b >= k) & (b < k + 30)].sum())}/{int(((u < 1) & (b >= k) & (b < k + 30)).sum())}' for k in range(0, 360, 30)}
    return {'share_by_fraction_of_horizon': by_u, 'share_inside_horizon_by_bearing': by_b}


def simulate(p, rng, sig_u, flip):
    d = dist_nm(np.array([p['lat']]), np.array([p['lon']]), A['lat'], A['lon'])[0] * np.exp(rng.normal(0, sig_u, len(A['ids'])))[A['inv']]
    b = bearing(np.array([p['lat']]), np.array([p['lon']]), A['lat'], A['lon'])[0]
    inside = d < p['edge'] * A['H'] if A['cfg']['reach'] == 'horizon' else (d < p['edge']) & (d < A['H'])
    q = lambda r: float(np.clip((r - flip) / (1 - 2 * flip), 0, 1))   # persistent share such that, after flicker, the share is r
    zm = (rng.random(len(A['ids'])) < q(p['p_in']))[A['inv']]; zs = (rng.random(len(A['ids'])) < q(p['p_shadow']))[A['inv']]
    sh = np.zeros(len(d), bool) if p['sector'] is None else (((b - p['sector'][0]) % 360) < p['sector'][1])
    state = np.where(sh, zs, zm) ^ (rng.random(len(d)) < flip)
    return np.where(inside, state, rng.random(len(d)) < p['p_out']).astype(np.float32)


def _sim(job):
    cfg, p, seed, sig_u, flip = job; setup(cfg)
    best, _, _ = profile(simulate(p, np.random.default_rng(seed), sig_u, flip))
    t = int(np.argmin((A['GL'] - p['lat']) ** 2 + (A['GO'] - p['lon']) ** 2))
    return float(best.max() - best[t]), float(best.max())


def flicker(p):
    """Share of samples disagreeing with each aircraft's majority state, for aircraft always well inside the edge."""
    d = dist_nm(np.array([p['lat']]), np.array([p['lon']]), A['lat'], A['lon'])[0]
    inside = d < (0.9 * p['edge'] * A['H'] if A['cfg']['reach'] == 'horizon' else np.minimum(0.9 * p['edge'], A['H']))
    tot = mino = 0
    for k in range(len(A['ids'])):
        m = A['inv'] == k
        if m.sum() >= 4 and inside[m].all():
            s = A['y'][m].sum(); mino += min(s, m.sum() - s); tot += m.sum()
    return mino / tot if tot else 0.1


def region_geojson(best, cut, path):
    import matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot as plt
    S, N, W, E = A['cfg']['grid']; st = A['cfg']['step']
    lats = np.round(np.arange(S, N + 1e-9, st), 4); lons = np.round(np.arange(W, E + 1e-9, st), 4)
    Z = (best.max() - best).reshape(len(lats), len(lons)); feats = []
    for path_ in plt.contour(lons, lats, Z, levels=[cut]).allsegs[0]:
        ring = [[round(float(x), 4), round(float(v), 4)] for x, v in path_]
        if ring[0] != ring[-1]: ring.append(ring[0])
        feats.append({'type': 'Feature', 'properties': {'level': '95', 'cutoff': cut}, 'geometry': {'type': 'Polygon', 'coordinates': [ring]}})
    json.dump({'type': 'FeatureCollection', 'features': feats}, open(path, 'w'))
    return feats


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', choices=['profile', 'calibrate']); ap.add_argument('data', nargs='+', help='labelled-instant JSON (label_snapshots.py)')
    ap.add_argument('--grid', nargs=4, type=float, required=True, metavar=('S', 'N', 'W', 'E'))
    ap.add_argument('--step', type=float, default=0.05); ap.add_argument('--stride', type=int, default=4, help='use every Nth snapshot (~1 min apart)')
    ap.add_argument('--offset', type=int, default=3, help='first snapshot used (skip the switch-on seconds)')
    ap.add_argument('--reach', choices=['horizon', 'distance'], default='horizon')
    ap.add_argument('--edge-range', nargs=3, type=float, help='start stop step; default 0.80 1.101 0.02 (horizon) or 60 261 10 NM (distance)')
    ap.add_argument('--no-shadow', action='store_true', help='no weakly jammed sector')
    ap.add_argument('--point', action='append', default=[], help='"name:lat:lon" to score and tabulate')
    ap.add_argument('--reps', nargs=3, type=int, default=[300, 200, 200], metavar=('CAL', 'VAL', 'ALT'))
    ap.add_argument('--alt-truth', nargs=2, type=float, metavar=('LAT', 'LON'), help='second true source for a coverage test')
    ap.add_argument('--sig-u', type=float, default=0.03, help='per-aircraft multiplicative horizon/distance error in simulations')
    ap.add_argument('--flip', type=float, help='per-snapshot flicker in simulations (default: measured from the data)')
    ap.add_argument('--workers', type=int, default=8); ap.add_argument('--out', required=True, help='output prefix')
    a = ap.parse_args()
    er = a.edge_range or ([0.80, 1.101, 0.02] if a.reach == 'horizon' else [60, 261, 10])
    cfg = {'data': [os.path.abspath(p) for p in a.data], 'grid': a.grid, 'step': a.step, 'stride': a.stride, 'offset': a.offset,
           'reach': a.reach, 'edge_range': er, 'shadow': not a.no_shadow}
    setup(cfg)
    best, arg, per_edge = profile(A['y']); b = int(np.argmax(best)); p = params_at(b, arg)
    pts = {'best': (p['lat'], p['lon'])}
    for s in a.point:
        n, la, lo = s.rsplit(':', 2); pts[n] = (float(la), float(lo))
    near = lambda la, lo: int(np.argmin((A['GL'] - la) ** 2 + (A['GO'] - lo) ** 2))
    out = {'config': cfg, 'n_rows': int(len(A['y'])), 'n_aircraft': int(len(A['ids'])), 'best': p, 'll_best': round(float(best.max()), 1),
           'by_edge': [{'edge': float(e), 'best': [float(A['GL'][c]), float(A['GO'][c])], 'll': round(L, 1)} for e, (L, c) in zip(A['edges'], per_edge)],
           'points': {n: {'pooled_ll_deficit': round(float(best.max() - best[near(la, lo)]), 1), **tables(la, lo)} for n, (la, lo) in pts.items()}}
    if a.mode == 'profile':
        json.dump(out, open(a.out + '_profile.json', 'w'), indent=1)
        print(json.dumps({k: v for k, v in out.items() if k != 'config'}, indent=1)); return
    flip = a.flip if a.flip is not None else round(flicker(p), 3); out['sim'] = {'sig_u': a.sig_u, 'flip': flip}
    alt = None
    if a.alt_truth:
        alt = params_at(near(*a.alt_truth), arg)
    rng = np.random.default_rng(12345)
    with ProcessPoolExecutor(a.workers) as ex:
        cal = list(ex.map(_sim, [(cfg, p, int(rng.integers(2 ** 31)), a.sig_u, flip) for _ in range(a.reps[0])]))
        val = list(ex.map(_sim, [(cfg, p, int(rng.integers(2 ** 31)), a.sig_u, flip) for _ in range(a.reps[1])]))
        alt_d = list(ex.map(_sim, [(cfg, alt, int(rng.integers(2 ** 31)), a.sig_u, flip) for _ in range(a.reps[2])])) if alt else []
    sim_ll = np.array([r[1] for r in cal]); cal = [r[0] for r in cal]; val = [r[0] for r in val]; alt_d = [r[0] for r in alt_d]
    out['goodness_of_fit'] = {'observed_max_ll': round(float(best.max()), 1), 'simulated_max_ll_5_50_95': [round(float(v), 1) for v in np.quantile(sim_ll, [.05, .5, .95])],
                              'note': 'observed far outside the simulated range means the simulations do not resemble the data'}
    c90, c95 = float(np.quantile(cal, .9)), float(np.quantile(cal, .95))
    cov = lambda s, c: round(float(np.mean(np.array(s) < c)), 3) if s else None
    out['calibration'] = {'cutoff90': round(c90, 2), 'cutoff95': round(c95, 2), 'val_cov90': cov(val, c90), 'val_cov95': cov(val, c95),
                          'alt_truth': alt, 'alt_cov90': cov(alt_d, c90), 'alt_cov95': cov(alt_d, c95)}
    feats = region_geojson(best, c95, a.out + '_region.geojson')
    out['region95'] = [{'lat': [min(c[1] for c in f['geometry']['coordinates'][0]), max(c[1] for c in f['geometry']['coordinates'][0])],
                        'lon': [min(c[0] for c in f['geometry']['coordinates'][0]), max(c[0] for c in f['geometry']['coordinates'][0])]} for f in feats]
    out['surface'] = {'lat': A['GL'].tolist(), 'lon': A['GO'].tolist(), 'deficit': [round(float(best.max() - v), 2) for v in best]}
    json.dump(out, open(a.out + '_calib.json', 'w'))
    print(json.dumps({k: v for k, v in out.items() if k not in ('config', 'surface')}, indent=1))


if __name__ == '__main__':
    main()
