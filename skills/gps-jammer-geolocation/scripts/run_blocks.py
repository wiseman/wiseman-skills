# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy", "pyshp", "shapely"]
# ///
"""Block protocol for the distance model: label, compare models, fit, calibrate and summarise one event.

1. Blocks: a burst of L minutes becomes 1 block (L <= 12) or ceil((L - 10) / 8) + 1 blocks of 10 min, evenly spaced from
   the burst start to burst end - 10 min (overlapping). --hourly instead takes one 10-min block at the start of each
   hour (for events lasting many hours).
2. Labels, one file per block:
   cohort (default): label_snapshots.py --nacp-only, each block with its own cohort (NACp >= 8 throughout the 11.5 min
     before it) and fixes read to 10 min after it. Right for bursts that switch on.
   --labels state: label_state.py (state at each snapshot, reported ADS-B positions, no cohort). Right for jamming that
     is on for hours, where few aircraft go from healthy to jammed. Pass --ok-set (ok_set.py) with it.
3. compare_models.py on the same rows: distance model vs fixed-reach and horizon step models. If the horizon model wins
   with its edge near the horizon (about 0.85 or more), use edge_fit.py instead of the region below.
4. distance_fit.py (0.1 deg grid, every 4th instant with any affected aircraft, offset 1, 100-sample aircraft bootstrap)
   and distance_calibrate.py (--reps simulations per trial truth: the best fit and each --point).
5. Summary: blocks, affected aircraft, best fit, 95% region (lat/lon range, cells on land if --land is given, whether it
   touches the grid edge), each point's deficit, simulation p-value and whether it is inside the region.

usage: uv run run_blocks.py --id ID --root SNAPROOT --date YYYY-MM-DD --burst HHMM[SS] HHMM[SS] --bbox S N W E
         --grid S N W E [--point name:lat:lon ...] [--labels cohort|state] [--ok-set ok.json] [--hourly]
         [--land ne_10m_admin_0_map_units.shp] [--reps 300] [--workers 7] [--out DIR] [--skip-label]
Writes DIR/data/ID_kNN.json, DIR/fit/ID*.json and DIR/fit/ID_summary.json; a log in DIR/fit/ID.log.
"""
import argparse, json, math, os, subprocess, sys
H = os.path.dirname(os.path.abspath(__file__))

def t(s): s = s.ljust(6, '0'); return int(s[:2]) * 3600 + int(s[2:4]) * 60 + int(s[4:])
def f(x): x = int(round(x)); return f'{x // 3600:02d}{x // 60 % 60:02d}{x % 60:02d}'

