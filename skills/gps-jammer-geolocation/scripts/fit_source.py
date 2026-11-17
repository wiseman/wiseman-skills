# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy"]
# ///
"""Locate a GPS interference source from which aircraft lost GPS integrity (line-of-sight model, calibrated).

Input: a labelled-instant JSON written by label_snapshots.py (or any JSON with the same shape:
{"burst": id, "peak_ts": "HHMMSS", "instants": [{"ts": "HHMMSS", "censored": {...},
 "rows": [{"hex","cs","type","lat","lon","alt","y","src","cl"}, ...]}, ...]}).

Model: radio horizon H = 1.2287 * (sqrt(h_aircraft_ft) + sqrt(h_source_ft)) NM, u = d / H.
  u > 1 : P = e ;  u <= 1 : P = e + (1 - e) * sigmoid(a + b*u), b <= 0.
Fit: batched Fisher scoring over a lat/lon grid x candidate heights, projected constraints, step halving,
no candidate points discarded. Comparison: distance-only logistic (b1 <= 0). AIC with k = 6 vs 5.

Modes
  quick     best fit, local refinement, height profile, measured hit rates by horizon band (about 1 minute)
  full      quick + calibrated cutoffs (simulations with route-cluster random effects, run in parallel with
            --workers), validation coverage, route-cluster bootstrap, low-source test (tens of minutes to hours;
            see --reps). Saves 95% and 90% location cutoffs, the calibration/validation draws, and the profile-
            likelihood `surface` (deficit per grid cell; use it to draw region outlines and to spot second peaks).
  track     fit every Nth instant through the burst in a window around a previous full fit (--step)
  lowcheck  force the source to sea level and to 500 ft; list affected aircraft left beyond the horizon and
            the smooth-earth diffraction loss that would be needed to reach them

Examples
  uv run fit_source.py quick  data/s22b.json --grid 29 42.4 -129 -112 --ref "Point Mugu:34.3578:-121.6922"
  uv run fit_source.py full   data/s22b.json data/s24c.json --grid 29 42.4 -129 -112 --workers 8
  uv run fit_source.py track  data/s22b.json --fit data/fit_s22b.json --step 4
  uv run fit_source.py lowcheck data/s22b.json --grid 29 42.4 -129 -112
"""
import argparse, json, math, os, sys, time
import numpy as np
from concurrent.futures import ProcessPoolExecutor

K = 1.2287
H_COARSE = np.array([0, 250, 500, 1000, 2000, 3000, 5000, 7500, 10000, 12500, 15000, 20000, 25000, 30000, 40000, 50000], float)
H_FINE = np.array([0, 250, 500, 750, 1000, 1500, 2000, 2500, 3000, 4000, 5000, 6000, 7500, 9000, 10000, 12500, 15000,
                   17500, 20000, 22500, 25000, 30000, 35000, 40000, 45000, 50000], float)
EPS_LO, EPS_HI = 1e-4, 0.3
CFG = {'lats': None, 'lons': None, 'sigma': 0.7, 'win': 3.0, 'reps': (100, 60, 100, 100), 'refs': {}, 'step': 0.2, 'workers': 4}


def sig(x):
    return 1 / (1 + np.exp(-np.clip(x, -30, 30)))


def dist_nm(glat, glon, lat, lon):
    p1 = np.radians(glat)[:, None]; p2 = np.radians(lat)[None, :]
    dl = np.radians(lon[None, :] - glon[:, None])
    h = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return (2 * 3440.065 * np.arcsin(np.sqrt(np.clip(h, 0, 1)))).astype(np.float32)


def ll_los(th, u, ins, y):
    a, b, et = th[:, 0:1], th[:, 1:2], th[:, 2:3]
    e = sig(et); s = sig(a + b * u)
    P = np.clip(np.where(ins, e + (1 - e) * s, e), 1e-9, 1 - 1e-9)
    return (y * np.log(P) + (1 - y) * np.log(1 - P)).sum(1), P, s, e


