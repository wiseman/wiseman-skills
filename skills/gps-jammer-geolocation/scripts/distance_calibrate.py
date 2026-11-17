# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy"]
# ///
"""Simulation calibration of the distance model (distance_fit.py).

For each trial truth T: fit (a, b) at T on the real rows; simulate events from P = sigmoid(a + b d_T) with each
aircraft's jammed-or-healthy state held through a block (one latent uniform per aircraft per block file, so an aircraft
stays jammed while its P exceeds its threshold; --flicker f redraws a row independently with probability f);
refit on a local grid around T; record the deficit at T (LL(best) - LL(T)) and the offset of the best fit.
The 95th percentile of the deficit under the main truth gives the cutoff for the 95% region on the real surface.
Coverage at other truths = share of their simulations whose deficit at T is <= that cutoff.
Also: for each alternative truth, the share of simulations whose deficit at T is >= the real-data deficit at T
(a simulation p-value: how often a source at T would look as bad as it does in the real data).

--stride, --offset and --min-alt default to the values stored in the --real fit, so the simulated rows are the
fitted rows (a mismatch once gave a real-data deficit of -21: the "best" was not the best for these rows).
usage: uv run distance_calibrate.py data/k?.json --real fit/pooled_k.json --truth best:50.5:-0.2 --truth shoreham:50.83:-0.27 ... --reps 200 --out fit/calib
"""
import argparse, json, os, numpy as np
from concurrent.futures import ProcessPoolExecutor
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import distance_fit as PL

def rows_blocks(files, stride, offset, minalt):
    R = []
    for bi, f in enumerate(files):
        d = json.load(open(f))
        ins = [x for x in d['instants'] if x['affected'] > 0]
        for x in ins[offset::stride]:
            for r in x['rows']:
                if r['alt'] is not None and r['alt'] >= minalt:
                    R.append((r['hex'], bi, r['lat'], r['lon'], r['y']))
    return R

G_ = {}
def init(lat, lon, keys, step, win):
    G_.update(lat=lat, lon=lon, keys=keys, step=step, win=win)

def local_grid(tl, to, step, win):
    gl = np.round(np.arange(tl - win, tl + win + 1e-9, step), 3); go = np.round(np.arange(to - win * 1.6, to + win * 1.6 + 1e-9, step), 3)
    G = np.array([(a, o) for a in gl for o in go]); G = np.vstack([G, [[tl, to]]])  # truth appended last
    return G