def blocks(b0, b1, hourly=False):
    if hourly: return [(h, h + 600) for h in range((b0 + 3599) // 3600 * 3600, b1 - 599, 3600)]
    L = (b1 - b0) / 60
    if L <= 12: return [(b0, b1)]
    n = math.ceil((L - 10) / 8) + 1; step = (b1 - 600 - b0) / (n - 1)
    return [(b0 + i * step, b0 + i * step + 600) for i in range(n)]

def run(cmd, log, cwd):
    with open(log, 'a') as fo:
        fo.write('$ ' + ' '.join(cmd) + '\n'); fo.flush(); r = subprocess.run(cmd, stdout=fo, stderr=subprocess.STDOUT, cwd=cwd)
    if r.returncode: sys.exit(f'failed: {" ".join(cmd)} (see {log})')

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    for k in ('id', 'root', 'date'): ap.add_argument('--' + k, required=True)
    ap.add_argument('--burst', nargs=2, required=True); ap.add_argument('--bbox', nargs=4, required=True); ap.add_argument('--grid', nargs=4, required=True)
    ap.add_argument('--point', action='append', default=[]); ap.add_argument('--labels', choices=['cohort', 'state'], default='cohort')
    ap.add_argument('--ok-set'); ap.add_argument('--hourly', action='store_true'); ap.add_argument('--land')
    ap.add_argument('--reps', type=int, default=300); ap.add_argument('--workers', type=int, default=7)
    ap.add_argument('--out', default='.'); ap.add_argument('--skip-label', action='store_true')
    A = ap.parse_args(); O = os.path.abspath(A.out); os.makedirs(f'{O}/data', exist_ok=True); os.makedirs(f'{O}/fit', exist_ok=True)
    root = os.path.abspath(os.path.expanduser(A.root)); log = f'{O}/fit/{A.id}.log'; py = lambda s: os.path.join(H, s)
    bl = blocks(t(A.burst[0]), t(A.burst[1]), A.hourly); files, procs = [], []
    for i, (a, b) in enumerate(bl):
        bid = f'{A.id}_k{i + 1:02d}'; files.append(f'data/{bid}.json')
        if A.skip_label and os.path.exists(f'{O}/{files[-1]}'): continue
        if A.labels == 'cohort':
            cmd = ['uv', 'run', py('label_snapshots.py'), '--nacp-only', '--root', root, '--date', A.date, '--id', bid, '--pre', f(a - 690), f(a),
                   '--burst', f(a), f(b), '--post', f(b + 600), '--bbox', *A.bbox, '--out', 'data']
        else:
            cmd = ['uv', 'run', py('label_state.py'), '--root', root, '--date', A.date, '--id', bid, '--start', f(a), '--end', f(b),
                   '--bbox', *A.bbox, '--out', 'data'] + (['--ok-set', os.path.abspath(A.ok_set)] if A.ok_set else [])
        procs.append((cmd, subprocess.Popen(cmd, cwd=O, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)))
        if len(procs) >= 6:
            for c, p in procs: open(log, 'a').write('$ ' + ' '.join(c) + '\n' + p.communicate()[0])
            procs = []
    for c, p in procs: open(log, 'a').write('$ ' + ' '.join(c) + '\n' + p.communicate()[0])
    P = [f'--point={p}' for p in A.point]
    run(['uv', 'run', py('compare_models.py'), A.id, *files, '--grid', *A.grid, '--out', f'fit/{A.id}_compare.json'], log, O)
    run(['uv', 'run', py('distance_fit.py'), *files, '--grid', *A.grid, '--step', '0.1', '--stride', '4', '--offset', '1',
         '--boot', '100', '--boot-win', '1.0', '--out', f'fit/{A.id}', *P], log, O)
    fit = json.load(open(f'{O}/fit/{A.id}.json')); bb = fit['best']
    T = [f'--truth=best:{bb["lat"]}:{bb["lon"]}'] + [f'--truth={p}' for p in A.point]
    run(['uv', 'run', py('distance_calibrate.py'), *files, '--real', f'fit/{A.id}.json', *T, '--reps', str(A.reps),
         '--win', '1.2', '--workers', str(A.workers), '--out', f'fit/{A.id}_calib'], log, O)
    cal = json.load(open(f'{O}/fit/{A.id}_calib.json')); cells = cal['region95']['cells']; cut = cal['region95']['cutoff']
    onland = None
    if A.land:
        import shapefile
        from shapely.geometry import shape, Point
        from shapely.ops import unary_union
        from shapely.prepared import prep
        g = list(map(float, A.grid)); geoms = [shape(s.__geo_interface__) for s in shapefile.Reader(A.land).shapes()]
        land = prep(unary_union([x for x in geoms if x.bounds[0] < g[3] + 5 and x.bounds[2] > g[2] - 5 and x.bounds[1] < g[1] + 5 and x.bounds[3] > g[0] - 5]))
        onland = sum(land.contains(Point(lo, la)) for la, lo in cells)
    g = list(map(float, A.grid))
    edge = any(abs(la - g[0]) < 0.05 or abs(la - g[1]) < 0.05 or abs(lo - g[2]) < 0.05 or abs(lo - g[3]) < 0.05 for la, lo in cells)
    aff = {r['hex'] for fn in files for x in json.load(open(f'{O}/{fn}'))['instants'] for r in x['rows'] if r['y'] and r['alt'] >= 8000}
    summ = dict(id=A.id, labels=A.labels, blocks=[(f(a), f(b)) for a, b in bl], n_rows=fit['n_rows'], n_affected_rows=fit['n_affected_rows'],
                n_affected_aircraft=len(aff), best=bb, boot_p95_nm=fit['boot']['p95_offset_nm'], share_by_distance=fit['share_by_distance_from_best_nm'],
                compare=json.load(open(f'{O}/fit/{A.id}_compare.json'))['models'],
                region95=dict(cutoff=cut, n_cells=len(cells), lat=cal['region95']['lat'], lon=cal['region95']['lon'], cells_on_land=onland, touches_grid_edge=edge),
                truths={k: dict(real_deficit=v['real_deficit'], inside=v['real_deficit'] <= cut, p_sim_ge_real=v['p_sim_deficit_ge_real'],
                                coverage95=v['coverage_at_c95']) for k, v in cal['truths'].items()})
    json.dump(summ, open(f'{O}/fit/{A.id}_summary.json', 'w'), indent=1); print(json.dumps(summ, indent=1))