def fit_los(dist, sqh, he, y, iters=30):
    """dist (G,N) NM, sqh (N,) sqrt of aircraft altitude, he emitter height ft, y (N,). Returns LL (G,), theta (G,3)."""
    u = dist / (K * (sqh[None, :] + math.sqrt(he)))
    ins = u <= 1
    G = dist.shape[0]
    th = np.tile(np.array([1.0, -3.0, math.log(0.01 / 0.99)]), (G, 1))
    lo = np.array([-30, -60, math.log(EPS_LO / (1 - EPS_LO))]); hi = np.array([30, 0, math.log(EPS_HI / (1 - EPS_HI))])
    L, P, s, e = ll_los(th, u, ins, y)
    for _ in range(iters):
        dPa = np.where(ins, (1 - e) * s * (1 - s), 0.0)
        dPb = dPa * u
        dPe = np.where(ins, e * (1 - e) * (1 - s), e * (1 - e))
        w = 1 / (P * (1 - P)); r = (y - P) * w
        J = np.stack([dPa, dPb, dPe], -1)                        # G,N,3
        g = (r[..., None] * J).sum(1)                             # G,3
        I = np.einsum('gn,gni,gnj->gij', w, J, J) + 1e-6 * np.eye(3)
        step = np.linalg.solve(I, g[..., None])[..., 0]
        step = np.clip(step, -3, 3)
        best_th, best_L = th.copy(), L.copy()
        for f in (1.0, 0.5, 0.25, 0.1):
            cand = np.clip(th + f * step, lo, hi)
            Lc, Pc, sc, ec = ll_los(cand, u, ins, y)
            upd = (Lc > best_L + 1e-9) & (best_L == L)
            best_th[upd] = cand[upd]; best_L[upd] = Lc[upd]
        if np.all(best_L - L < 1e-6):
            break
        th, L = best_th, best_L
        L, P, s, e = ll_los(th, u, ins, y)
    return L, th


def fit_dist(dist, alt10, y, iters=30):
    G = dist.shape[0]
    X = np.stack([np.ones_like(dist), dist / 100, np.broadcast_to(alt10[None, :], dist.shape)], -1)  # G,N,3
    th = np.tile(np.array([0.0, -1.0, 0.0]), (G, 1))
    def ll(t):
        P = np.clip(sig((X * t[:, None, :]).sum(-1)), 1e-9, 1 - 1e-9)
        return (y * np.log(P) + (1 - y) * np.log(1 - P)).sum(1), P
    L, P = ll(th)
    for _ in range(iters):
        w = P * (1 - P); g = ((y - P)[..., None] * X).sum(1)
        I = np.einsum('gn,gni,gnj->gij', w, X, X) + 1e-6 * np.eye(3)
        step = np.clip(np.linalg.solve(I, g[..., None])[..., 0], -3, 3)
        best_th, best_L = th.copy(), L.copy()
        for f in (1.0, 0.5, 0.25, 0.1):
            cand = th + f * step; cand[:, 1] = np.minimum(cand[:, 1], 0)
            Lc, _ = ll(cand)
            upd = (Lc > best_L + 1e-9) & (best_L == L)
            best_th[upd] = cand[upd]; best_L[upd] = Lc[upd]
        if np.all(best_L - L < 1e-6):
            break
        th, L = best_th, best_L
        L, P = ll(th)
    return L, th


def grid_fit(glat, glon, lat, lon, alt, y, heights, chunk=1500):
    """Returns LL array (H, G) and params (H, G, 3) for the LOS model."""
    sqh = np.sqrt(np.maximum(alt, 0)).astype(np.float32)
    LL = np.empty((len(heights), len(glat))); TH = np.empty((len(heights), len(glat), 3))
    for c0 in range(0, len(glat), chunk):
        dist = dist_nm(glat[c0:c0 + chunk], glon[c0:c0 + chunk], lat, lon)
        for i, h in enumerate(heights):
            L, th = fit_los(dist, sqh, h, y)
            LL[i, c0:c0 + chunk] = L; TH[i, c0:c0 + chunk] = th
    return LL, TH


def simulate(P, cl, rng, sigma):
    z = np.log(P / (1 - P))
    if sigma > 0:
        ids, inv = np.unique(cl, return_inverse=True)
        z = z + rng.normal(0, sigma, len(ids))[inv]
    return (rng.random(len(P)) < sig(z)).astype(np.float32)


