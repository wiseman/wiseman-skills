# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy", "matplotlib", "pillow"]
# ///
"""Locate a GPS jammer from labelled aircraft (label_snapshots.py), with one model family and a simulated 95% region.

Model, for a candidate source position on a grid:
  P(affected) = bg + (1 - bg) * s * visible * soft(d / R)
  visible   d < e * K (sqrt(h_aircraft) + sqrt(h_source)), K = 1.2287 NM per sqrt(ft) (4/3-earth radio horizon);
            e is profiled (0.80-1.10 for the pure horizon case), h_source from --source-heights, or from terrain
            (--terrain, experimental: each aircraft's fraction of the horizon is measured over a DEM, from an antenna
            --agl ft above the average ground round the candidate plus each --terrain-heights value. Ground near the
            antenna is tapered out (--terrain-near) and each cell's horizon is averaged with its neighbours'
            (--terrain-smooth). Simulated jammers see the exact horizon of one neighbouring cell. At White Sands the best
            fits agreed between nights but the regions covered most of the grid: a jammer 3 NM away can see past a
            mountain the model's cell cannot. Prefer --source-heights for a region. --terrain-hard is the old hard
            line-of-sight test.)
  soft      1 / (1 + (d / R)^kappa): the power limit. R = inf is a jammer limited only by the horizon (the old
            horizon-edge model); a finite R with a soft edge is a weak jammer (the old distance model); both together is
            a jammer that is power-limited for high aircraft and horizon-limited for low ones
  s         share jammed where the signal is strong; a second share inside one bearing sector (a weakly jammed
            "shadow"); with --classes, separate shares for narrow-body, wide-body and other aircraft
  bg        background rate, from the rows the candidate does not reach
All of R, kappa, e, h_source and the sector are profiled at every grid cell, so there is no model to choose by hand.
`best_by_family` in the output says how much worse the best pure-horizon and best power-limited fits are.

Rows: every --stride-th instant (from --offset) with at least --active-only affected aircraft; rows flagged `lag`
(just before an aircraft recovers: it may already have left the jammed area) are left out unless --keep-lag.
The same aircraft appear many times, so log-likelihood differences mean nothing by themselves: use `calibrate`.

Modes
  profile     best fit, by-family bests, tables by distance/horizon/bearing, deficits at --point; PREFIX_profile.json
  calibrate   simulate events from the best fit on the real tracks (one susceptibility per aircraft held through the
              event, measured flicker and recovery lag, background, a per-aircraft horizon error, position error on
              jammed rows from --holdout, and a jammer whose power and horizon vary with direction: --ripple), refit each
              with the whole family, and take the 95th percentile of the deficit at the truth as the cutoff. With
              --ripple 0 0 the region assumes the model is exactly right and is far too small (9 Nov 2026: one grid cell). Checks coverage on fresh simulations and at each --point (with --point-reps).
              Writes PREFIX_calib.json and PREFIX_region.geojson.
  two-source  gain in log-likelihood from adding a second source with the first held fixed, and how often one-source
              simulations give as large a gain. PREFIX_two.json

Examples
  uv run source_fit.py profile   data/nov09.json --grid 53 56.5 2.5 7.5 --out fit/nov09 --point "convoy:54.87:5.29"
  uv run source_fit.py calibrate data/nov09.json --grid 53 56.5 2.5 7.5 --out fit/nov09 --holdout fit/nov09_holdout.json \\
      --reps 300 200 --point "convoy:54.87:5.29" --point-reps 100 --workers 8
"""

from concurrent.futures import ProcessPoolExecutor
import argparse
import json
import math
import os
import sys

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")  # one thread per worker process
import numpy as np  # noqa: E402 - configure BLAS before importing numpy


def _load(path):
    with open(path) as fh:
        return json.load(fh)


def _dump(obj, path):
    with open(path, "w") as fh:
        json.dump(obj, fh)


K = 1.2287
DN, BN = 60, 24  # distance bins (log, 2-800 NM), bearing bins (15 deg)
DEDGE = np.geomspace(2.0, 800.0, DN + 1)
DCEN = np.sqrt(DEDGE[:-1] * DEDGE[1:])
UE = np.round(np.arange(0.80, 1.1001, 0.02), 2)
UN = len(UE) + 1  # horizon-fraction thresholds; last bin = beyond all
CLS = {"narrow": 0, "wide": 1, "other": 2}
A = {}


def dist_bearing(glat, glon, lat, lon):
    p1, p2 = np.radians(glat)[:, None], np.radians(lat)[None, :]
    dl = np.radians(lon[None, :] - glon[:, None])
    h = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    d = (2 * 3440.065 * np.arcsin(np.sqrt(np.clip(h, 0, 1)))).astype(np.float32)
    b = (
        np.degrees(
            np.arctan2(
                np.sin(dl) * np.cos(p2), np.cos(p1) * np.sin(p2) - np.sin(p1) * np.cos(p2) * np.cos(dl)
            )
        )
        % 360
    ).astype(np.float32)
    return d, b


