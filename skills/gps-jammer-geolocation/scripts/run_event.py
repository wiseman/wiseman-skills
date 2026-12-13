# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy", "matplotlib", "pillow", "pyshp", "shapely"]
# ///
"""Locate one event end to end: label, measure position error, fit, calibrate, summarise.

1. label_snapshots.py: one file for the whole event (--mode burst for jamming that switches on inside the window,
   --mode continuous with --ok-set for jamming that is already on).
2. position_holdout.py on the same snapshots: how well jammed aircraft are placed, for the simulations.
3. source_fit.py calibrate: best fit over the whole model family and a simulated 95% region; then the same fit with no
   weakly jammed sector (source_fit.py profile --no-shadow), to show whether the position depends on that choice.
   Then the fit again with entries and exits scored (source_fit.py profile --transitions both), as a check on the position
   that uses different evidence. Pass --fit-args "--transitions both" to calibrate with them instead.
4. Summary: best fit, its model (horizon-limited or power-limited, reach, edge, sector, implied power), the region
   (extent, area, cells on land if --land is given, whether it touches the grid edge), each --point's deficit and
   whether it is inside, and how the labels were made (measure, eligible aircraft, censoring, position sources,
   recovery lag).

usage: uv run run_event.py --id ID --root SNAPROOT --date YYYY-MM-DD --start HHMMSS --end HHMMSS --bbox S N W E --grid S N W E
         [--mode burst|continuous] [--ok-set ok.json] [--measure nacp|nic|any] [--point name:lat:lon ...]
         [--terrain dem.npz | --source-heights FT ...] [--classes] [--land ne_10m_admin_0_map_units.shp]
         [--reps 300 200] [--point-reps 0] [--workers 8] [--out DIR] [--skip-label] [--fit-args "..."]
Writes DIR/data/ID.json, DIR/fit/ID_holdout.json, DIR/fit/ID_calib.json, DIR/fit/ID_nosector_profile.json, DIR/fit/ID_entryexit_profile.json,
DIR/fit/ID_region.geojson,
DIR/fit/ID_summary.json
and a log in DIR/fit/ID.log.
"""
import hashlib
from pathlib import Path
import label_snapshots
import argparse, json, math, os, shlex, subprocess, sys
H = os.path.dirname(os.path.abspath(__file__))


def run(cmd, log, cwd):
    with open(log, 'a') as fo:
        fo.write('$ ' + ' '.join(cmd) + '\n'); fo.flush(); r = subprocess.run(cmd, stdout=fo, stderr=subprocess.STDOUT, cwd=cwd)
    if r.returncode: sys.exit(f'failed: {" ".join(cmd)} (see {log})')