def model_P(lat0, lon0, h, th, lat, lon, alt):
    d = dist_nm(np.array([lat0]), np.array([lon0]), lat, lon)[0]
    u = d / (K * (np.sqrt(np.maximum(alt, 0)) + math.sqrt(h)))
    a, b, et = th; e = sig(et)
    return np.clip(np.where(u <= 1, e + (1 - e) * sig(a + b * u), e), 1e-6, 1 - 1e-6)


def deficits(LL, glat, glon, heights, tlat, tlon, th_idx):
    best = LL.max()
    at = np.where((np.abs(glat - tlat) < 1e-6) & (np.abs(glon - tlon) < 1e-6))[0]
    d_loc = best - LL[:, at].max() if len(at) else np.inf
    d_h = best - LL[th_idx].max()
    return d_loc, d_h



def mesh(lats, lons):
    a, b = np.meshgrid(lats, lons, indexing='ij')
    return a.ravel(), b.ravel()


def window(clat, clon, step=None, half=None):
    step = CFG['step'] if step is None else step
    half = CFG['win'] if half is None else half
    lats = np.round(np.arange(clat - half, clat + half + 1e-9, step), 3)
    lons = np.round(np.arange(clon - half, clon + half + 1e-9, step), 3)
    return mesh(lats, lons)


def arrays(rows):
    f = lambda k: np.array([r[k] for r in rows], np.float32)
    return f('lat'), f('lon'), f('alt'), f('y'), np.array([r.get('cl', r['hex']) for r in rows])


def load_instant(path, ts=None):
    data = json.load(open(path))
    inst = next(x for x in data['instants'] if x['ts'] == (ts or data['peak_ts']))
    return data, inst


