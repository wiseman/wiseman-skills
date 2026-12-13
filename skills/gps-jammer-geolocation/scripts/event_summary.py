"""Build a single report from the event pipeline's saved results."""

import json
import math


def summarize(a, O, data, c, tr_in_calib):
    with open(f"{O}/fit/{a.id}_nosector_profile.json") as fh:
        ns = json.load(fh)
    with open(f"{O}/{data}") as fh:
        lab = json.load(fh)
    with open(f"{O}/fit/{a.id}_holdout.json") as fh:
        hold = json.load(fh)
    reg = c["region95"]
    onland = None
    if a.land:
        import shapefile
        from shapely.geometry import shape, Point
        from shapely.ops import unary_union
        from shapely.prepared import prep

        g = list(map(float, a.grid))
        geoms = [shape(s.__geo_interface__) for s in shapefile.Reader(a.land).shapes()]
        land = prep(
            unary_union(
                [
                    x
                    for x in geoms
                    if x.bounds[0] < g[3] + 5
                    and x.bounds[2] > g[2] - 5
                    and x.bounds[1] < g[1] + 5
                    and x.bounds[3] > g[0] - 5
                ]
            )
        )
        onland = sum(land.contains(Point(lo, la)) for la, lo in reg["cells"])
    b = c["best"]
    nb = ns["best"]
    step = float(c["config"]["step"])
    nm = lambda la, lo: round(
        60 * math.hypot(la - b["lat"], (lo - b["lon"]) * math.cos(math.radians(b["lat"]))), 1
    )
    inside = lambda la, lo: any(
        abs(x - la) < 0.51 * step and abs(y - lo) < 0.51 * step for x, y in reg["cells"]
    )
    dnm = nm(nb["lat"], nb["lon"])
    ns_in = inside(nb["lat"], nb["lon"])
    ee = None
    tp = (
        c
        if tr_in_calib
        else (json.load(open(f"{O}/fit/{a.id}_entryexit_profile.json")) if not a.terrain else None)
    )
    if tp and tp.get("transitions") and "best_transitions_only_coarse_grid" not in tp["transitions"]:
        ee = {
            "in_the_calibrated_fit": tr_in_calib,
            **{k: v for k, v in tp["transitions"].items() if k != "mode"},
        }
    elif tp and tp.get("transitions"):
        t = tp["transitions"]
        tb = tp["best"]
        al = t["best_transitions_only_coarse_grid"]
        ee = {
            "in_the_calibrated_fit": tr_in_calib,
            "entries": t["entries"],
            "exits": t["exits"],
            "share_at_the_fitted_edge": t["share_better_explained_by_the_fitted_edge_than_by_the_floor"],
            "best_with_them": [tb["lat"], tb["lon"]],
            "nm_from_best": nm(tb["lat"], tb["lon"]),
            "inside_region95": inside(tb["lat"], tb["lon"]),
            "best_from_them_alone": [al["lat"], al["lon"]],
            "alone_nm_from_best": nm(al["lat"], al["lon"]),
            "alone_inside_region95": inside(al["lat"], al["lon"]),
            "note": "Below about 100 entries and exits the position from them alone is unstable. If the fit with them lies outside the region, the two "
            'disagree and this does not say which is right: report both positions, and calibrate again with --fit-args "--transitions both" to see that region.',
        }
    kind = (
        "horizon-limited"
        if b["reach_nm"] is None
        else (
            "power-limited" if b["edge"] is None or b["reach_nm"] <= 60 else "power-limited under the horizon"
        )
    )
    summ = {
        "id": a.id,
        "date": a.date,
        "window": [a.start, a.end],
        "mode": a.mode,
        "measure": a.measure,
        "labels": {
            "eligible_aircraft": lab["cohort"],
            "left_out_degraded_before_start": lab["left_out_degraded_before_start"],
            "censoring": lab["censoring"],
            "position": lab["position"],
            "switches": lab["switches"],
            "recovery_lag_s": {k: v for k, v in lab["recovery_lag_s"].items() if k != "values"},
            "holdout_dr_closure_nm": hold["holdout_dr_closure_nm"],
        },
        "rows": {k: c[k] for k in c if k.startswith("n_")},
        "best": b,
        "model": kind,
        "best_by_family": c["best_by_family"],
        "region95": {
            **{k: v for k, v in reg.items() if k != "cells"},
            "cells_on_land": onland,
            "cutoff": c["calibration"]["cutoff95"],
        },
        "without_sector": {
            "best": [nb["lat"], nb["lon"]],
            "nm_from_best": round(dnm, 1),
            "inside_region95": ns_in,
            "log_likelihood_worse_by": round(c["ll_best"] - ns["ll_best"], 1),
            "note": "If this lies outside the region, the position depends on whether the jammer is directional: report both.",
        },
        "with_entries_and_exits": ee,
        "calibration": c["calibration"],
        "simulation": c["sim"],
        "goodness_of_fit": c["goodness_of_fit"],
        "points": c["points"],
        "tables": {
            k: c[k]
            for k in (
                "share_by_distance_nm",
                "share_by_fraction_of_horizon",
                "share_within_reach_by_bearing",
                "share_where_signal_strong_by_class",
            )
        },
        "caveat": "The region holds only if the jammer behaves like the model family, allowing for power that varies a few dB and a horizon that varies about 2% with direction.",
    }
    return summ