def label_signature(args, root):
    """Identify inputs shared by labelling and holdout, including the snapshot inventory."""
    t0, t1 = (label_snapshots.hhmmss(args.date, t) for t in (args.start, args.end))
    if t1 <= t0:
        t1 += 86400
    digest = hashlib.sha256()
    for filename in label_snapshots.snapshot_files(root, t0 - 720, t1 + 600):
        stat = os.stat(filename)
        digest.update(json.dumps([filename, stat.st_size, stat.st_mtime_ns]).encode())
    for script in ("label_snapshots.py", "position_holdout.py"):
        digest.update(Path(H, script).read_bytes())
    if args.ok_set:
        digest.update(Path(args.ok_set).read_bytes())
    return {**{key: getattr(args, key) for key in ("date", "start", "end", "bbox", "measure", "mode", "every")},
            "root": root, "inputs": digest.hexdigest(), "ok_set": bool(args.ok_set)}


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for k in ('id', 'root', 'date', 'start', 'end'): ap.add_argument('--' + k, required=True)
    ap.add_argument('--bbox', nargs=4, required=True); ap.add_argument('--grid', nargs=4, required=True)
    ap.add_argument('--mode', choices=['burst', 'continuous'], default='burst'); ap.add_argument('--ok-set'); ap.add_argument('--measure', default='nacp')
    ap.add_argument('--every', default='1'); ap.add_argument('--point', action='append', default=[])
    ap.add_argument('--terrain'); ap.add_argument('--source-heights', nargs='+'); ap.add_argument('--classes', action='store_true'); ap.add_argument('--land')
    ap.add_argument('--reps', nargs=2, default=['300', '200']); ap.add_argument('--point-reps', default='0'); ap.add_argument('--workers', default='8')
    ap.add_argument('--out', default='.'); ap.add_argument('--skip-label', action='store_true'); ap.add_argument('--fit-args', default='', help='extra arguments for source_fit.py')
    a = ap.parse_args(); O = os.path.abspath(a.out); os.makedirs(f'{O}/data', exist_ok=True); os.makedirs(f'{O}/fit', exist_ok=True)
    root = os.path.abspath(os.path.expanduser(a.root)); log = f'{O}/fit/{a.id}.log'; py = lambda s: os.path.join(H, s); data = f'data/{a.id}.json'
    stamp = Path(O, "fit", f"{a.id}_inputs.json")
    signature = label_signature(a, root)
    if not (a.skip_label and stamp.exists() and json.loads(stamp.read_text()) == signature
            and Path(O, data).is_file() and Path(O, "fit", f"{a.id}_holdout.json").is_file()):
        stamp.unlink(missing_ok=True)
        run([sys.executable, py('label_snapshots.py'), '--root', root, '--date', a.date, '--id', a.id, '--start', a.start, '--end', a.end, '--bbox', *a.bbox,
             '--measure', a.measure, '--mode', a.mode, '--every', a.every, '--workers', a.workers, '--out', 'data'] + (['--ok-set', os.path.abspath(a.ok_set)] if a.ok_set else []), log, O)
        run([sys.executable, py('position_holdout.py'), '--root', root, '--date', a.date, '--start', a.start, '--end', a.end, '--bbox', *a.bbox, '--measure', a.measure,
             '--every', a.every, '--workers', a.workers, '--out', f'fit/{a.id}_holdout.json'], log, O)
        stamp.write_text(json.dumps(signature, indent=2))
    cmd = [sys.executable, py('source_fit.py'), 'calibrate', data, '--grid', *a.grid, '--out', f'fit/{a.id}', '--holdout', f'fit/{a.id}_holdout.json', '--reps', *a.reps,
           '--point-reps', a.point_reps, '--workers', a.workers] + [f'--point={p}' for p in a.point] + shlex.split(a.fit_args)
    if a.terrain: cmd += ['--terrain', os.path.abspath(a.terrain)]
    if a.source_heights: cmd += ['--source-heights', *a.source_heights]
    if a.classes: cmd.append('--classes')
    run(cmd, log, O)
    # the same fit with no weakly jammed sector: a jammer further off with a directional pattern and a nearer one that radiates
    # evenly can fit almost equally well, and the simulated region does not cover that choice
    run([sys.executable, py('source_fit.py'), 'profile', data, '--grid', *a.grid, '--out', f'fit/{a.id}_nosector', '--no-shadow'] + cmd[cmd.index('--workers') + 2:], log, O)
    with open(f'{O}/fit/{a.id}_calib.json') as fh: c = json.load(fh)
    # and with entries and exits scored: the moments aircraft lost or regained GPS place the edge without using the jammed
    # shares or the sector. In the November 2026 tests this moved three of fourteen fits and tightened none usefully.
    tr_in_calib = c['config'].get('transitions', 'none') != 'none'      # what the calibration actually used, however it was asked for
    if not tr_in_calib and not a.terrain:
        run([sys.executable, py('source_fit.py'), 'profile', data, '--grid', *a.grid, '--out', f'fit/{a.id}_entryexit'] + cmd[cmd.index('--workers') + 2:] + ['--transitions', 'both'], log, O)
    with open(f'{O}/fit/{a.id}_nosector_profile.json') as fh: ns = json.load(fh)
    with open(f'{O}/{data}') as fh: lab = json.load(fh)
    with open(f'{O}/fit/{a.id}_holdout.json') as fh: hold = json.load(fh)
    reg = c['region95']; onland = None
    if a.land:
        import shapefile
        from shapely.geometry import shape, Point
        from shapely.ops import unary_union
        from shapely.prepared import prep
        g = list(map(float, a.grid)); geoms = [shape(s.__geo_interface__) for s in shapefile.Reader(a.land).shapes()]
        land = prep(unary_union([x for x in geoms if x.bounds[0] < g[3] + 5 and x.bounds[2] > g[2] - 5 and x.bounds[1] < g[1] + 5 and x.bounds[3] > g[0] - 5]))
        onland = sum(land.contains(Point(lo, la)) for la, lo in reg['cells'])
    b = c['best']; nb = ns['best']; step = float(c['config']['step'])
    nm = lambda la, lo: round(60 * math.hypot(la - b['lat'], (lo - b['lon']) * math.cos(math.radians(b['lat']))), 1)
    inside = lambda la, lo: any(abs(x - la) < 0.51 * step and abs(y - lo) < 0.51 * step for x, y in reg['cells'])
    dnm = nm(nb['lat'], nb['lon']); ns_in = inside(nb['lat'], nb['lon']); ee = None
    tp = c if tr_in_calib else (json.load(open(f'{O}/fit/{a.id}_entryexit_profile.json')) if not a.terrain else None)
    if tp and tp.get('transitions') and 'best_transitions_only_coarse_grid' not in tp['transitions']:
        ee = {'in_the_calibrated_fit': tr_in_calib, **{k: v for k, v in tp['transitions'].items() if k != 'mode'}}
    elif tp and tp.get('transitions'):
        t = tp['transitions']; tb = tp['best']; al = t['best_transitions_only_coarse_grid']
        ee = {'in_the_calibrated_fit': tr_in_calib, 'entries': t['entries'], 'exits': t['exits'], 'share_at_the_fitted_edge': t['share_better_explained_by_the_fitted_edge_than_by_the_floor'],
              'best_with_them': [tb['lat'], tb['lon']], 'nm_from_best': nm(tb['lat'], tb['lon']), 'inside_region95': inside(tb['lat'], tb['lon']),
              'best_from_them_alone': [al['lat'], al['lon']], 'alone_nm_from_best': nm(al['lat'], al['lon']), 'alone_inside_region95': inside(al['lat'], al['lon']),
              'note': 'Below about 100 entries and exits the position from them alone is unstable. If the fit with them lies outside the region, the two '
                      'disagree and this does not say which is right: report both positions, and calibrate again with --fit-args "--transitions both" to see that region.'}
    kind = 'horizon-limited' if b['reach_nm'] is None else ('power-limited' if b['edge'] is None or b['reach_nm'] <= 60 else 'power-limited under the horizon')
    summ = {'id': a.id, 'date': a.date, 'window': [a.start, a.end], 'mode': a.mode, 'measure': a.measure,
            'labels': {'eligible_aircraft': lab['cohort'], 'left_out_degraded_before_start': lab['left_out_degraded_before_start'], 'censoring': lab['censoring'],
                       'position': lab['position'], 'switches': lab['switches'], 'recovery_lag_s': {k: v for k, v in lab['recovery_lag_s'].items() if k != 'values'},
                       'holdout_dr_closure_nm': hold['holdout_dr_closure_nm']},
            'rows': {k: c[k] for k in c if k.startswith('n_')}, 'best': b, 'model': kind, 'best_by_family': c['best_by_family'],
            'region95': {**{k: v for k, v in reg.items() if k != 'cells'}, 'cells_on_land': onland, 'cutoff': c['calibration']['cutoff95']},
            'without_sector': {'best': [nb['lat'], nb['lon']], 'nm_from_best': round(dnm, 1), 'inside_region95': ns_in, 'log_likelihood_worse_by': round(c['ll_best'] - ns['ll_best'], 1),
                               'note': 'If this lies outside the region, the position depends on whether the jammer is directional: report both.'},
            'with_entries_and_exits': ee,
            'calibration': c['calibration'], 'simulation': c['sim'], 'goodness_of_fit': c['goodness_of_fit'], 'points': c['points'],
            'tables': {k: c[k] for k in ('share_by_distance_nm', 'share_by_fraction_of_horizon', 'share_within_reach_by_bearing', 'share_where_signal_strong_by_class')},
            'caveat': 'The region holds only if the jammer behaves like the model family, allowing for power that varies a few dB and a horizon that varies about 2% with direction.'}
    with open(f'{O}/fit/{a.id}_summary.json', 'w') as fh: json.dump(summ, fh, indent=1)
    print(json.dumps(summ, indent=1))