def run(path, mode='full', ts=None):
    t0 = time.time()
    data, inst = load_instant(path, ts)
    lat, lon, alt, y, cl = arrays(inst['rows'])
    out = {'burst': data.get('burst', os.path.basename(path)), 'instant': inst['ts'], 'n': len(y), 'affected': int(y.sum()),
           'censored': inst.get('censored', {})}
    glat, glon = mesh(CFG['lats'], CFG['lons'])
    LL, TH = grid_fit(glat, glon, lat, lon, alt, y, H_COARSE)
    hi, gi = np.unravel_index(np.argmax(LL), LL.shape)
    blat, blon, bh, bth = float(glat[gi]), float(glon[gi]), float(H_COARSE[hi]), TH[hi, gi]
    prof_loc = LL.max(0)
    alt10 = (alt / 10000).astype(np.float32); LD = np.empty(len(glat))
    for c0 in range(0, len(glat), 1500):
        LD[c0:c0 + 1500], _ = fit_dist(dist_nm(glat[c0:c0 + 1500], glon[c0:c0 + 1500], lat, lon), alt10, y)
    out['aic_los_minus_dist'] = round(float((12 - 2 * LL.max()) - (10 - 2 * LD.max())), 1)
    flat, flon = window(blat, blon, 0.05, 0.6)
    LLf, _ = grid_fit(flat, flon, lat, lon, alt, y, H_FINE)
    fh, fg = np.unravel_index(np.argmax(LLf), LLf.shape)
    out['best_fine'] = {'lat': float(flat[fg]), 'lon': float(flon[fg]), 'height_ft': float(H_FINE[fh]), 'll': round(float(LLf.max()), 2)}
    out['fine_height_profile'] = {int(h): round(float(LLf.max() - LLf[i].max()), 2) for i, h in enumerate(H_FINE)}
    out['best_coarse'] = {'lat': blat, 'lon': blon, 'height_ft': bh, 'll': round(float(LL.max()), 2),
                          'a': float(bth[0]), 'b': float(bth[1]), 'e': float(sig(bth[2]))}
    out['coarse_height_profile'] = {int(h): round(float(LL.max() - LL[i].max()), 2) for i, h in enumerate(H_COARSE)}
    for name, (rl, rn) in CFG['refs'].items():
        j = np.argmin((glat - rl) ** 2 + (glon - rn) ** 2)
        out.setdefault('ref_deficit', {})[name] = round(float(LL.max() - prof_loc[j]), 1)
    d = dist_nm(np.array([blat]), np.array([blon]), lat, lon)[0]
    u = d / (K * (np.sqrt(np.maximum(alt, 0)) + math.sqrt(bh)))
    bands = [(0, .25), (.25, .5), (.5, .75), (.75, 1.0), (1.0, 1.5), (1.5, 99)]
    out['observed_by_band'] = [{'u': f'{lo}-{hi_ if hi_ < 99 else "+"}', 'n': int(((u >= lo) & (u < hi_)).sum()),
                                'affected': int(y[(u >= lo) & (u < hi_)].sum())} for lo, hi_ in bands]
    out['model_curve'] = {f'{x:.2f}': round(float(sig(bth[2]) + (1 - sig(bth[2])) * sig(bth[0] + bth[1] * x)), 3) for x in (0, .25, .5, .75, 1.0)}
    if mode == 'quick':
        out['seconds'] = round(time.time() - t0); return out
    R_CAL, R_VAL, R_BOOT, R_NULL = CFG['reps']; SIGMA = CFG['sigma']
    rng = np.random.default_rng(abs(hash(out['burst'])) % 2**32)
    P_true = model_P(blat, blon, bh, bth, lat, lon, alt)
    wlat, wlon = window(blat, blon)

    def sim_deficits(nrep, sigma):
        W = max(1, CFG['workers']); sizes = [nrep // W + (1 if k < nrep % W else 0) for k in range(W)]
        jobs = [(P_true, cl, int(rng.integers(2**31)), n, sigma, wlat, wlon, lat, lon, alt, blat, blon, hi) for n in sizes if n]
        with ProcessPoolExecutor(max_workers=W, initializer=_init, initargs=(dict(CFG),)) as ex:
            res = list(ex.map(_sim_batch, jobs))
        return np.concatenate([r[0] for r in res]), np.concatenate([r[1] for r in res])
    cal_l, cal_h = sim_deficits(R_CAL, SIGMA)
    c_loc, c_h = float(np.quantile(cal_l, .95)), float(np.quantile(cal_h, .95))
    val_l, val_h = sim_deficits(R_VAL, SIGMA)
    out['calibration'] = {'sigma': SIGMA, 'cutoff_location': round(c_loc, 2), 'cutoff_height': round(c_h, 2),
                          'validation_coverage_location': round(float((val_l < c_loc).mean()), 3),
                          'validation_coverage_height': round(float((val_h < c_h).mean()), 3),
                          'textbook_cutoffs_coverage_location': round(float((val_l < 3.0).mean()), 3),
                          'textbook_cutoffs_coverage_height': round(float((val_h < 1.92).mean()), 3)}
    c90 = float(np.quantile(cal_l, .90))
    out['calibration']['cutoff_location_90'] = round(c90, 2)
    out['calibration']['validation_coverage_location_90'] = round(float((val_l < c90).mean()), 3)
    out['cal_deficits'] = [round(float(v), 3) for v in cal_l]; out['val_deficits'] = [round(float(v), 3) for v in val_l]
    out['surface'] = {'lat': [float(v) for v in glat], 'lon': [float(v) for v in glon],
                      'deficit': [round(float(LL.max() - v), 3) for v in prof_loc]}
    reg = np.where(prof_loc > LL.max() - c_loc)[0]
    out['region_cells'] = [[float(glat[i]), float(glon[i])] for i in reg]
    step = float(abs(CFG['lats'][1] - CFG['lats'][0])) if len(CFG['lats']) > 1 else 0.2
    out['region_area_sqnm'] = round(float(sum((step * 60) ** 2 * math.cos(math.radians(glat[i])) for i in reg)))
    prof_h = LL.max(1)
    out['height_set_calibrated'] = [int(h) for i, h in enumerate(H_COARSE) if prof_h[i] > LL.max() - c_h]
    ids, inv = np.unique(cl, return_inverse=True); members = [np.where(inv == k)[0] for k in range(len(ids))]
    boots = []
    for _ in range(R_BOOT):
        pick = rng.integers(0, len(ids), len(ids)); idx = np.concatenate([members[k] for k in pick])
        L3, _ = grid_fit(wlat, wlon, lat[idx], lon[idx], alt[idx], y[idx], H_COARSE)
        h3, g3 = np.unravel_index(np.argmax(L3), L3.shape)
        boots.append((float(wlat[g3]), float(wlon[g3]), float(H_COARSE[h3])))
    B = np.array(boots)
    out['bootstrap'] = {'lat_95': [float(np.quantile(B[:, 0], .025)), float(np.quantile(B[:, 0], .975))],
                        'lon_95': [float(np.quantile(B[:, 1], .025)), float(np.quantile(B[:, 1], .975))],
                        'height_95': [float(np.quantile(B[:, 2], .025)), float(np.quantile(B[:, 2], .975))],
                        'share_height_ge_3000': round(float((B[:, 2] >= 3000).mean()), 2), 'points': B.tolist()}
    low = H_COARSE <= 500
    lr_obs = float(LL.max() - LL[low].max())
    lh, lg = np.unravel_index(np.argmax(LL[low]), LL[low].shape)
    P0 = model_P(float(glat[lg]), float(glon[lg]), float(H_COARSE[low][lh]), TH[low][lh, lg], lat, lon, alt)
    w0lat, w0lon = window(float(glat[lg]), float(glon[lg]))
    nulls = []
    for _ in range(R_NULL):
        ys = simulate(P0, cl, rng, SIGMA)
        L4, _ = grid_fit(w0lat, w0lon, lat, lon, alt, ys, H_COARSE)
        nulls.append(float(L4.max() - L4[low].max()))
    out['elevated_test'] = {'lr_logl': round(lr_obs, 2), 'null_95': round(float(np.quantile(nulls, .95)), 2),
                            'p_value': round(float((np.array(nulls) >= lr_obs).mean()), 3), 'null_reps': R_NULL}
    out['seconds'] = round(time.time() - t0)
    return out


def track(path, fitpath, step=4, min_affected=8):
    data = json.load(open(path)); res = json.load(open(fitpath))
    clat, clon = res['best_coarse']['lat'], res['best_coarse']['lon']
    wlat, wlon = window(clat, clon, 0.2)
    c = res.get('calibration', {}).get('cutoff_location', 3.0)
    outs = []
    for inst in data['instants'][::step]:
        lat, lon, alt, y, _ = arrays(inst['rows'])
        if y.sum() < min_affected:
            continue
        LL, _ = grid_fit(wlat, wlon, lat, lon, alt, y, H_COARSE)
        hi, gi = np.unravel_index(np.argmax(LL), LL.shape); prof = LL.max(0)
        reg = np.where(prof > LL.max() - c)[0]
        outs.append({'ts': inst['ts'], 'affected': int(y.sum()), 'n': len(y), 'lat': float(wlat[gi]), 'lon': float(wlon[gi]),
                     'height_ft': float(H_COARSE[hi]), 'region_lat': [float(wlat[reg].min()), float(wlat[reg].max())],
                     'region_lon': [float(wlon[reg].min()), float(wlon[reg].max())]})
    return outs


def lowcheck(path, ts=None, db_per_km=1.08):
    """Force the source low; report affected aircraft beyond the horizon and implied smooth-earth diffraction loss.
    1.08 dB/km is the ITU-R P.526 smooth-earth slope at 1575 MHz with k = 4/3."""
    data, inst = load_instant(path, ts)
    lat, lon, alt, y, _ = arrays(inst['rows'])
    glat, glon = mesh(CFG['lats'], CFG['lons'])
    res = []
    for he in (0.0, 500.0):
        LL, _ = grid_fit(glat, glon, lat, lon, alt, y, np.array([he]))
        gi = int(np.argmax(LL[0])); blat, blon = float(glat[gi]), float(glon[gi])
        dist = dist_nm(np.array([blat]), np.array([blon]), lat, lon)[0]
        beyond = dist - K * (np.sqrt(np.maximum(alt, 0)) + math.sqrt(he))
        idx = np.where((y == 1) & (beyond > 0))[0]
        res.append({'source_ft': he, 'best': [blat, blon], 'll': round(float(LL[0].max()), 2),
                    'affected_beyond_horizon': [{'hex': inst['rows'][i]['hex'], 'cs': inst['rows'][i].get('cs', ''),
                                                 'nm_beyond': round(float(beyond[i]), 1), 'alt': float(alt[i]),
                                                 'diffraction_db': round(float(beyond[i] * 1.852 * db_per_km))} for i in idx]})
    return res


def _full(args):
    path, mode = args
    return run(path, mode)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', choices=['quick', 'full', 'track', 'lowcheck'])
    ap.add_argument('data', nargs='+', help='labelled-instant JSON file(s)')
    ap.add_argument('--grid', nargs=4, type=float, metavar=('S', 'N', 'W', 'E'), default=[29.0, 42.4, -129.0, -112.0],
                    help='search grid bounds in degrees (make it much larger than the affected area)')
    ap.add_argument('--step', type=float, default=0.2, help='grid step in degrees (coarse); for track mode, the instant stride if >= 1')
    ap.add_argument('--ref', action='append', default=[], help='reference point "name:lat:lon" to score (for example a NOTAM centre)')
    ap.add_argument('--sigma', type=float, default=0.7, help='route-cluster random effect sd (logit) for simulations')
    ap.add_argument('--win', type=float, default=3.0, help='half-width in degrees of the window used for simulation refits')
    ap.add_argument('--reps', nargs=4, type=int, default=[100, 60, 100, 100], metavar=('CAL', 'VAL', 'BOOT', 'NULL'))
    ap.add_argument('--fit', help='track mode: previous full-fit JSON for the burst')
    ap.add_argument('--instant', help='HHMMSS instant to fit instead of the peak')
    ap.add_argument('--workers', type=int, default=4)
    ap.add_argument('--out', default=None, help='output directory (default: alongside the input)')
    a = ap.parse_args()
    step = a.step if a.step < 1 else 0.2
    CFG['lats'] = np.round(np.arange(a.grid[0], a.grid[1] + 1e-9, step), 3)
    CFG['lons'] = np.round(np.arange(a.grid[2], a.grid[3] + 1e-9, step), 3)
    CFG['sigma'], CFG['win'], CFG['reps'] = a.sigma, a.win, tuple(a.reps)
    CFG['step'], CFG['workers'] = step, a.workers
    for r in a.ref:
        n, la, lo = r.rsplit(':', 2); CFG['refs'][n] = (float(la), float(lo))
    if a.mode in ('quick', 'full'):
        if a.mode == 'full' and len(a.data) > 1:
            with ProcessPoolExecutor(max_workers=a.workers, initializer=_init, initargs=(dict(CFG, workers=1),)) as ex:
                results = list(ex.map(_full, [(p, 'full') for p in a.data]))
        else:
            results = [run(p, a.mode, a.instant) for p in a.data]
        for p, r in zip(a.data, results):
            outdir = a.out or os.path.dirname(os.path.abspath(p)); stem = os.path.splitext(os.path.basename(p))[0]
            fn = os.path.join(outdir, f'{a.mode}fit_{stem}.json'); json.dump(r, open(fn, 'w'))
            print(fn, json.dumps({k: v for k, v in r.items() if k not in ('region_cells', 'bootstrap')})[:1500])
    elif a.mode == 'track':
        outs = track(a.data[0], a.fit, int(a.step) if a.step >= 1 else 4)
        fn = os.path.join(a.out or os.path.dirname(os.path.abspath(a.data[0])), 'track_' + os.path.basename(a.data[0]))
        json.dump(outs, open(fn, 'w')); print(fn); [print(o) for o in outs]
    else:
        for p in a.data:
            print(p, json.dumps(lowcheck(p, a.instant), indent=1))


def _init(cfg):
    CFG.update(cfg)


def _sim_batch(job):
    P_true, cl, seed, n, sigma, wlat, wlon, lat, lon, alt, blat, blon, hi = job
    rng = np.random.default_rng(seed); dl, dh = [], []
    for _ in range(n):
        ys = simulate(P_true, cl, rng, sigma)
        L2, _ = grid_fit(wlat, wlon, lat, lon, alt, ys, H_COARSE)
        a_, b_ = deficits(L2, wlat, wlon, H_COARSE, blat, blon, hi)
        dl.append(a_); dh.append(b_)
    return np.array(dl), np.array(dh)


if __name__ == '__main__':
    main()