def load_rows(cfg):
    """Rows of the instants used, and the recovery lags measured by the labeller."""
    R = []
    lags = []
    L = 35.0
    X = {"on": [], "off": [], "delays": []}
    for fi, path in enumerate(cfg["data"]):
        d = _load(path)
        ins = d["instants"]
        sw = d.get("switches") or {}
        lags += (d.get("recovery_lag_s") or {}).get("values", [])
        L = d.get("lag_flag_s", L)
        X["on"] += sw.get("on", [])
        X["off"] += sw.get("off", [])
        for on in sw.get("on", []):
            # how long receivers took to fail at a switch-on: the spread of entry times around it
            te = sorted(
                t["t_switch"]
                for t in d.get("transitions", [])
                if t["kind"] == "entry" and -60 <= t["t_switch"] - on <= 180
            )
            if len(te) >= 10:
                X["delays"] += [round(x - te[len(te) // 10], 1) for x in te[len(te) // 10 :]]
        if cfg.get("t0") or cfg.get("t1"):
            ins = [
                x
                for x in ins
                if (not cfg.get("t0") or x["ts"] >= cfg["t0"]) and (not cfg.get("t1") or x["ts"] <= cfg["t1"])
            ]
        elif cfg["window"] == "auto" and sw.get("off"):
            # leave out the time between a detected switch-off and the next switch-on (or the end): the jammer is off and
            # the aircraft still affected are recovering. Everything else stays, subject to --active-only; a switch that
            # was not detected (a gradual start, few aircraft) then costs nothing.
            on, off = sorted(sw.get("on", [])), sorted(sw["off"])
            gaps = [(a, next((x for x in on if x > a), math.inf)) for a in off]
            ins = [x for x in ins if not any(a < x["now"] < b for a, b in gaps)]
        ins = [x for x in ins if x["affected"] >= cfg["active_only"]]
        for x in ins[cfg["offset"] :: cfg["stride"]]:
            for r in x["rows"]:
                if r["alt"] is None or r["alt"] < cfg["min_alt"] or r.get("src") == "mlat":
                    continue
                jw = cfg.get("jam_window")
                if (
                    jw
                    and r["y"]
                    and r.get("since") is not None
                    and r["since"] > jw
                    and (r.get("until") is None or r["until"] > jw)
                ):
                    continue
                R.append(
                    (
                        f"{fi}|{r['hex']}",
                        r["lat"],
                        r["lon"],
                        max(r["alt"], 1),
                        r["y"],
                        CLS.get(r.get("cls"), 2) if cfg["classes"] else 0,
                        r.get("src", "adsb"),
                        r.get("gap") or 0,
                        r.get("dalt") or 0,
                        -1 if r.get("clo") is None else r["clo"],
                        x["now"],
                        int(bool(r.get("lag")) and not cfg["keep_lag"]),
                        CLS.get(r.get("cls"), 2),
                    )
                )
    return R, lags, L, X


def bins_for(glat, glon, hs, lat, lon, alt, vis=None, no_horizon=False, u=None):
    """Combined (distance, bearing, horizon-fraction) bin per cell x row, uint16."""
    d, b = dist_bearing(glat, glon, lat, lon)
    db = np.clip(np.searchsorted(DEDGE, d, side="right") - 1, 0, DN - 1)
    bb = np.minimum((b / (360 / BN)).astype(np.int32), BN - 1)
    if no_horizon:
        ub = np.zeros(d.shape, np.int32)
    else:
        if u is None:
            u = d / (K * (np.sqrt(alt)[None, :] + np.sqrt(np.asarray(hs, np.float32)).reshape(-1, 1)))
        ub = np.searchsorted(UE, u, side="left")
        if vis is not None:
            ub[~vis] = UN - 1
    return ((db * BN + bb) * UN + ub).astype(np.uint16)


def hist(idx, chunk=128):
    """Counts per (cell, distance bin, bearing bin, horizon bin), built a few cells at a time to keep memory down."""
    G = idx.shape[0]
    nb = DN * BN * UN
    out = np.empty((G, DN, BN, UN), np.float32)
    for i in range(0, G, chunk):
        ix = idx[i : i + chunk]
        g = ix.shape[0]
        flat = (np.arange(g, dtype=np.int64)[:, None] * nb + ix).ravel()
        out[i : i + g] = np.bincount(flat, minlength=g * nb).reshape(g, DN, BN, UN)
    return out


def terrain_u(k, cells, lat, lon, alt):
    """Horizon fraction over terrain (terrain.horizon_fraction) of rows seen from grid cells `cells`, for source-height option k: (cells, rows)."""
    import terrain as T

    return T.horizon_fraction(
        A["psi"][k][cells],
        A["at"][k][cells],
        A["GL"][cells],
        A["GO"][cells],
        A["hs"][k][cells] / 3.28084,
        lat,
        lon,
        alt / 3.28084,
    )


def raw_u(k, cell, lat, lon, alt):
    """Horizon fraction of rows seen from the centre of one cell with its own, unsmoothed terrain horizon: the view of a
    simulated jammer standing at one spot."""
    import terrain as T

    if (k, cell) not in A["raw"]:
        A["raw"][(k, cell)] = T.horizon_tables(
            A["dem"],
            A["GL"][[cell]],
            A["GO"][[cell]],
            A["hs"][k][[cell]] / 3.28084,
            near_km=A["near"],
            with_range=True,
        )
    ps, at = A["raw"][(k, cell)]
    return T.horizon_fraction(
        ps, at, A["GL"][[cell]], A["GO"][[cell]], A["hs"][k][[cell]] / 3.28084, lat, lon, alt / 3.28084
    )[0]


def index_rows(k, cells, lat, lon, alt, chunk=400):
    """Bins of rows (lat, lon, alt) as seen from grid cells `cells` (indices), for source-height option k."""
    out = np.empty((len(cells), len(lat)), np.uint16)
    for i in range(0, len(cells), chunk):
        c = cells[i : i + chunk]
        vis = u = None
        if A["psi"] is not None and A["at"] is None:
            import terrain as T

            vis = T.visible(
                A["psi"][k][c], A["GL"][c], A["GO"][c], A["hs"][k][c] / 3.28084, lat, lon, alt / 3.28084
            )
        elif A["psi"] is not None:
            u = terrain_u(k, c, lat, lon, alt)
        out[i : i + chunk] = bins_for(
            A["GL"][c], A["GO"][c], A["hs"][k][c], lat, lon, alt, vis, A["nohor"], u
        )
    return out


def setup(cfg):
    if A.get("cfg") == cfg:
        return
    A.clear()
    A["cfg"] = cfg
    R, A["lags"], A["L"], A["sw"] = load_rows(cfg)
    if not R:
        sys.exit("no rows")
    S, N, W, E = cfg["grid"]
    st = cfg["step"]
    lats = np.round(np.arange(S, N + 1e-9, st), 4)
    lons = np.round(np.arange(W, E + 1e-9, st), 4)
    la, lo = np.meshgrid(lats, lons, indexing="ij")
    A["GL"], A["GO"] = la.ravel(), lo.ravel()
    G = len(A["GL"])
    allc = np.arange(G)
    cs = cfg["coarse"]
    ii, jj = np.meshgrid(np.arange(len(lats)), np.arange(len(lons)), indexing="ij")
    pi = np.minimum(ii // cs * cs + cs // 2, len(lats) - 1)
    pj = np.minimum(jj // cs * cs + cs // 2, len(lons) - 1)
    A["parent"] = (pi * len(lons) + pj).ravel()
    A["coarse"] = np.unique(A["parent"])
    A["nc"] = 3 if cfg["classes"] else 1
    A["psi"] = A["at"] = None
    A["nohor"] = cfg["family"] == "distance"
    if cfg.get("terrain"):
        import terrain as T

        dem = T.load_dem(cfg["terrain"])
        if cfg.get("terrain_hard"):
            z = (
                T.cell_top(dem, A["GL"], A["GO"], cfg["step"])
                if cfg.get("terrain_top", True)
                else T.elevation(dem, A["GL"], A["GO"])
            )
            A["hs"] = [(np.maximum(z, 0) * 3.28084 + cfg["agl"]).astype(np.float32)]
            A["psi"] = [T.horizon_tables(dem, A["GL"], A["GO"], A["hs"][0] / 3.28084)]
        else:
            # the antenna stands --agl above the average ground round the candidate, or higher by each --terrain-heights value
            # (a transmitter on a hill top): both change slowly from cell to cell, where a single cell's own height does not
            near = cfg.get("terrain_near", 10.0)
            z = T.ground_around(dem, A["GL"], A["GO"], max(near, cfg["step"] * 55.6))
            A["hs"] = [
                (np.maximum(z, 0) * 3.28084 + cfg["agl"] + h).astype(np.float32)
                for h in cfg.get("terrain_heights", [0.0])
            ]
            # the fit uses each cell's horizon averaged over its neighbours; a simulated jammer gets the horizon of one
            # exact spot (raw_tables): the fit's terrain is then as approximate against the simulated truth as against the real one
            A["dem"] = dem
            A["near"] = near
            A["raw"] = {}
            sm = cfg.get("terrain_smooth", 1)
            A["psi"] = []
            A["at"] = []
            for h in A["hs"]:
                ps, at = T.horizon_tables(dem, A["GL"], A["GO"], h / 3.28084, near_km=near, with_range=True)
                A["psi"].append(T.smooth_tables(ps, len(lats), len(lons), sm) if sm else ps)
                A["at"].append(T.smooth_tables(at, len(lats), len(lons), sm) if sm else at)
    else:
        A["hs"] = [np.full(G, h, np.float32) for h in cfg["heights"]]
    lat = np.array([r[1] for r in R], np.float32)
    lon = np.array([r[2] for r in R], np.float32)
    alt = np.array([r[3] for r in R], np.float32)
    # rows that no candidate can reach are pooled as "always outside"
    near = np.ones(len(R), bool)
    if not A["nohor"]:
        near[:] = False
        for k in range(len(A["hs"])):
            for i in range(0, G, 400):
                near |= ((index_rows(k, allc[i : i + 400], lat, lon, alt) % UN) < UN - 1).any(0)
    y = np.array([r[4] for r in R]) > 0
    cls = np.array([r[5] for r in R], np.int8)
    lag = np.array([r[11] for r in R]) > 0
    far = ~near & ~lag
    keys = np.array([r[0] for r in R])
    A["far_n"] = [int((far & (cls == c)).sum()) for c in range(A["nc"])]
    A["far_k"] = [int((far & y & (cls == c)).sum()) for c in range(A["nc"])]
    A["far_ac"] = [
        np.unique(keys[far & (cls == c)], return_counts=True)[1] for c in range(A["nc"])
    ]  # rows per far aircraft
    A["n_all"] = len(R)
    A["k_all"] = int(y.sum())
    A["ids"], A["inv"] = np.unique(np.array([r[0] for r in R])[near], return_inverse=True)
    A["lat"], A["lon"], A["alt"], A["y"], A["cls"], A["lag"] = (
        lat[near],
        lon[near],
        alt[near],
        y[near],
        cls[near],
        lag[near],
    )
    A["src"] = np.array([r[6] for r in R])[near]
    A["gap"] = np.array([r[7] for r in R], np.float32)[near]
    A["dalt"] = np.array([r[8] for r in R], np.float32)[near]
    A["clo"] = np.array([r[9] for r in R], np.float32)[near]
    A["t"] = np.array([r[10] for r in R])[near]
    A["cls_raw"] = np.array([r[12] for r in R], np.int8)[
        near
    ]  # type class of every row, whether or not --classes is on
    o = np.lexsort((A["t"], A["inv"]))
    nxt = np.full(len(o), -1)
    same = A["inv"][o[1:]] == A["inv"][o[:-1]]
    nxt[o[:-1][same]] = o[1:][same]
    A["nxt"] = nxt
    prv = np.full(len(nxt), -1)
    has = nxt >= 0
    prv[nxt[has]] = np.where(has)[0]
    A["prv"] = prv
    # for the pattern tests on entries and exits: rows of each instant, and each aircraft's rows in time order
    tu, A["tid"] = np.unique(A["t"], return_inverse=True)
    A["tu"] = tu
    so = np.argsort(A["tid"], kind="stable")
    A["byt"] = np.split(so, np.cumsum(np.bincount(A["tid"], minlength=len(tu)))[:-1])
    first = np.r_[True, A["inv"][o[1:]] != A["inv"][o[:-1]]]
    gs = np.maximum.accumulate(np.where(first, np.arange(len(o)), 0))
    last = np.r_[first[1:], True]
    ge = np.minimum.accumulate(np.where(last, np.arange(len(o)), len(o))[::-1])[::-1]
    A["ord"] = (o, gs, ge)
    A["idx"] = [index_rows(k, allc, A["lat"], A["lon"], A["alt"]) for k in range(len(A["hs"]))]
    A["combos"] = make_combos(cfg)
    A["sec1"], A["sec2"] = make_sectors(cfg["shadow"])
    A["trans"] = (
        cfg.get("transitions", "none") if A["psi"] is None else "none"
    )  # not with --terrain (a hard line of sight has no edge distance)
    A["lag_hi"] = float(np.quantile(A["lags"], 0.9)) if len(A["lags"]) >= 10 else 70.0
    A["real"] = {
        "y": A["y"],
        "keep": ~A["lag"],
        "moved": None,
        "far_k": A["far_k"],
        "br": find_brackets(A["y"], A.setdefault("br_n", {}), ~A["lag"]),
    }


_PD = np.radians(np.arange(0, 360, 5))
_PC, _PS = np.cos(_PD)[:, None], np.sin(_PD)[:, None]


def jammed_before_after(y):
    """For every row: how many rows of the same aircraft are affected before it, and after it."""
    o, gs, ge = A["ord"]
    yo = y[o].astype(np.int64)
    c = np.cumsum(yo)
    base = c[gs] - yo[gs]
    bo = c - yo - base
    ao = (c[ge] - base) - bo - yo
    before = np.empty(len(y), np.int64)
    after = np.empty(len(y), np.int64)
    before[o] = bo
    after[o] = ao
    return before, after


def surrounded(h, y, keep, pos=None, shift=0.0, k=2, tol_ft=2000.0):
    """How far (NM) row h lies inside the hull of the other aircraft affected at its altitude or lower (+ tol_ft), after
    dropping the k-1 outermost of them in every direction. Positive: jammed aircraft with no better view of the jammer
    than this one lie on every side of it, so it is inside the footprint whatever its own state says.
    shift = 0 takes the aircraft jammed at the same instant; shift = +150 those jammed 150 s later, -150 earlier (the
    nearest instant in the data). Rows flagged as recovery lag do not count (those aircraft may already have left).
    No jammer position is needed."""
    ti = int(A["tid"][h])
    if shift > 0:
        ti = min(int(np.searchsorted(A["tu"], A["t"][h] + shift)), len(A["tu"]) - 1)
    elif shift < 0:
        ti = max(int(np.searchsorted(A["tu"], A["t"][h] + shift, side="right")) - 1, 0)
    m = A["byt"][ti]
    m = m[y[m] & keep[m] & (A["inv"][m] != A["inv"][h]) & (A["alt"][m] <= A["alt"][h] + tol_ft)]
    if len(m) < k:
        return -999.0
    la, lo = A["lat"][m], A["lon"][m]
    if pos is not None and len(pos[0]):  # simulated events: jammed rows carry the simulated position error
        q = np.minimum(np.searchsorted(pos[0], m), len(pos[0]) - 1)
        hit = pos[0][q] == m
        la = np.where(hit, pos[1][q], la)
        lo = np.where(hit, pos[2][q], lo)
    dx = (lo - A["lon"][h]) * 60 * math.cos(math.radians(float(A["lat"][h])))
    dy = (la - A["lat"][h]) * 60
    return float(np.partition(_PC * dx[None, :] + _PS * dy[None, :], len(m) - k, axis=1)[:, len(m) - k].min())


def find_brackets(y, counts=None, keep=None, pos=None):
    """Entries and exits in a label vector, as brackets the jammer's edge should lie inside.
    Entry: an aircraft healthy in two rows running, then affected in two running (rows no more than 100 s apart). The
      edge was crossed between the last healthy row (outside) and the first affected row (inside).
    Exit (only with --transitions both): affected in two rows running, then healthy in two. Receivers recover some time
      after leaving, so the bracket runs from the first healthy row (outside) back to the last affected row at least the
      90th-percentile recovery lag earlier (inside). It is wider than an entry's and so says less.
      With --entry-back N the bracket starts up to N healthy rows earlier: receivers take time to fail (at switch-ons
      63% fail within one 16 s snapshot and 22% take 16 to 100 s), so the crossing can precede the last healthy row.
    Entries within -120..+180 s of a detected switch-on, and exits within -60..+300 s of a switch-off, are left out: the
    aircraft did not cross anything, the jammer changed.
    Pattern tests (--entry-filter pattern, the default; they need no jammer position). Most entries and exits are not
    edge crossings: on 9 Nov 2026 the fitted edge explained 54 of 136, and these two tests kept 69 of which it explained 52.
      repeat      an entry counts only if the aircraft was not affected in any earlier row, an exit only if it is not
                  affected in any later row: a receiver that drops in and out inside the footprint crosses nothing
      surrounded  an entry is dropped if the last healthy row lies inside the hull of other aircraft jammed at that
                  instant at its altitude or lower (surrounded()): it was already inside. An exit likewise at its first
                  healthy row: it recovered while still inside.
      together    the same test against the aircraft jammed 150 s later (entries) or earlier (exits). When a jammer
                  starts, stops or changes power, aircraft all over the footprint change state within a few minutes:
                  each is surrounded by the others. An aircraft crossing a steady edge is on the rim of them. This
                  catches starts and stops the labeller's count-based detector missed.
    Returns None, or (outside row, inside row, steps spanned, kind 0 = entry / 1 = exit) and counts. `counts`, if given,
    receives the counts even when nothing is found."""
    if A.get("trans", "none") == "none":
        return None
    t, nxt, prv = A["t"], A["nxt"], A["prv"]
    ok = lambda a, b: (a >= 0) & (b >= 0) & (np.abs(t[np.maximum(b, 0)] - t[np.maximum(a, 0)]) <= 100)
    i = np.where(nxt >= 0)[0]
    j = nxt[i]
    pi, nj = prv[i], nxt[j]
    stable = ok(i, j) & ok(pi, i) & ok(j, nj)
    ent = stable & ~y[i] & y[j] & ~y[np.maximum(pi, 0)] & y[np.maximum(nj, 0)]
    tm = (t[i] + t[j]) / 2
    near = lambda tt, sw, lo, hi: (
        np.array([any(lo <= x - s <= hi for s in sw) for x in tt], bool)
        if len(sw)
        else np.zeros(len(tt), bool)
    )
    e_sw = near(tm[ent], A["sw"]["on"], -120, 180)
    n = {
        "entries": 0,
        "entries_at_switch_on": int(e_sw.sum()),
        "exits": 0,
        "exits_at_switch_off": 0,
        "exits_too_short": 0,
    }
    pat = A["cfg"].get("entry_filter", "none") == "pattern"
    out, inn, span, kind = [], [], [], []
    back = A["cfg"].get("entry_back", 0)
    if pat:
        if keep is None:
            keep = np.ones(len(y), bool)
        before, after = jammed_before_after(y)
        n.update(
            {
                "entries_repeat": 0,
                "entries_surrounded": 0,
                "entries_together": 0,
                "exits_repeat": 0,
                "exits_surrounded": 0,
                "exits_together": 0,
            }
        )
    for a, b in zip(i[ent][~e_sw], j[ent][~e_sw]):
        if pat and before[a] > 0:
            n["entries_repeat"] += 1
            continue
        if pat and surrounded(a, y, keep, pos) > 0:
            n["entries_surrounded"] += 1
            continue
        if pat and surrounded(a, y, keep, pos, 150.0) > 0:
            n["entries_together"] += 1
            continue
        # --entry-back: a receiver takes time to fail, so the crossing may have come before the last healthy row
        r, steps = a, 1
        while steps <= back and prv[r] >= 0 and not y[prv[r]] and t[r] - t[prv[r]] <= 100:
            r, steps = prv[r], steps + 1
        out.append(r)
        inn.append(b)
        span.append(steps)
        kind.append(0)
        n["entries"] += 1
    if A["trans"] == "both":
        ex = stable & y[i] & ~y[j] & y[np.maximum(pi, 0)] & ~y[np.maximum(nj, 0)]
        x_sw = near(tm[ex], A["sw"]["off"], -60, 300)
        n["exits_at_switch_off"] = int(x_sw.sum())
        for a, b in zip(i[ex][~x_sw], j[ex][~x_sw]):
            # the receiver recovered somewhere between rows a and b, up to lag_hi after the aircraft left: the aircraft was
            # still inside at any affected row at least lag_hi before a
            r, steps = a, 1
            while r >= 0 and y[r] and t[a] - t[r] < A["lag_hi"] and prv[r] >= 0 and t[r] - t[prv[r]] <= 100:
                r, steps = prv[r], steps + 1
            if r < 0 or not y[r] or t[a] - t[r] < A["lag_hi"]:
                n["exits_too_short"] += 1
                continue
            if any(t[r] - 60 <= sw <= t[b] for sw in A["sw"]["off"]):
                n["exits_at_switch_off"] += 1
                continue
            if pat and after[b] > 0:
                n["exits_repeat"] += 1
                continue
            if pat and surrounded(b, y, keep, pos) > 0:
                n["exits_surrounded"] += 1
                continue
            if pat and surrounded(b, y, keep, pos, -150.0) > 0:
                n["exits_together"] += 1
                continue
            out.append(b)
            inn.append(r)
            span.append(steps)
            kind.append(1)
            n["exits"] += 1
    if counts is not None:
        counts.update(n)
    if not out:
        return None
    return np.array(out), np.array(inn), np.array(span, float), np.array(kind), n


def unexplained(p):
    """How many of the real entries and exits the model with parameters p does not explain (the floor beats the edge)."""
    key = (p["cell"], p["combo"])
    if A.get("unexp", (None,))[0] != key:
        br = A["real"]["br"]
        n = [0, 0]
        if br is not None:
            B = trans_scores(np.array([p["cell"]]), A["real"], detail=p["combo"])[0]
            bad = B <= A["cfg"]["entry_floor"] * br[2]
            n = [int((bad & (br[3] == k)).sum()) for k in (0, 1)]
        A["unexp"] = (key, n)
    return A["unexp"][1]


def sim_brackets(y, w, p, rng, keep=None, pos=None):
    """Brackets of simulated labels, plus as many unexplained ones as the real event has. In real events many entries and
    exits are not explained by the fitted edge (receivers that drop in and out; 44 of 66 entries on 9 Nov 2026). The
    simulated aircraft do not do that, so brackets are planted at random on row pairs inside the simulated footprint:
    without them the simulated transition term would be much cleaner than the real one."""
    br = find_brackets(y, None, keep, pos)
    if A["trans"] == "none":
        return None
    nat = [0, 0]  # simulated brackets the edge does not explain (flicker, lag, delays)
    if br is not None:
        Bn = trans_scores(np.array([p["cell"]]), {"br": br}, detail=p["combo"])[0]
        bad = Bn <= A["cfg"]["entry_floor"] * br[2]
        nat = [int((bad & (br[3] == k)).sum()) for k in (0, 1)]
    n0, n1 = (int(rng.poisson(max(0, k - m))) for k, m in zip(unexplained(p), nat))
    t, nxt, prv = A["t"], A["nxt"], A["prv"]
    c = np.where((nxt >= 0) & (w > 0.5))[0]
    c = c[(w[nxt[c]] > 0.5) & (t[nxt[c]] - t[c] <= 100)]
    out, inn, span, kind = ([], [], [], []) if br is None else [list(x) for x in br[:4]]
    cnt = dict(br[4]) if br is not None else {"entries": 0, "exits": 0}
    cnt["planted"] = 0
    if len(c):
        for i in c[rng.integers(0, len(c), n0)]:
            r, steps = i, 1
            while steps <= A["cfg"].get("entry_back", 0) and prv[r] >= 0 and t[r] - t[prv[r]] <= 100:
                r, steps = prv[r], steps + 1
            out.append(r)
            inn.append(nxt[i])
            span.append(float(steps))
            kind.append(0)
            cnt["planted"] += 1
        for i in c[rng.integers(0, len(c), n1)] if A["trans"] == "both" else []:
            r, steps = i, 1
            while t[i] - t[r] < A["lag_hi"] and prv[r] >= 0 and t[r] - t[prv[r]] <= 100:
                r, steps = prv[r], steps + 1
            out.append(nxt[i])
            inn.append(r)
            span.append(float(steps))
            kind.append(1)
            cnt["planted"] += 1
    if not out:
        return None
    return np.array(out), np.array(inn), np.array(span, float), np.array(kind), cnt


def bracket_gain(p, lab):
    """Score the entries and exits gain over the floor under parameters p, and how many of them the edge explains."""
    br = lab.get("br")
    if br is None:
        return 0.0, 0
    B = trans_scores(np.array([p["cell"]]), lab, detail=p["combo"])[0]
    fl = A["cfg"]["entry_floor"] * br[2]
    return float((np.log(B + fl) - np.log(fl)).sum()), int((B > fl).sum())


def _soft(d, D, kap):
    return 1 / (1 + np.exp(np.clip(kap * np.log(np.maximum(d, 0.1) / np.maximum(D, 0.1)), -60, 60)))


def trans_scores(cells, lab, detail=None):
    """Score of the entries and exits for every model at grid cells `cells`: (models, cells), or None.
    For one bracket the score is log(B + floor x steps), where B is the model's signal weight at the inside row minus
    that at the outside row (not below 0): the chance that this aircraft's edge lies between the two rows. The weight is
    the model's (horizon x power limit) with each hard edge blurred by --entry-blur (a fraction of distance), because
    the edge is not at the same distance for every aircraft and direction. The floor (--entry-floor per row step) is
    for entries the model does not explain (a receiver that held out, the background), so one bracket can cost at most
    about log(1 / floor). The shares and the sector do not enter: the aircraft is known to be susceptible."""
    br = lab.get("br")
    if br is None:
        return None
    ro, ri, span, kind, _ = br
    kb = 1.702 / A["cfg"].get("entry_blur", 0.03)
    fl = A["cfg"].get("entry_floor", 0.02) * span
    rr = np.concatenate([ro, ri])
    lat, lon = A["lat"][rr].copy(), A["lon"][rr].copy()
    sq = np.sqrt(A["alt"][rr])
    if lab.get("moved") is not None and len(
        lab["moved"][0]
    ):  # simulated events: jammed rows carry the simulated position error
        mr, mla, mlo = lab["moved"]
        pos = np.minimum(np.searchsorted(mr, rr), len(mr) - 1)
        hit = mr[pos] == rr
        lat[hit] = mla[pos[hit]]
        lon[hit] = mlo[pos[hit]]
    d, _ = dist_bearing(A["GL"][cells], A["GO"][cells], lat, lon)
    d = d.astype(np.float64)
    n = len(ro)
    H, P = {}, {}
    T = np.empty((len(A["combos"]), len(cells)))
    for ci, (R, kap, e, h) in enumerate(A["combos"]):
        if (e, h) not in H:
            H[(e, h)] = (
                1.0
                if e is None
                else _soft(d, UE[e] * K * (sq[None, :] + np.sqrt(A["hs"][h][cells])[:, None]), kb)
            )
        if (R, kap) not in P:
            P[(R, kap)] = 1.0 if math.isinf(R) else _soft(d, R, kb if math.isinf(kap) else kap)
        w = H[(e, h)] * P[(R, kap)]
        if np.isscalar(w):
            T[ci] = np.log(fl).sum()
            continue
        if detail == ci:
            return np.maximum(w[:, n:] - w[:, :n], 0)
        T[ci] = np.log(np.maximum(w[:, n:] - w[:, :n], 0) + fl).sum(1)
    return T


def hists(cells, lab):
    """Cumulative (over horizon fraction) histograms of rows and of affected rows for grid cells `cells`: [height][class] -> (cells, DN, BN, UN)."""
    rows = np.where(lab["keep"])[0]
    y = lab["y"][rows]
    cl = A["cls"][rows]
    CN, CK = [], []
    for k in range(len(A["hs"])):
        ix = A["idx"][k][np.ix_(cells, rows)]
        if lab["moved"] is not None:
            mr, mla, mlo = lab["moved"]
            pos = np.searchsorted(rows, mr)
            ok = (pos < len(rows)) & (rows[np.minimum(pos, len(rows) - 1)] == mr)
            if ok.any():
                ix[:, pos[ok]] = index_rows(k, cells, mla[ok], mlo[ok], A["alt"][mr[ok]])
        cn, ck = [], []
        for c in range(A["nc"]):
            m = cl == c
            n = hist(ix[:, m])
            kk = hist(ix[:, m & y])
            np.cumsum(n, -1, out=n)
            np.cumsum(kk, -1, out=kk)
            cn.append(n)
            ck.append(kk)
        CN.append(cn)
        CK.append(ck)
    return CN, CK


def make_combos(cfg):
    """(R NM or inf, kappa or inf, e index into UE or None for no horizon, source-height index)."""
    fam = cfg["family"]
    nh = len(A["hs"])
    out = []
    ei = lambda e: int(np.argmin(np.abs(UE - e)))
    if fam in ("all", "edge"):
        out += [(math.inf, math.inf, ei(e), h) for e in cfg["edges"] for h in range(nh)]
    if fam in ("all", "distance"):
        for R in sorted(
            {float(DEDGE[np.argmin(np.abs(np.log(DEDGE / r)))]) for r in cfg["reach"]}
        ):  # snapped to distance-bin edges
            for kap in cfg["kappas"]:
                if fam == "distance":
                    out.append((R, kap, None, 0))
                elif R <= 60:
                    out.append((R, kap, ei(1.0), 0))
                else:
                    out += [(R, kap, ei(e), h) for e in cfg["edges_mixed"] for h in range(nh)]
    return out


def make_sectors(shadow):
    """Sectors as (start bin, width in bins); (0, 0) = none. Coarse set for every model, fine set for the best few."""
    if not shadow:
        return [(0, 0)], [(0, 0)]
    return (
        [(0, 0)] + [(a, 8) for a in range(0, BN, 3)],
        [(0, 0)] + [(a, w) for a in range(BN) for w in (4, 6, 8, 12)],
    )


def solve(k, n, w, bg):
    """Share s maximising sum k log p + (n - k) log(1 - p), p = bg + (1 - bg) s w. k, n: (..., J); w: (J,); bg: (G, 1).
    The log-likelihood is concave in s, so its derivative has one sign change: Newton steps kept inside a shrinking
    bracket (bisection when a step leaves it)."""
    c = (1 - bg)[..., None]
    b3 = bg[..., None]
    cw = c * w
    lo = np.full(k.shape[:-1], 1e-4)
    hi = np.full(k.shape[:-1], 0.9999)
    s = np.clip(k.sum(-1) / np.maximum((n * cw).sum(-1), 1e-9), 0.02, 0.98)
    for _ in range(9):
        p = np.clip(b3 + cw * s[..., None], 1e-6, 1 - 1e-6)
        g = ((k / p - (n - k) / (1 - p)) * cw).sum(-1)
        h = -((k / p**2 + (n - k) / (1 - p) ** 2) * cw**2).sum(-1)
        up = g > 0
        lo = np.where(up, s, lo)
        hi = np.where(up, hi, s)
        t = s - g / np.minimum(h, -1e-12)
        s = np.where((t > lo) & (t < hi), t, (lo + hi) / 2)
    p = np.clip(b3 + cw * s[..., None], 1e-4, 1 - 1e-4)
    return s, (k * np.log(p) + (n - k) * np.log(1 - p)).sum(-1)


def weights(R, kap):
    """Weight of each distance bin. Reach values are bin edges (make_combos snaps them), so a step cuts exactly at R."""
    if math.isinf(R):
        return np.ones(DN)
    if math.isinf(kap):
        return (DEDGE[1:] <= R * 1.0001).astype(float)
    return 1 / (1 + (DCEN / R) ** kap)


def sector_sums(X, secs):
    """X: (G, J, BN) -> (G, S, J): sum over the bearing bins of each sector (circular)."""
    C = np.concatenate([np.zeros(X.shape[:2] + (1,)), np.cumsum(X, -1)], -1)
    tot = C[..., -1]
    out = np.empty((X.shape[0], len(secs), X.shape[1]))
    for j, (a, w) in enumerate(secs):
        hi = a + w
        out[:, j] = C[..., hi] - C[..., a] if hi <= BN else (tot - C[..., a]) + C[..., hi - BN]
    return out


def eval_combo(ci, CN, CK, far_k, secs, cells=None, T=None):
    """Log-likelihood (G, S) of one model at each cell and sector, with its parameters. CN, CK: [hs][class] cumulative histograms."""
    R, kap, e, h = A["combos"][ci]
    w = weights(R, kap)
    ins = w >= 0.02
    j = UN - 1 if e is None else e
    sl = slice(None) if cells is None else cells
    hard = math.isinf(R)
    LL = 0
    par = []
    Nin = [CN[h][c][sl][:, :, :, j] for c in range(A["nc"])]
    Kin = [CK[h][c][sl][:, :, :, j] for c in range(A["nc"])]
    n_out = sum(
        CN[h][c][sl][:, :, :, -1].sum((1, 2)) - Nin[c][:, ins].sum((1, 2)) + A["far_n"][c]
        for c in range(A["nc"])
    )
    k_out = sum(
        CK[h][c][sl][:, :, :, -1].sum((1, 2)) - Kin[c][:, ins].sum((1, 2)) + far_k[c] for c in range(A["nc"])
    )
    bg = np.clip(k_out / np.maximum(n_out, 1), 1e-4, 0.3)
    LL = (k_out * np.log(bg) + (n_out - k_out) * np.log(1 - bg))[:, None]
    if T is not None:
        LL = LL + T[ci][sl][:, None]
    # distance bins with nearly the same weight are merged (16 levels): the solve only needs counts per weight
    lev = np.round(w[ins] * 15).astype(int)
    st = np.r_[0, np.where(np.diff(lev) != 0)[0] + 1]
    wl = np.array([w[ins][i:j].mean() for i, j in zip(st, np.r_[st[1:], len(lev)])])
    for c in range(A["nc"]):
        n, k = Nin[c][:, ins].astype(np.float64), Kin[c][:, ins].astype(np.float64)
        if hard:
            n, k, ww = n.sum(1, keepdims=True), k.sum(1, keepdims=True), np.ones(1)
        else:
            n, k, ww = np.add.reduceat(n, st, axis=1), np.add.reduceat(k, st, axis=1), wl
        nt, kt = n.sum(-1)[:, None, :], k.sum(-1)[:, None, :]
        if len(secs) == 1:
            ns = np.zeros((n.shape[0], 1, n.shape[1]))
            ks = ns
        else:
            ns, ks = sector_sums(n, secs), sector_sums(k, secs)
        sm, lm = solve(kt - ks, nt - ns, ww, bg[:, None])
        ss, ls = solve(ks, ns, ww, bg[:, None])
        LL = LL + lm + ls
        par.append((sm, ss))
    return LL, bg, par


def profile_cells(CN, CK, far_k, T=None):
    """Profile every model at every cell of a cell set. Returns best LL, best model, best sector (index into sec2), and
    the best LL of the horizon-limited and power-limited families."""
    G = CN[0][0].shape[0]
    nco = len(A["combos"])
    L1 = np.empty((nco, G))
    S1 = np.zeros((nco, G), np.int32)
    for ci in range(nco):
        LL, _, _ = eval_combo(ci, CN, CK, far_k, A["sec1"], T=T)
        S1[ci] = LL.argmax(1)
        L1[ci] = LL.max(1)
    best = L1.max(0)
    arg_c = L1.argmax(0)
    arg_s = np.array([A["sec2"].index(A["sec1"][S1[c, g]]) for g, c in enumerate(arg_c)], np.int32)
    L2 = L1.copy()
    if len(A["sec2"]) > 1:
        top = np.argsort(-L1, 0)[:3]  # the 3 best models at each cell, refined over all sectors
        for ci in np.unique(top):
            cells = np.where((top == ci).any(0))[0]
            LL, _, _ = eval_combo(int(ci), CN, CK, far_k, A["sec2"], cells, T)
            m = LL.max(1)
            L2[ci, cells] = np.maximum(L2[ci, cells], m)
            up = m > best[cells]
            best[cells[up]] = m[up]
            arg_c[cells[up]] = ci
            arg_s[cells[up]] = LL.argmax(1)[up]
    fam = np.array([math.isinf(c[0]) for c in A["combos"]])
    return (
        best,
        arg_c,
        arg_s,
        (L2[fam].max(0) if fam.any() else None),
        (L2[~fam].max(0) if (~fam).any() else None),
    )


def fit(lab, extra=(), margin=None):
    """Coarse grid first, then every cell near the coarse cells within `margin` of the best (and the cells in `extra`).
    Returns dict: best (G,) log-likelihood (cells not refined carry their coarse cell's value), arg_c, arg_s, exact (bool),
    fam = per-family best LL over the refined cells."""
    G = len(A["GL"])
    co = A["coarse"]
    b, c, sx, _, _ = profile_cells(*hists(co, lab), lab["far_k"], trans_scores(co, lab))
    if margin is None:
        margin = A.get("margin") or max(100.0, 0.1 * abs(float(b.max())))
    sel = co[(b >= b.max() - margin) | (b >= np.sort(b)[-min(12, len(b))])]
    fine = np.union1d(np.where(np.isin(A["parent"], sel))[0], np.asarray(extra, int)).astype(int)
    pos = np.searchsorted(co, A["parent"])
    best = b[pos].copy()
    arg_c = c[pos].copy()
    arg_s = sx[pos].copy()
    bf = np.empty(len(fine))
    cf = np.empty(len(fine), int)
    sf = np.empty(len(fine), int)
    fh = fp = None
    for i in range(0, len(fine), 600):  # a few hundred cells at a time: the histograms are large
        sl = slice(i, i + 600)
        bf[sl], cf[sl], sf[sl], h1, p1 = profile_cells(
            *hists(fine[sl], lab), lab["far_k"], trans_scores(fine[sl], lab)
        )
        if h1 is not None:
            fh = h1 if fh is None else np.concatenate([fh, h1])
        if p1 is not None:
            fp = p1 if fp is None else np.concatenate([fp, p1])
    best[fine], arg_c[fine], arg_s[fine] = bf, cf, sf
    exact = np.zeros(G, bool)
    exact[fine] = True
    fam = {}
    for name, v in (("horizon_limited", fh), ("power_limited", fp)):
        if v is not None:
            g = int(np.argmax(v))
            fam[name] = {
                "lat": float(A["GL"][fine[g]]),
                "lon": float(A["GO"][fine[g]]),
                "deficit": round(float(bf.max() - v.max()), 1),
            }
    return {"best": best, "arg_c": arg_c, "arg_s": arg_s, "exact": exact, "fam": fam}


def describe(g, ci, si, lab):
    """Parameters of model ci with sector si at grid cell g."""
    R, kap, e, h = A["combos"][ci]
    sec = A["sec2"][si]
    CN, CK = hists(np.array([g]), lab)
    LL, bg, par = eval_combo(ci, CN, CK, lab["far_k"], [(0, 0), sec] if sec != (0, 0) else [(0, 0)])
    j = 1 if sec != (0, 0) else 0
    out = {
        "lat": float(A["GL"][g]),
        "lon": float(A["GO"][g]),
        "reach_nm": None if math.isinf(R) else round(float(R), 1),
        "kappa": None if math.isinf(kap) else float(kap),
        "edge": None if e is None else float(UE[e]),
        "source_height_ft": None if e is None else round(float(A["hs"][h][g])),
        "sector": None if sec == (0, 0) else [sec[0] * 360 / BN, sec[1] * 360 / BN],
        "bg": float(bg[0]),
        "s": [float(q[0][0, j]) for q in par],
        "s_shadow": [float(q[1][0, j]) for q in par] if sec != (0, 0) else None,
        "combo": int(ci),
        "sec": int(si),
        "cell": int(g),
    }
    if out["reach_nm"]:
        # EIRP for a jammer-to-signal ratio of 20-30 dB at the reach: signal -128.5 dBm, receive gain -10 dBi towards the horizon
        fspl = 96.4 + 20 * math.log10(out["reach_nm"] * 1.852)
        out["implied_eirp_w"] = [round(10 ** ((-128.5 + js + fspl + 10 - 30) / 10), 2) for js in (20, 30)]
    return out


def model_w(p, lat, lon, alt, hfac=None, ripple=None, tcell=None):
    """Per-row signal weight (visible x soft), shadow flag, distance and bearing under parameters p.
    ripple = (reach factor by bearing, edge factor by bearing) as functions of bearing in degrees: used only in simulations,
    for a jammer whose power and horizon differ with direction (which the fitted family does not allow)."""
    d, b = dist_bearing(np.array([p["lat"]]), np.array([p["lon"]]), lat, lon)
    d, b = d[0], b[0]
    rf = 1.0 if ripple is None else ripple[0](b)
    ef = 1.0 if ripple is None else ripple[1](b)
    w = (
        np.ones(len(d))
        if p["reach_nm"] is None
        else (
            (d < p["reach_nm"] * rf).astype(float)
            if p["kappa"] is None
            else 1 / (1 + (d / (p["reach_nm"] * rf)) ** p["kappa"])
        )
    )
    if p["edge"] is not None:
        g = np.array([p["cell"] if tcell is None else tcell])
        k = A["combos"][p["combo"]][3]
        if (
            A["psi"] is not None and A["at"] is not None
        ):  # terrain: the same edge, measured over the terrain horizon
            ah = alt * (1 if hfac is None else hfac)
            vis = (
                terrain_u(k, g, lat, lon, ah)[0] if tcell is None else raw_u(k, int(tcell), lat, lon, ah)
            ) < p["edge"] * ef
        else:
            vis = d < p["edge"] * ef * K * (
                np.sqrt(alt * (1 if hfac is None else hfac)) + math.sqrt(p["source_height_ft"])
            )
            if A["psi"] is not None:
                import terrain as T

                vis &= T.visible(
                    A["psi"][k][g], A["GL"][g], A["GO"][g], A["hs"][k][g] / 3.28084, lat, lon, alt / 3.28084
                )[0]
        w = w * vis
    sh = np.zeros(len(d), bool) if p["sector"] is None else (((b - p["sector"][0]) % 360) < p["sector"][1])
    return w, sh, d, b


def row_u(p, d):
    """Horizon fraction of every row under parameters p (over terrain if the fit used it)."""
    if A["psi"] is not None and A["at"] is not None:
        return terrain_u(A["combos"][p["combo"]][3], np.array([p["cell"]]), A["lat"], A["lon"], A["alt"])[0]
    return d / (K * (np.sqrt(A["alt"]) + math.sqrt(p["source_height_ft"] or 0)))


def tables(p):
    keep = A["real"]["keep"]
    w, sh, d, b = model_w(p, A["lat"], A["lon"], A["alt"])
    y = A["y"]
    u = row_u(p, d) if A["at"] is not None else d / (K * np.sqrt(A["alt"]))
    f = lambda m: f"{int((y & m & keep).sum())}/{int((m & keep).sum())}"
    ub = [
        (0, 0.5),
        (0.5, 0.7),
        (0.7, 0.8),
        (0.8, 0.9),
        (0.9, 0.95),
        (0.95, 1.0),
        (1.0, 1.05),
        (1.05, 1.1),
        (1.1, 99),
    ]
    dbn = [0, 20, 40, 60, 80, 100, 130, 160, 200, 250, 1e9]
    names = {v: k for k, v in CLS.items()}
    return {
        "share_by_distance_nm": {
            f"{dbn[i]}-{dbn[i + 1] if dbn[i + 1] < 1e8 else '+'}": f((d >= dbn[i]) & (d < dbn[i + 1]) & ~sh)
            for i in range(len(dbn) - 1)
        },
        "share_by_fraction_of_horizon": {
            f"{a}-{c if c < 99 else '+'}": f((u >= a) & (u < c) & ~sh) for a, c in ub
        },
        "share_within_reach_by_bearing": {
            f"{k}-{k + 30}": f((w > 0.5) & (b >= k) & (b < k + 30)) for k in range(0, 360, 30)
        },
        "share_where_signal_strong_by_class": {
            names[c]: f((w > 0.8) & ~sh & (A["cls"] == c)) for c in range(A["nc"])
        }
        if A["nc"] > 1
        else None,
        "note": "rows within reach of the grid only; rows no candidate can reach are pooled into the background rate",
    }


def flicker(p):
    """Per-row flicker rate: share of rows within reach whose state differs from both the aircraft's previous and next
    row (an isolated blip). Entries and exits change one neighbour only, so they are not counted."""
    w, _, _, _ = model_w(p, A["lat"], A["lon"], A["alt"])
    nxt, t, y = A["nxt"], A["t"], A["y"]
    prv = np.full(len(nxt), -1)
    has = nxt >= 0
    prv[nxt[has]] = np.where(has)[0]
    m = (prv >= 0) & (nxt >= 0) & (w > 0.02)
    i = np.where(m)[0]
    i = i[(t[nxt[i]] - t[i] <= 100) & (t[i] - t[prv[i]] <= 100)]
    return float(np.mean((y[i] != y[prv[i]]) & (y[i] != y[nxt[i]]))) if len(i) else 0.02


def edge_blur(p, default=0.01):
    """Per-aircraft horizon error (as a fraction of the horizon) implied by how many approaching aircraft are affected just
    beyond the fitted edge. With a Gaussian error of sd sigma, the affected share in the band (e, e + 0.06] is s * 0.4 * sigma / 0.06."""
    if p["edge"] is None:
        return default
    keep = A["real"]["keep"]
    w, sh, d, _ = model_w(p, A["lat"], A["lon"], A["alt"])
    u = row_u(p, d)
    e = p["edge"]
    pw = (
        np.ones(len(d))
        if p["reach_nm"] is None
        else (d < p["reach_nm"]) * 1.0
        if p["kappa"] is None
        else 1 / (1 + (d / p["reach_nm"]) ** p["kappa"])
    )
    nxt = A["nxt"]
    prv = np.full(len(nxt), -1)
    has = nxt >= 0
    prv[nxt[has]] = np.where(has)[0]
    closing = (prv >= 0) & (
        d < d[np.maximum(prv, 0)]
    )  # approaching aircraft only: rows of departing aircraft may be recovery lag
    band = keep & ~sh & closing & (u > e) & (u <= e + 0.06) & (pw > 0.3)
    if band.sum() < 50:
        return default
    s_eff = float((np.array(p["s"])[A["cls"][band]] * pw[band]).mean())
    return float(np.clip((A["y"][band].mean() - p["bg"]) * 0.06 / (0.399 * max(s_eff, 0.05)), 0.005, 0.03))


def draw_pos_error(rng, n_ac, hold):
    """One position error (NM) per aircraft, drawn like the real jammed rows: by dead-reckoning miss, or by gap and phase."""
    aff = np.where(A["y"])[0]
    if not len(aff):
        return np.zeros(n_ac)
    pick = aff[rng.integers(0, len(aff), n_ac)]
    out = np.zeros(n_ac)
    for i, r in enumerate(pick):
        src, clo, gap, dalt = A["src"][r], A["clo"][r], A["gap"][r], A["dalt"][r]
        if src == "dr" and clo >= 0:
            tab = hold and hold["errors_by_closure"].get(str(next(b for b in (1, 3, 8, 1e9) if clo <= b)))
            out[i] = tab[rng.integers(0, len(tab))] if tab else 0.35 * clo * abs(rng.normal())
        else:
            tab = None
            if hold:
                gb = min((180, 360, 720, 1080, 1440), key=lambda g: abs(g - gap))
                tab = hold["errors"]["hermite"].get(str(gb), {}).get("level" if dalt < 1500 else "vert")
            out[i] = (
                tab[rng.integers(0, len(tab))] * max(1.0, gap / 1440)
                if tab
                else abs(rng.normal()) * (0.002 if dalt < 1500 else 0.008) * gap
            )  # hold-out covers gaps to 24 min
    return out


def draw_ripple(rng, rip_db, rip_edge):
    """A jammer that is not the same in every direction: power varies with bearing by a first and second harmonic whose
    amplitudes have sd rip_db dB each (reach goes as the square root of power), and the horizon fraction by a first
    harmonic whose amplitude has sd rip_edge. At any one bearing the sd is the amplitude sd / sqrt(2): 1.4% of the
    horizon for the default 0.02. Smooth and constant in time: narrow obstructions and changes during the event are not covered."""
    a1, a2 = rng.normal(0, rip_db, 2)
    f1, f2, f3 = rng.random(3) * 360
    be = rng.normal(0, rip_edge)
    reach = lambda b: 10 ** ((a1 * np.cos(np.radians(b - f1)) + a2 * np.cos(np.radians(2 * (b - f2)))) / 20)
    edge = lambda b: 1 + be * np.cos(np.radians(b - f3))
    return reach, edge


def simulate(p, rng, flip, sig_h, hold, rip=(2.0, 0.02)):
    """Simulated labels on the real tracks under parameters p. Returns a label dict for hists()/fit()."""
    n = len(A["y"])
    na = len(A["ids"])
    t, nxt, L = A["t"], A["nxt"], A["L"]
    hfac = np.exp(rng.normal(0, 2 * sig_h, na))[A["inv"]]
    tcell = None
    if A["psi"] is not None and rip and (rip[0] or rip[1]):
        # terrain is not known exactly either: the simulated jammer sees the sky as from one of the cells next to its own
        # (the transmitter is somewhere in the neighbourhood, and the DEM and the antenna height are approximate)
        st_ = A["cfg"]["step"] * 1.5
        nb = np.where((np.abs(A["GL"] - p["lat"]) <= st_) & (np.abs(A["GO"] - p["lon"]) <= st_))[0]
        tcell = int(nb[rng.integers(len(nb))])
    w, sh, _, _ = model_w(
        p,
        A["lat"],
        A["lon"],
        A["alt"],
        hfac,
        draw_ripple(rng, *rip) if rip and (rip[0] or rip[1]) else None,
        tcell,
    )
    q = lambda r: np.clip(
        (r - flip) / max(1e-6, 1 - 2 * flip), 0, 1
    )  # persistent share that gives share r after flicker
    s = np.where(sh, np.array(p["s_shadow"] or p["s"])[A["cls"]], np.array(p["s"])[A["cls"]])
    st = rng.random(na)[A["inv"]] < np.where(
        w > 0.02, q(s * w), s * w
    )  # each aircraft has one susceptibility for the event
    aff = st.copy()
    drop = np.zeros(n, bool)
    if A["trans"] != "none":  # receivers take a moment to fail after entering
        dl = A["sw"]["delays"]
        en = np.where(~st & (nxt >= 0))[0]
        en = en[st[nxt[en]] & (t[nxt[en]] - t[en] <= 100)]
        for i in en:
            j = nxt[i]
            fail = (
                t[i]
                + rng.random() * (t[j] - t[i])
                + (dl[rng.integers(len(dl))] if dl else rng.exponential(10))
            )
            r = j
            while r >= 0 and st[r] and t[r] < fail:
                aff[r] = False
                r = nxt[r]
    ex = np.where(st & (nxt >= 0))[0]
    ex = ex[~st[nxt[ex]] & (t[nxt[ex]] - t[ex] <= 100)]
    for i in ex:  # receivers recover some seconds after leaving
        # measured lags run from when recoveries begin after a switch-off, so they are, if anything, too short
        j = nxt[i]
        rec = (
            t[i]
            + rng.random() * (t[j] - t[i])
            + (A["lags"][rng.integers(len(A["lags"]))] if A["lags"] else rng.exponential(35))
        )
        r = j
        while r >= 0 and t[r] < rec:
            aff[r] = True
            r = nxt[r]
        if not A["cfg"]["keep_lag"]:
            drop |= (
                (A["inv"] == A["inv"][i]) & aff & (t > rec - L) & (t < rec)
            )  # the labeller flags these rows; the fit leaves them out
    y = (aff ^ ((rng.random(n) < flip) & (w > 0.02))) | (rng.random(n) < p["bg"])
    keep = ~drop
    mr = np.where(y & keep)[0]
    err = draw_pos_error(rng, na, hold)[A["inv"][mr]]
    ang = rng.random(na)[A["inv"][mr]] * 2 * math.pi
    lat = (A["lat"][mr] + err * np.cos(ang) / 60).astype(np.float32)
    lon = (A["lon"][mr] + err * np.sin(ang) / 60 / np.maximum(0.2, np.cos(np.radians(A["lat"][mr])))).astype(
        np.float32
    )
    # background beyond reach: a degraded aircraft is degraded in all its rows
    far_k = [
        int((A["far_ac"][c] * (rng.random(len(A["far_ac"][c])) < p["bg"])).sum()) for c in range(A["nc"])
    ]
    return {
        "y": y,
        "keep": keep,
        "moved": (mr, lat, lon),
        "far_k": far_k,
        "br": sim_brackets(y, w, p, rng, keep, (mr, lat, lon)),
    }


def _sim(job):
    cfg, p, seed, flip, sig_h, hold, two, rip, margin = job
    setup(cfg)
    A["margin"] = margin
    lab = simulate(p, np.random.default_rng(seed), flip, sig_h, hold, rip)
    f = fit(lab)
    best = f["best"]
    b = int(np.argmax(best))
    gain = None  # the same search as on real data: the true cell gets no special treatment
    c = np.array([p["cell"]])
    t = float(best[p["cell"]])
    if not f["exact"][p["cell"]]:
        # the search never reached the true cell, so it carries its coarse cell's value. Score it exactly for the deficit only (it
        # does not join the search): otherwise the largest deficits, the ones that set the cutoff, would be approximate
        t = float(profile_cells(*hists(c, lab), lab["far_k"], trans_scores(c, lab))[0][0])
    if two:
        gain = second_source(describe(b, int(f["arg_c"][b]), int(f["arg_s"][b]), lab), lab)[0]
    return (
        float(best.max() - t),
        float(best.max()),
        float(A["GL"][b]),
        float(A["GO"][b]),
        gain,
        bracket_gain(p, lab),
    )


def second_source(p1, lab):
    """Best gain in log-likelihood from a second, simpler source (power limit under the horizon, no sector) with source 1
    fixed, searched on the coarse grid. Returns (gain, second source)."""
    rows = np.where(lab["keep"])[0]
    lat, lon, alt, cls, y = A["lat"][rows], A["lon"][rows], A["alt"][rows], A["cls"][rows], lab["y"][rows]
    w1, sh1, _, _ = model_w(p1, lat, lon, alt)
    s1 = np.where(sh1, np.array(p1["s_shadow"] or p1["s"])[cls], np.array(p1["s"])[cls])
    P1 = np.clip(p1["bg"] + (1 - p1["bg"]) * s1 * w1, 1e-4, 1 - 1e-4)
    ll1 = float(np.where(y, np.log(P1), np.log(1 - P1)).sum())
    gl, go = A["GL"][A["coarse"]], A["GO"][A["coarse"]]
    d, _ = dist_bearing(gl, go, lat, lon)
    vis = d < K * np.sqrt(alt)[None, :]
    best = (-1e18, None)
    for R in (25, 40, 60, 90, 130, 200, math.inf):
        w2 = (vis if math.isinf(R) else vis / (1 + (d / R) ** 4)).astype(np.float32)
        for s2 in (0.3, 0.6, 0.9):
            P = np.clip(1 - (1 - P1[None, :]) * (1 - s2 * w2), 1e-4, 1 - 1e-4)
            ll = np.where(y[None, :], np.log(P), np.log(1 - P)).sum(1)
            j = int(np.argmax(ll))
            if ll[j] > best[0]:
                best = (
                    float(ll[j]),
                    {
                        "lat": float(gl[j]),
                        "lon": float(go[j]),
                        "reach_nm": None if math.isinf(R) else R,
                        "s": s2,
                    },
                )
    return best[0] - ll1, best[1]


def region_geojson(best, cut, path):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    S, N, W, E = A["cfg"]["grid"]
    st = A["cfg"]["step"]
    lats = np.round(np.arange(S, N + 1e-9, st), 4)
    lons = np.round(np.arange(W, E + 1e-9, st), 4)
    Z = (best.max() - best).reshape(len(lats), len(lons))
    feats = []
    # an outline for maps only: holes are filled and a region cut by the grid edge is closed with a straight line; region95.cells is the region
    for seg in plt.contour(lons, lats, Z, levels=[cut]).allsegs[0] if Z.min() < cut < Z.max() else []:
        ring = [[round(float(x), 4), round(float(v), 4)] for x, v in seg]
        if len(ring) < 3:
            continue
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        feats.append(
            {
                "type": "Feature",
                "properties": {"level": "95", "cutoff": cut},
                "geometry": {"type": "Polygon", "coordinates": [ring]},
            }
        )
    _dump({"type": "FeatureCollection", "features": feats}, path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["profile", "calibrate", "two-source"])
    ap.add_argument("data", nargs="+", help="label_snapshots.py output")
    ap.add_argument("--grid", nargs=4, type=float, required=True, metavar=("S", "N", "W", "E"))
    ap.add_argument("--step", type=float, default=0.05)
    ap.add_argument(
        "--coarse",
        type=int,
        help="coarse search uses every Nth cell each way (default 4 for steps <= 0.05, else 2)",
    )
    ap.add_argument("--stride", type=int, default=2, help="use every Nth instant (default 2, about 30 s)")
    ap.add_argument("--offset", type=int, default=2)
    ap.add_argument("--t0", help="HHMMSS: first instant used")
    ap.add_argument("--t1", help="HHMMSS: last instant used")
    ap.add_argument(
        "--window",
        choices=["auto", "all"],
        default="auto",
        help="auto: leave out instants between a detected switch-off and the next switch-on",
    )
    ap.add_argument("--min-alt", type=float, default=8000)
    ap.add_argument("--keep-lag", action="store_true")
    ap.add_argument(
        "--jam-window",
        type=float,
        help="keep affected rows only within this many s after the aircraft lost GPS or before it regained it (for receivers that stay failed long after leaving the jammed area)",
    )
    ap.add_argument(
        "--active-only",
        type=int,
        default=1,
        help="use instants with at least this many affected aircraft (default 1)",
    )
    ap.add_argument(
        "--family",
        choices=["all", "edge", "distance"],
        default="all",
        help="edge = horizon-limited only; distance = power limit with no horizon (the old models)",
    )
    ap.add_argument(
        "--reach",
        nargs="+",
        type=float,
        default=[15, 25, 40, 60, 90, 130, 180, 250],
        help="power-limit reach values, NM",
    )
    ap.add_argument(
        "--kappas",
        nargs="+",
        type=float,
        default=[3, 6, math.inf],
        help="sharpness of the power edge (inf = step)",
    )
    ap.add_argument(
        "--edges",
        nargs="+",
        type=float,
        default=[float(x) for x in UE[:-1]],
        help="horizon fractions for the horizon-limited family",
    )
    ap.add_argument("--edges-mixed", nargs="+", type=float, default=[0.88, 0.94, 1.0])
    ap.add_argument(
        "--source-heights",
        nargs="+",
        type=float,
        default=[0],
        help="source heights above sea level to try, ft",
    )
    ap.add_argument(
        "--terrain",
        help="DEM file from terrain.py: the horizon is the terrain horizon seen from ground level + --agl, and the fitted edge is measured against it",
    )
    ap.add_argument(
        "--terrain-near",
        type=float,
        default=10.0,
        metavar="KM",
        help="with --terrain: ground above the antenna counts in full only beyond twice this distance and not at all within half of it (default 10 km): the ground round a transmitter is not known for a candidate cell",
    )
    ap.add_argument(
        "--terrain-smooth",
        type=int,
        default=1,
        metavar="CELLS",
        help="with --terrain: average each cell's terrain horizon over this many cells each way (default 1 = 3 x 3 cells; 0 = none)",
    )
    ap.add_argument(
        "--terrain-heights",
        nargs="+",
        type=float,
        default=[0, 1000, 3000],
        metavar="FT",
        help="with --terrain: antenna heights to try, in ft above the average ground within --terrain-near of the candidate (default 0 1000 3000; --agl is added)",
    )
    ap.add_argument(
        "--terrain-hard",
        action="store_true",
        help="with --terrain: the old hard line-of-sight test over all terrain (regions from it were unusable)",
    )
    ap.add_argument("--agl", type=float, default=33, help="antenna height above ground with --terrain, ft")
    ap.add_argument(
        "--terrain-centre",
        action="store_true",
        help="with --terrain: put the source at the ground height of the cell centre, not on the highest ground in the cell (the default)",
    )
    ap.add_argument(
        "--classes",
        action="store_true",
        help="separate jammed shares for narrow-body, wide-body and other aircraft",
    )
    ap.add_argument("--no-shadow", action="store_true")
    ap.add_argument("--point", action="append", default=[], help='"name:lat:lon"')
    ap.add_argument(
        "--transitions",
        choices=["none", "entries", "both"],
        default="none",
        help="add a term for where aircraft lost GPS (entries) or lost and regained it (both): the edge should lie between the last healthy and first affected row",
    )
    ap.add_argument(
        "--entry-filter",
        choices=["pattern", "none"],
        default="pattern",
        help="pattern (default): keep only entries and exits that pass two tests needing no jammer position (the aircraft has no other jammed spell, and is not surrounded by jammed aircraft at the healthy row); none: keep all",
    )
    ap.add_argument(
        "--entry-back",
        type=int,
        default=0,
        help="start each entry bracket this many rows before the last healthy row, to allow for the time a receiver takes to fail (default 0; experimental)",
    )
    ap.add_argument(
        "--entry-blur",
        type=float,
        default=0.03,
        help="blur of the edge in the transition term, as a fraction of distance (default 0.03)",
    )
    ap.add_argument(
        "--entry-floor",
        type=float,
        default=0.02,
        help="chance per row step of an entry the model does not explain (default 0.02)",
    )
    ap.add_argument("--reps", nargs=2, type=int, default=[300, 200], metavar=("CAL", "VAL"))
    ap.add_argument("--point-reps", type=int, default=0)
    ap.add_argument("--holdout", help="position_holdout.py output (position error for simulated jammed rows)")
    ap.add_argument(
        "--sig-h",
        type=float,
        help="per-aircraft horizon error in simulations (default: from the affected share just beyond the fitted edge)",
    )
    ap.add_argument("--flip", type=float, help="per-row flicker in simulations (default: measured)")
    ap.add_argument(
        "--ripple",
        nargs=2,
        type=float,
        default=[2.0, 0.02],
        metavar=("DB", "EDGE"),
        help="model error in simulations: sd of the jammer power variation with bearing (dB) and of the horizon-fraction variation with bearing (default 2.0 0.02; 0 0 = the model is exactly right)",
    )
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--out", required=True, help="output prefix")
    a = ap.parse_args()
    cfg = {
        "data": [os.path.abspath(x) for x in a.data],
        "grid": a.grid,
        "step": a.step,
        "coarse": a.coarse or (4 if a.step <= 0.05 else 2),
        "stride": a.stride,
        "offset": a.offset,
        "t0": a.t0,
        "t1": a.t1,
        "window": a.window,
        "min_alt": a.min_alt,
        "keep_lag": a.keep_lag,
        "active_only": a.active_only,
        "jam_window": a.jam_window,
        "family": a.family,
        "reach": a.reach,
        "kappas": a.kappas,
        "edges": a.edges,
        "edges_mixed": a.edges_mixed,
        "heights": a.source_heights,
        "terrain": os.path.abspath(a.terrain) if a.terrain else None,
        "agl": a.agl,
        "terrain_top": not a.terrain_centre,
        "classes": a.classes,
        "shadow": not a.no_shadow,
    }
    if a.terrain:
        cfg.update(
            {
                "terrain_near": a.terrain_near,
                "terrain_hard": a.terrain_hard,
                "terrain_heights": a.terrain_heights,
                "terrain_smooth": a.terrain_smooth,
            }
        )
    if a.transitions != "none":
        cfg.update(
            {
                "transitions": a.transitions,
                "entry_blur": a.entry_blur,
                "entry_floor": a.entry_floor,
                "entry_filter": a.entry_filter,
                **({"entry_back": a.entry_back} if a.entry_back else {}),
            }
        )  # absent when off, so older configs still match
    setup(cfg)
    real = A["real"]
    near = lambda la, lo: int(np.argmin((A["GL"] - la) ** 2 + (A["GO"] - lo) ** 2))
    pts = {}
    for sp in a.point:
        n, la, lo = sp.rsplit(":", 2)
        pts[n] = near(float(la), float(lo))
    f = fit(real, extra=list(pts.values()))
    best = f["best"]
    b = int(np.argmax(best))
    p = describe(b, int(f["arg_c"][b]), int(f["arg_s"][b]), real)
    S, N, W, E = cfg["grid"]
    keep = real["keep"]
    out = {
        "config": cfg,
        "n_rows": A["n_all"] - int((~keep).sum()),
        "n_rows_within_reach_of_grid": int(keep.sum()),
        "n_affected_rows": A["far_k"][0] * 0 + int((A["y"] & keep).sum()) + sum(A["far_k"]),
        "n_lag_rows_left_out": int((~keep).sum()),
        "n_aircraft_within_reach": int(len(A["ids"])),
        "n_affected_aircraft": int(len(np.unique(A["inv"][A["y"] & keep]))),
        "n_models": len(A["combos"]),
        "best": p,
        "ll_best": round(float(best.max()), 1),
        "best_on_grid_edge": bool(
            p["lat"] in (A["GL"].min(), A["GL"].max()) or p["lon"] in (A["GO"].min(), A["GO"].max())
        ),
        "best_by_family": f["fam"],
        **tables(p),
        "points": {
            n: {
                "grid": [float(A["GL"][g]), float(A["GO"][g])],
                "deficit": round(float(best.max() - best[g]), 1),
            }
            for n, g in pts.items()
        },
    }
    if real["br"] is not None:
        # the three ways: rows only, entries and exits only (coarse grid), and both together (the fit above)
        ro, ri, span, kind, cnt = real["br"]
        B = trans_scores(np.array([b]), real, detail=p["combo"])[0]
        fl = cfg["entry_floor"] * span
        f0 = fit(dict(real, br=None))
        b0 = int(np.argmax(f0["best"]))
        Tc = trans_scores(A["coarse"], real).max(0)
        bt = int(A["coarse"][int(np.argmax(Tc))])
        sep = lambda g: round(
            float(
                dist_bearing(
                    A["GL"][[b]],
                    A["GO"][[b]],
                    A["GL"][[g]].astype(np.float32),
                    A["GO"][[g]].astype(np.float32),
                )[0][0, 0]
            ),
            1,
        )
        out["transitions"] = {
            "mode": A["trans"],
            **cnt,
            "entry_blur": cfg["entry_blur"],
            "entry_floor": cfg["entry_floor"],
            "exit_lag_s": round(A["lag_hi"], 1),
            "share_better_explained_by_the_fitted_edge_than_by_the_floor": {
                k: (round(float((B > fl)[kind == v].mean()), 2) if (kind == v).any() else None)
                for k, v in (("entries", 0), ("exits", 1))
            },
            "score_at_best": round(float(np.log(B + fl).sum()), 1),
            "score_if_no_bracket_fitted": round(float(np.log(fl).sum()), 1),
            "best_rows_only": {
                "lat": float(A["GL"][b0]),
                "lon": float(A["GO"][b0]),
                "nm_from_best": sep(b0),
                "deficit_in_combined_fit": round(float(best.max() - best[b0]), 1),
            },
            "best_transitions_only_coarse_grid": {
                "lat": float(A["GL"][bt]),
                "lon": float(A["GO"][bt]),
                "nm_from_best": sep(bt),
                "deficit_in_combined_fit": round(float(best.max() - best[bt]), 1),
            },
        }
    elif A.get("trans", "none") != "none":
        out["transitions"] = {
            "mode": A["trans"],
            **A.get("br_n", {}),
            "note": "no entries or exits were found, so the term did nothing: this is the rows-only fit",
        }
    surface = {
        "lat": A["GL"].tolist(),
        "lon": A["GO"].tolist(),
        "deficit": [round(float(best.max() - v), 2) for v in best],
        "exact": f["exact"].astype(int).tolist(),
    }
    show = lambda o: print(
        json.dumps(
            {
                k: (v if k != "region95" else {kk: vv for kk, vv in v.items() if kk != "cells"})
                for k, v in o.items()
                if k not in ("config", "surface")
            },
            indent=1,
        )
    )
    if a.mode == "profile":
        out["surface"] = surface
        _dump(out, a.out + "_profile.json")
        show(out)
        return
    hold = _load(a.holdout) if a.holdout else None
    flip = a.flip if a.flip is not None else round(flicker(p), 3)
    sig_h = a.sig_h if a.sig_h is not None else round(edge_blur(p), 4)
    out["sim"] = {
        "sig_h": sig_h,
        "flip": flip,
        "ripple_db_edge": list(a.ripple),
        "holdout": a.holdout,
        "lag_flag_s": A["L"],
        "n_lags": len(A["lags"]),
    }
    rng = np.random.default_rng(12345)
    margin = [None]
    job = lambda q, two=False: (
        cfg,
        q,
        int(rng.integers(2**31)),
        flip,
        sig_h,
        hold,
        two,
        tuple(a.ripple),
        margin[0],
    )
    with ProcessPoolExecutor(a.workers) as ex:
        if a.mode == "two-source":
            gain, p2 = second_source(p, real)
            sims = [r[4] for r in ex.map(_sim, [job(p, True) for _ in range(a.reps[0])])]
            out["two_source"] = {
                "gain": round(gain, 1),
                "second": p2,
                "one_source_sim_gain_q50_q95": [round(float(np.quantile(sims, x)), 1) for x in (0.5, 0.95)],
                "p_sim_gain_ge_real": round(float(np.mean(np.array(sims) >= gain)), 3),
            }
            _dump(out, a.out + "_two.json")
            show(out)
            return
        # pilot: how large do deficits at the truth get? Every cell within 1.3 x that of the best must be refined exactly, in
        # the real fit and in every simulation, or the cutoff and the region would rest on coarse-grid values
        pilot = np.array([r[0] for r in ex.map(_sim, [job(p) for _ in range(max(20, 4 * a.workers))])])
        margin[0] = float(max(100.0, 0.1 * abs(float(best.max())), 1.3 * np.quantile(pilot, 0.95)))
        A["margin"] = margin[0]
        f = fit(real, extra=list(pts.values()))
        best = f["best"]
        surface = {
            "lat": A["GL"].tolist(),
            "lon": A["GO"].tolist(),
            "deficit": [round(float(best.max() - v), 2) for v in best],
            "exact": f["exact"].astype(int).tolist(),
        }
        out["sim"]["refine_margin"] = round(margin[0], 1)
        for n, g in pts.items():
            out["points"][n]["deficit"] = round(float(best.max() - best[g]), 1)
        cal = list(ex.map(_sim, [job(p) for _ in range(a.reps[0])]))
        val = list(ex.map(_sim, [job(p) for _ in range(a.reps[1])]))
        ptres = {}
        if a.point_reps:
            for n, g in pts.items():
                q = describe(g, int(f["arg_c"][g]), int(f["arg_s"][g]), real)
                ptres[n] = [r[0] for r in ex.map(_sim, [job(q) for _ in range(a.point_reps)])]
    d_cal = np.array([r[0] for r in cal])
    c95, c90 = float(np.quantile(d_cal, 0.95)), float(np.quantile(d_cal, 0.9))
    d_val = np.array([r[0] for r in val])
    if margin[0] < 1.3 * c95:
        # the pilot underestimated the cutoff: fit every cell within 1.3 x the cutoff exactly, or part of the region would rest on coarse-grid values
        top = float(best.max())
        A["margin"] = 1.3 * c95
        f = fit(real, extra=list(pts.values()))
        best = f["best"]
        surface = {
            "lat": A["GL"].tolist(),
            "lon": A["GO"].tolist(),
            "deficit": [round(float(best.max() - v), 2) for v in best],
            "exact": f["exact"].astype(int).tolist(),
        }
        out["sim"]["region_refine_margin"] = round(A["margin"], 1)
        for n, g in pts.items():
            out["points"][n]["deficit"] = round(float(best.max() - best[g]), 1)
        if best.max() > top + 0.05:
            b2 = int(np.argmax(best))
            out["sim"]["warning"] = (
                "a better position (%.2f, %.2f, +%.1f) turned up when the region was refitted: run again"
                % (A["GL"][b2], A["GO"][b2], best.max() - top)
            )
    off = dist_bearing(
        np.array([p["lat"]]),
        np.array([p["lon"]]),
        np.array([r[2] for r in cal], np.float32),
        np.array([r[3] for r in cal], np.float32),
    )[0][0]
    out["goodness_of_fit"] = {
        "observed_max_ll": round(float(best.max()), 1),
        "simulated_max_ll_5_50_95": [
            round(float(v), 1) for v in np.quantile([r[1] for r in cal], [0.05, 0.5, 0.95])
        ],
        "note": "observed far outside the simulated range means the simulations do not resemble the data",
    }
    if real["br"] is not None:
        ne = unexplained(p)
        g, k = bracket_gain(p, real)
        q = lambda i: [round(float(v), 1) for v in np.quantile([r[5][i] for r in cal], [0.05, 0.5, 0.95])]
        out["transitions"]["simulated"] = {
            "real_unexplained_entries_exits": ne,
            "explained_by_the_edge": {"real": k, "simulated_5_50_95": q(1)},
            "score_gained_over_the_floor": {"real": round(g, 1), "simulated_5_50_95": q(0)},
            "note": "both are taken at the fitted position and model. Simulations plant unexplained entries and exits only to make up the difference from the real counts. Real values far outside the simulated range mean the simulated entries and exits do not resemble the real ones, and the region cannot be relied on; this does not say whether it is too small or too large",
        }
    out["calibration"] = {
        "cutoff95": round(c95, 2),
        "cutoff90": round(c90, 2),
        "val_cov95": round(float(np.mean(d_val <= c95)), 3),
        "val_cov90": round(float(np.mean(d_val <= c90)), 3),
        "sim_best_offset_nm_q50_q95": [round(float(np.quantile(off, x)), 1) for x in (0.5, 0.95)],
    }
    reg = (best.max() - best) <= c95
    rl, ro = A["GL"][reg], A["GO"][reg]
    out["region95"] = {
        "n_cells": int(reg.sum()),
        "lat": [float(rl.min()), float(rl.max())],
        "lon": [float(ro.min()), float(ro.max())],
        "area_sq_nm": round(float((reg * (cfg["step"] * 60) ** 2 * np.cos(np.radians(A["GL"]))).sum())),
        "touches_grid_edge": bool(
            (rl.min() <= S + 1e-6)
            or (rl.max() >= N - 1e-6)
            or (ro.min() <= W + 1e-6)
            or (ro.max() >= E - 1e-6)
        ),
        "cells_not_refined": int((reg & ~f["exact"]).sum()),
        "cells": [[float(x), float(v)] for x, v in zip(rl, ro)],
    }
    for n, g in pts.items():
        dfc = float(best.max() - best[g])
        out["points"][n]["inside_region95"] = bool(dfc <= c95)
        if n in ptres:
            d = np.array(ptres[n])
            out["points"][n].update(
                {
                    "coverage_at_c95_if_true": round(float(np.mean(d <= c95)), 3),
                    "p_sim_deficit_ge_real": round(float(np.mean(d >= dfc)), 3),
                }
            )
    region_geojson(best, c95, a.out + "_region.geojson")
    out["surface"] = surface
    _dump(out, a.out + "_calib.json")
    show(out)


if __name__ == "__main__":
    main()