def one(args):
    tl, to, a, b, seed, flicker = args
    lat, lon, keys = G_['lat'], G_['lon'], G_['keys']
    rng = np.random.default_rng(seed)
    dT = PL.dist_nm(np.array([tl]), np.array([to]), lat, lon)[0] / 100
    p = 1 / (1 + np.exp(-(a + b * dT)))
    uk = rng.random(keys.max() + 1); u = uk[keys]
    if flicker > 0:
        m = rng.random(len(u)) < flicker; u[m] = rng.random(m.sum())
    y = (u < p).astype(float)
    G = local_grid(tl, to, G_['step'], G_['win'])
    D = PL.dist_nm(G[:, 0], G[:, 1], lat, lon) / 100
    ll, _, _ = PL.fit_grid(D, y, np.ones(len(y)))
    j = int(np.argmax(ll[:-1])); best = G[j]
    edge = abs(best[0] - tl) >= G_['win'] - 1e-6 or abs(best[1] - to) >= G_['win'] * 1.6 - 1e-6
    off = float(PL.dist_nm(np.array([tl]), np.array([to]), np.array([best[0]]), np.array([best[1]]))[0, 0])
    return float(max(ll[:-1].max(), ll[-1]) - ll[-1]), off, float(best[0]), float(best[1]), bool(edge), int(y.sum())

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('data', nargs='+'); ap.add_argument('--real', required=True)
    ap.add_argument('--truth', action='append', required=True, help='name:lat:lon; the first is the main truth')
    ap.add_argument('--reps', type=int, default=200); ap.add_argument('--flicker', type=float, default=0.0)
    ap.add_argument('--stride', type=int); ap.add_argument('--offset', type=int); ap.add_argument('--min-alt', type=float)
    ap.add_argument('--step', type=float, default=0.1); ap.add_argument('--win', type=float, default=0.8)
    ap.add_argument('--workers', type=int, default=6); ap.add_argument('--out', required=True)
    A = ap.parse_args()
    _r = json.load(open(A.real))
    for k, dflt in (('stride', 4), ('offset', 2), ('min_alt', 8000)):
        if getattr(A, k) is None: setattr(A, k, _r.get(k, dflt))
    R = rows_blocks(A.data, A.stride, A.offset, A.min_alt)
    lat = np.array([r[2] for r in R]); lon = np.array([r[3] for r in R]); yreal = np.array([r[4] for r in R], float)
    _, keys = np.unique([f'{r[0]}|{r[1]}' for r in R], return_inverse=True)
    real = json.load(open(A.real)); S = real['surface']; slat, slon, sdef = map(np.array, (S['lat'], S['lon'], S['deficit']))
    rbest = real['best']; out = dict(files=A.data, reps=A.reps, flicker=A.flicker, n_rows=len(R), n_affected_real=int(yreal.sum()), truths={})
    with ProcessPoolExecutor(A.workers, initializer=init, initargs=(lat, lon, keys, A.step, A.win)) as ex:
        for k, t in enumerate(A.truth):
            nm, tl, to = t.split(':'); tl, to = float(tl), float(to)
            DT = PL.dist_nm(np.array([tl]), np.array([to]), lat, lon) / 100
            llT, aT, bT = PL.fit_grid(DT, yreal, np.ones(len(yreal)))
            real_def = float(rbest['ll'] - llT[0])
            res = list(ex.map(one, [(tl, to, float(aT[0]), float(bT[0]), 1000 * k + i, A.flicker) for i in range(A.reps)], chunksize=4))
            dfc = np.array([r[0] for r in res]); off = np.array([r[1] for r in res])
            out['truths'][nm] = dict(lat=tl, lon=to, a=round(float(aT[0]), 3), b=round(float(bT[0]), 3), real_deficit=round(real_def, 2),
                                     sim_affected_rows_median=float(np.median([r[5] for r in res])),
                                     deficit_p90=round(float(np.percentile(dfc, 90)), 2), deficit_p95=round(float(np.percentile(dfc, 95)), 2),
                                     offset_nm_median=round(float(np.median(off)), 1), offset_nm_p95=round(float(np.percentile(off, 95)), 1),
                                     share_at_window_edge=round(float(np.mean([r[4] for r in res])), 3),
                                     p_sim_deficit_ge_real=round(float(np.mean(dfc >= real_def)), 4), deficits=dfc.round(2).tolist(),
                                     bests=[[round(r[2], 2), round(r[3], 2)] for r in res])
            print(nm, {kk: v for kk, v in out['truths'][nm].items() if kk not in ('deficits', 'bests')}, flush=True)
    main = list(out['truths'])[0]; c95 = out['truths'][main]['deficit_p95']; c90 = out['truths'][main]['deficit_p90']
    for nm, t in out['truths'].items():
        d = np.array(t['deficits']); t['coverage_at_c95'] = round(float(np.mean(d <= c95)), 3); t['coverage_at_c90'] = round(float(np.mean(d <= c90)), 3)
    reg = sdef <= c95
    out['region95'] = dict(cutoff=c95, n_cells=int(reg.sum()), lat=[float(slat[reg].min()), float(slat[reg].max())], lon=[float(slon[reg].min()), float(slon[reg].max())],
                           cells=[[float(a), float(o)] for a, o in zip(slat[reg], slon[reg])])
    json.dump(out, open(A.out + '.json', 'w'))
    print(json.dumps({'region95': {k: v for k, v in out['region95'].items() if k != 'cells'},
                      'coverage': {nm: (t['coverage_at_c90'], t['coverage_at_c95']) for nm, t in out['truths'].items()}}, indent=1))
