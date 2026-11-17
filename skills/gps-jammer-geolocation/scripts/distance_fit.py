# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy"]
# ///
"""Distance model for a power-limited GPS jammer (no horizon term): pooled fit over one or more labelled blocks.

P(affected) = sigmoid(a + b * d/100NM), b <= 0, fitted per grid cell by Newton (IRLS) on all rows from every
--stride-th instant of the burst window (skipping the first --offset instants, i.e. the switch-on).
Location uncertainty: aircraft-block bootstrap (resample aircraft hex codes with replacement, refit the grid).
The bootstrap is a rough check, not a calibrated region: calibrate with distance_calibrate.py, which reads
--stride/--offset/--min-alt from this output so the rows match. The model ignores route dependence beyond aircraft,
height, terrain and directional transmission. Inputs: label_snapshots.py or label_state.py output, one file per block.

usage: uv run distance_fit.py data/b1.json [data/b2.json ...] --grid S N W E --step 0.05 --boot 200 --out fit/pooled
"""
import argparse, json, numpy as np

def rows_of(files, stride, offset, minalt):
    R = []
    for f in files:
        d = json.load(open(f))
        ins = [x for x in d['instants'] if x['affected'] > 0]
        for x in ins[offset::stride]:
            for r in x['rows']:
                if r['alt'] is not None and r['alt'] >= minalt:
                    R.append((r['hex'], r['lat'], r['lon'], r['y']))
    return R

def dist_nm(glat, glon, lat, lon):
    p1, p2 = np.radians(glat)[:, None], np.radians(lat)[None, :]
    dl = np.radians(lon)[None, :] - np.radians(glon)[:, None]
    a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 2 * 3440.065 * np.arcsin(np.sqrt(np.clip(a, 0, 1)))

def fit_grid(D, y, w):
    """D: cells x rows (in 100 NM), y rows, w row weights. Returns ll per cell, a, b."""
    nc = D.shape[0]; a = np.full(nc, np.log(max(y @ w, 1) / w.sum())); b = np.zeros(nc)
    for _ in range(25):
        z = a[:, None] + b[:, None] * D; p = 1 / (1 + np.exp(-z)); W = w * p * (1 - p) + 1e-9
        g0 = ((y - p) * w).sum(1); g1 = ((y - p) * w * D).sum(1)
        h00 = W.sum(1); h01 = (W * D).sum(1); h11 = (W * D * D).sum(1)
        det = h00 * h11 - h01 ** 2 + 1e-12
        da = (h11 * g0 - h01 * g1) / det; db = (h00 * g1 - h01 * g0) / det
        a = a + np.clip(da, -5, 5); b = np.minimum(b + np.clip(db, -5, 5), 0)
    z = a[:, None] + b[:, None] * D
    ll = (w * (y * z - np.logaddexp(0, z))).sum(1)
    return ll, a, b

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('data', nargs='+'); ap.add_argument('--grid', nargs=4, type=float, required=True)
    ap.add_argument('--step', type=float, default=0.05); ap.add_argument('--stride', type=int, default=4)
    ap.add_argument('--offset', type=int, default=2); ap.add_argument('--min-alt', type=float, default=8000)
    ap.add_argument('--boot', type=int, default=200); ap.add_argument('--boot-win', type=float, default=1.0, help='bootstrap refits only cells within this many degrees of the best'); ap.add_argument('--point', action='append', default=[])
    ap.add_argument('--out', required=True)
    A = ap.parse_args()
    R = rows_of(A.data, A.stride, A.offset, A.min_alt)
    hexes = np.array([r[0] for r in R]); lat = np.array([r[1] for r in R]); lon = np.array([r[2] for r in R]); y = np.array([r[3] for r in R], float)
    S, N, W, E = A.grid
    gl = np.arange(S, N + 1e-9, A.step); go = np.arange(W, E + 1e-9, A.step)
    G = np.array([(a, o) for a in gl for o in go])
    D = dist_nm(G[:, 0], G[:, 1], lat, lon) / 100
    ll, a, b = fit_grid(D, y, np.ones(len(y)))
    i = int(np.argmax(ll)); best = dict(lat=round(G[i, 0], 3), lon=round(G[i, 1], 3), ll=round(ll[i], 2), a=round(a[i], 2), b=round(b[i], 2),
                                         d50_nm=round(-a[i] / b[i] * 100, 1) if b[i] < 0 else None)
    pts = {}
    for p in A.point:
        nm, la, lo = p.split(':'); la, lo = float(la), float(lo)
        Dp = dist_nm(np.array([la]), np.array([lo]), lat, lon) / 100; lp, ap_, bp = fit_grid(Dp, y, np.ones(len(y)))
        pts[nm] = dict(deficit=round(ll[i] - lp[0], 2), d50_nm=round(-ap_[0] / bp[0] * 100, 1) if bp[0] < 0 else None)
    # share by distance from best
    dbest = D[i] * 100
    bands = {}
    for lo_, hi_ in [(0, 20), (20, 40), (40, 60), (60, 80), (80, 100), (100, 150), (150, 1e9)]:
        m = (dbest >= lo_) & (dbest < hi_); bands[f'{lo_}-{hi_ if hi_ < 1e9 else "+"}'] = f'{int(y[m].sum())}/{int(m.sum())}'
    # aircraft-block bootstrap
    rng = np.random.default_rng(1); uh, inv = np.unique(hexes, return_inverse=True); boots = []
    loc = np.where((np.abs(G[:, 0] - G[i, 0]) <= A.boot_win) & (np.abs(G[:, 1] - G[i, 1]) <= A.boot_win * 1.6))[0]
    Dl, Gl = D[loc], G[loc]
    for k in range(A.boot):
        c = np.bincount(rng.integers(0, len(uh), len(uh)), minlength=len(uh)).astype(float)
        llb, _, _ = fit_grid(Dl, y, c[inv]); j = int(np.argmax(llb)); boots.append((Gl[j, 0], Gl[j, 1]))
    boots = np.array(boots)
    db = dist_nm(np.array([G[i, 0]]), np.array([G[i, 1]]), boots[:, 0], boots[:, 1])[0]
    out = dict(files=A.data, n_rows=len(y), n_aircraft=len(uh), n_affected_rows=int(y.sum()), min_alt=A.min_alt, stride=A.stride, offset=A.offset, best=best, points=pts,
               share_by_distance_from_best_nm=bands,
               boot=dict(n=A.boot, median_offset_nm=round(float(np.median(db)), 1), p90_offset_nm=round(float(np.percentile(db, 90)), 1),
                         p95_offset_nm=round(float(np.percentile(db, 95)), 1), lat_range_5_95=[round(float(x), 2) for x in np.percentile(boots[:, 0], [5, 95])],
                         lon_range_5_95=[round(float(x), 2) for x in np.percentile(boots[:, 1], [5, 95])], points=boots.round(3).tolist()),
               surface=dict(lat=G[:, 0].round(3).tolist(), lon=G[:, 1].round(3).tolist(), deficit=(ll[i] - ll).round(2).tolist()))
    json.dump(out, open(A.out + '.json', 'w'))
    print(json.dumps({k: v for k, v in out.items() if k not in ('surface',)} | {'boot': {k: v for k, v in out['boot'].items() if k != 'points'}}, indent=1))
