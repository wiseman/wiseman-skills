# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy"]
# ///
"""Compare 3 source models on exactly the same rows, to choose between the distance and horizon-edge models.

Rows: as distance_fit.py / distance_calibrate.py (every --stride-th instant with any affected aircraft, from --offset;
aircraft >= 8,000 ft; ADS-B positions only, as labelled). For each grid cell, profiled log-likelihood of:
  logistic : P = sigmoid(a + b d/100), b <= 0                            (2 params + position)
  step_dist: P = p_in if d <= R else p_out, R profiled 10..260 NM         (3 params + position)
  step_hor : P = p_in if d <= m H(alt) else p_out, m profiled 0.5..1.1   (3 params + position), H = 1.2287 sqrt(h_ft)
No shadow sector in the step models (the skill's edge_fit.py adds one). LL differences are inflated by pooling the same
aircraft across instants, so read them as rough; the share-by-distance table is the plainer check.
usage: uv run compare_models.py ID data/ID_k*.json --grid S N W E [--step 0.1] [--out fit/ID_compare.json]
"""
import argparse, json, os, sys, numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import distance_fit as PL
from distance_calibrate import rows_blocks

def step_ll(inside, y):
    """inside: cells x rows bool. closed-form p_in, p_out per cell."""
    n_in = inside.sum(1); k_in = (inside * y).sum(1); n_out = inside.shape[1] - n_in; k_out = y.sum() - k_in
    def bl(k, n):
        with np.errstate(divide='ignore', invalid='ignore'):
            p = np.where(n > 0, k / np.maximum(n, 1), 0.5); p = np.clip(p, 1e-9, 1 - 1e-9)
            return k * np.log(p) + (n - k) * np.log(1 - p)
    return bl(k_in, n_in) + bl(k_out, n_out), k_in / np.maximum(n_in, 1), k_out / np.maximum(n_out, 1)

if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('id'); ap.add_argument('data', nargs='+')
    ap.add_argument('--grid', nargs=4, type=float, required=True); ap.add_argument('--step', type=float, default=0.1)
    ap.add_argument('--stride', type=int, default=4); ap.add_argument('--offset', type=int, default=1); ap.add_argument('--out', help='write JSON here')
    A = ap.parse_args()
    R = rows_blocks(A.data, A.stride, A.offset, 8000)
    lat = np.array([r[2] for r in R]); lon = np.array([r[3] for r in R]); y = np.array([r[4] for r in R], float)
    # rows_blocks drops altitude; re-read it in the same order
    alts = []
    for f in A.data:
        d = json.load(open(f)); ins = [x for x in d['instants'] if x['affected'] > 0]
        for x in ins[A.offset::A.stride]:
            alts += [r['alt'] for r in x['rows'] if r['alt'] is not None and r['alt'] >= 8000]
    alt = np.array(alts, float); assert len(alt) == len(y)
    H = 1.2287 * np.sqrt(alt)
    s, n, w, e = A.grid
    gl = np.round(np.arange(s, n + 1e-9, A.step), 3); go = np.round(np.arange(w, e + 1e-9, A.step), 3)
    G = np.array([(a, o) for a in gl for o in go])
    D = PL.dist_nm(G[:, 0], G[:, 1], lat, lon)  # cells x rows, NM
    out = dict(id=A.id, n_rows=len(y), n_affected_rows=int(y.sum()), models={})
    ll, a, b = PL.fit_grid(D / 100, y, np.ones(len(y))); j = int(np.argmax(ll))
    out['models']['logistic'] = dict(ll=round(float(ll[j]), 2), lat=G[j, 0], lon=G[j, 1], a=round(float(a[j]), 2), b=round(float(b[j]), 2))
    best = None
    for Rn in np.arange(10, 261, 10):
        l, pi, po = step_ll(D <= Rn, y); k = int(np.argmax(l))
        if best is None or l[k] > best[0]: best = (float(l[k]), k, float(Rn), float(pi[k]), float(po[k]))
    l, k, Rn, pi, po = best
    out['models']['step_dist'] = dict(ll=round(l, 2), lat=G[k, 0], lon=G[k, 1], R_nm=Rn, p_in=round(pi, 3), p_out=round(po, 4))
    best = None
    for m in np.arange(0.5, 1.101, 0.05):
        l, pi, po = step_ll(D <= m * H[None, :], y); k = int(np.argmax(l))
        if best is None or l[k] > best[0]: best = (float(l[k]), k, float(m), float(pi[k]), float(po[k]))
    l, k, m, pi, po = best
    out['models']['step_hor'] = dict(ll=round(l, 2), lat=G[k, 0], lon=G[k, 1], m=round(m, 2), p_in=round(pi, 3), p_out=round(po, 4))
    # share by distance from the logistic best fit, and median radio horizon of the rows
    jb = out['models']['logistic']; dj = D[j]
    bins = [0, 20, 40, 60, 80, 100, 130, 160, 200, 250, 1e9]
    out['share_by_distance_logistic_best'] = {f'{bins[i]}-{bins[i+1] if bins[i+1] < 1e8 else "+"}': f'{int(y[(dj >= bins[i]) & (dj < bins[i+1])].sum())}/{int(((dj >= bins[i]) & (dj < bins[i+1])).sum())}' for i in range(len(bins) - 1)}
    out['median_horizon_nm'] = round(float(np.median(H)), 0)
    if A.out: json.dump(out, open(A.out, 'w'), indent=1)
    print(json.dumps(out))
