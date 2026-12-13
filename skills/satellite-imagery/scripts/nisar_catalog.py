"""NISAR granule names, catalogue search, scene reporting and product URLs."""

import datetime as dt
import re
import sys
import requests

CMR = "https://cmr.earthdata.nasa.gov/search/granules.json"
DATA = "https://nisar.asf.earthdatacloud.nasa.gov"
# Three releases, each in its own CMR collection. VALIDATED (CRID P05036) took over forward processing when
# PROVISIONAL stopped on 21 Oct 2026, and is being back-filled to 27 Sep 2025.
RELEASES = ["validated", "provisional", "beta"]
SHORT = {
    ("GCOV", "validated"): "NISAR_L2_GCOV_V1",
    ("GSLC", "validated"): "NISAR_L2_GSLC_V1",
    ("RSLC", "validated"): "NISAR_L1_RSLC_V1",
    ("GCOV", "provisional"): "NISAR_L2_GCOV_PROVISIONAL_V1",
    ("GCOV", "beta"): "NISAR_L2_GCOV_BETA_V1",
    ("GSLC", "provisional"): "NISAR_L2_GSLC_PROVISIONAL_V1",
    ("GSLC", "beta"): "NISAR_L2_GSLC_BETA_V1",
    ("RSLC", "provisional"): "NISAR_L1_RSLC_PROVISIONAL_V1",
    ("RSLC", "beta"): "NISAR_L1_RSLC_BETA_V1",
}
REL_LABEL = {
    "validated": "VALIDATED (RFI filtered)",
    "provisional": "PROVISIONAL (RFI filtered)",
    "beta": "BETA (no RFI filter)",
}
# polarisation code (first two letters for frequency A, next two for B) -> like-pol first, then cross-pol
POLS = {"DH": ["HH", "HV"], "QP": ["HH", "HV"], "DV": ["VV", "VH"], "SH": ["HH"], "SV": ["VV"]}
POSTING = {
    0: "frequency B only, GCOV 80 m",
    5: "GSLC 40x5 m, GCOV 80 m",
    20: "GSLC 10x5 m, GCOV 20 m",
    40: "GSLC 5x5 m, GCOV 10 m",
    77: "GSLC 2.5x5 m, GCOV 20 m",
}


HTTP = requests.Session()
HTTP.headers["User-Agent"] = "nisartool/0.1"


def die(msg):
    sys.exit(msg)


# --- names and catalogue ---------------------------------------------------------------------


def parse_name(g):
    """Fields of a NISAR granule name (JPL D-102255): product, track, direction, frame, mode
    (bandwidth of frequency A and B in MHz), polarisations, start time, release. The release comes
    from the CRID number: BETA below 05023, PROVISIONAL 05023 to 05035, VALIDATED 05036 and higher
    (every product in the validated collections was P05036 on 24 Nov 2026). The letter is not the
    release (X = experimental build, and some X05026 products are in the PROVISIONAL collection,
    RFI-filtered)."""
    p = g.split("_")
    if len(p) < 15 or p[0] != "NISAR":
        die(f"{g}: not a NISAR granule name (they start NISAR_L2_PR_GCOV_...; get them from `scenes`)")
    mode, crid = p[8], int(p[13][1:])
    return {
        "product": p[3],
        "track": p[5],
        "dir": "ascending" if p[6] == "A" else "descending",
        "frame": p[7],
        "bw_a": int(mode[:2]),
        "bw_b": int(mode[2:]),
        "pols": p[9],
        "start": dt.datetime.strptime(p[11], "%Y%m%dT%H%M%S").replace(tzinfo=dt.timezone.utc),
        "release": "beta" if crid < 5023 else "provisional" if crid < 5036 else "validated",
    }


def pols_of(g, freq="A"):
    """Polarisations of one frequency, like-pol first (dual, quad or single linear modes only)."""
    code = parse_name(g)["pols"][:2] if freq == "A" else parse_name(g)["pols"][2:4]
    if code not in POLS:
        die(
            f"{g}: polarisation mode {code} of frequency {freq} is not supported by this tool (dual, quad or single linear only)"
        )
    return POLS[code]


def frame_pols(g):
    """Polarisations of frequency A, the band the image commands read."""
    if parse_name(g)["bw_a"] == 0:
        die(
            f"{g}: this mode records only the 5 MHz side band (80 m pixels), too coarse for this; "
            "pick a pass with a 20/40/77 MHz mode in `scenes`"
        )
    return pols_of(g, "A")


def sibling(g, product):
    """The same acquisition's granule name for another product (GCOV, GSLC, RSLC)."""
    level = "L1" if product == "RSLC" else "L2"
    return re.sub(
        r"^NISAR_L[12]_(\w\w)_(GCOV|GSLC|RSLC)_", lambda m: f"NISAR_{level}_{m.group(1)}_{product}_", g
    )


def cmr(params):
    out, hdr = [], {}
    while True:
        r = HTTP.get(CMR, params={**params, "page_size": 2000}, headers=hdr, timeout=60)
        r.raise_for_status()
        e = r.json()["feed"]["entry"]
        out += e
        if "CMR-Search-After" not in r.headers or not e:
            return out
        hdr = {"CMR-Search-After": r.headers["CMR-Search-After"]}


def locate(g):
    """HTTPS data URL of a granule, from CMR."""
    for x in cmr({"readable_granule_name": g, "provider": "ASF"}):
        for l in x.get("links", []):
            h = l.get("href", "")
            if h.startswith("https") and h.endswith(".h5") and f"/{g}.h5" in h:
                return h
    die(f"{g}: not found in the NASA CMR catalogue (product may not exist for this acquisition)")


RRSD_SHORT = [
    "NISAR_L0B_RRSD_V1",
    "NISAR_L0B_RRSD_PROVISIONAL_V1",
]  # validated (all raw data since 21 Oct 2026), provisional


def cmd_scenes(a):
    start = a.start if "T" in a.start else a.start + "T00:00:00Z"
    end = a.end if "T" in a.end else a.end + "T23:59:59Z"
    rels = RELEASES if a.release == "any" else [a.release]
    latest = {}  # a reprocessed acquisition appears again with a higher product counter (_002); keep the latest
    for e in cmr(
        {
            "short_name[]": [SHORT[("GCOV", r)] for r in rels],
            "point": f"{a.lon},{a.lat}",
            "temporal": f"{start},{end}",
        }
    ):
        g = e["title"]
        if g.startswith("NISAR_") and g > latest.get(g[:-4], ""):
            latest[g[:-4]] = g
    rows = sorted(((g, parse_name(g)) for g in latest.values()), key=lambda r: r[1]["start"])
    # The same acquisition can be in the PROVISIONAL and the VALIDATED collection (both RFI-filtered): keep the
    # validated one. A BETA copy stays listed, because it is the only one with no RFI removed.
    val = [(g.split("_")[4:10], n["start"]) for g, n in rows if n["release"] == "validated"]
    rows = [
        (g, n)
        for g, n in rows
        if not (
            n["release"] == "provisional"
            and any(k == g.split("_")[4:10] and abs((t - n["start"]).total_seconds()) < 5 for k, t in val)
        )
    ]
    shown, last = 0, None
    for g, n in rows:
        if not a.all_modes and n["bw_a"] == 0:
            continue
        # Adjacent frames of one acquisition overlap, so a point near a frame edge is in two granules
        # about 35 s apart: one pass, not two.
        same = (g.split("_")[4], n["track"], n["dir"], n["release"])
        dup = last and last[0] == same and (n["start"] - last[1]).total_seconds() < 120
        last = (same, n["start"])
        if dup:
            print(f"    also in frame {n['frame']} of the same pass (frames overlap; use either): {g}")
            continue
        t, rel = n["start"], n["release"]
        mode = f"{n['bw_a']}+{n['bw_b']} MHz" if n["bw_a"] else f"B only {n['bw_b']} MHz"
        cross = len(POLS.get(n["pols"][:2], [])) == 2
        solar = (t + dt.timedelta(hours=a.lon / 15)).strftime("%H:%M")
        print(
            f"{t:%Y-%m-%d %H:%M}Z (~{solar} local solar)  {n['dir']:10s} track {n['track']} frame {n['frame']}  "
            f"{mode:11s} {n['pols']}{'' if cross else ' (no cross-pol)'}  {rel.upper()} "
            f"({'RFI filter off' if rel == 'beta' else 'RFI filter on'})  {POSTING.get(n['bw_a'], '')}"
        )
        print(f"    {g}")
        shown += 1
    if not shown:
        print(
            "No NISAR GCOV granules over this point in that period (try --release any, a longer period, or --all-modes)."
        )
    raw_all = raw_without_products(a.lat, a.lon, start, end, rows) if a.release == "any" else []
    # Products follow the pass by 2-3 days. An older raw recording with no product over the point is not a
    # pass waiting to be processed (short recordings at a swath edge, frames never made): count it, don't list it.
    recent = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=5)
    raw_only, raw_old = [r for r in raw_all if r[1] >= recent], [r for r in raw_all if r[1] < recent]
    if raw_only:
        print(
            "\nImaged but not processed yet (raw data only; the image products usually follow 2-3 days after the pass, "
            "so run `scenes` again later; the times are the whole raw recording, not the moment this point was imaged):"
        )
        for t0, t1, track, side, name in raw_only:
            print(
                f"  {t0:%Y-%m-%d %H:%M}-{t1:%H:%M}Z  {'ascending' if side == 'A' else 'descending'} track {track}\n    {name}"
            )
    if raw_old:
        print(
            f"\n{len(raw_old)} raw recording(s) more than 5 days old touch this point but have no image product over it "
            f"(tracks {', '.join(sorted({r[2] + r[3] for r in raw_old}))}): not usable passes."
        )
    print(
        f"\n{shown} pass(es) with image products{f', {len(raw_only)} with raw data only' if raw_only else ''}. "
        "VALIDATED: every pass since 21 Oct 2026 and a growing share back to 27 Sep 2025, calibrated and RFI-filtered, "
        "published 2-3 days after the pass. PROVISIONAL: 17 Jun-21 Oct 2026 plus selected frames back to Oct 2025, "
        "calibrated and RFI-filtered. BETA: a subset of passes from Oct 2025 to Jan 2026, uncalibrated, no RFI removed. "
        "No data 27 Jul-10 Aug 2026. A pass missing here within 3 days of its date may only be unprocessed. "
        "Public browse image of a granule: "
        f"{DATA}/BROWSE/<SHORT_NAME>/<GRANULE>/<GRANULE>_LATLON.png (VALIDATED, PROVISIONAL) or <GRANULE>.png (BETA)."
    )


def raw_without_products(lat, lon, start, end, rows):
    """Raw recordings (L0B RRSD) over a point that no listed image product comes from yet: passes that
    were flown but not processed. Returns (start, stop, track, A|D, name), oldest first. A raw recording
    covers minutes of the orbit, so its times bracket the moment the point was imaged."""
    ts = lambda v: dt.datetime.strptime(v, "%Y%m%dT%H%M%S").replace(tzinfo=dt.timezone.utc)
    best = {}
    for e in cmr({"short_name[]": RRSD_SHORT, "point": f"{lon},{lat}", "temporal": f"{start},{end}"}):
        q = e["title"].split("_")
        if len(q) > 9 and q[3] == "RRSD" and e["title"] > best.get((q[5], q[6], q[8]), ""):
            best[(q[5], q[6], q[8])] = e["title"]
    out = []
    for (track, side, t0), name in best.items():
        a0, a1 = ts(t0), ts(name.split("_")[9])
        done = any(
            n["track"] == track
            and n["dir"][0].upper() == side
            and a0 - dt.timedelta(seconds=60) <= n["start"] <= a1
            for _, n in rows
        )
        if not done:
            out.append((a0, a1, track, side, name))
    return sorted(out)


def find_rrsd(g):
    """Names and URLs of the raw-data (L0B RRSD) granules that overlap the acquisition of a granule:
    the newest processing version of each raw acquisition (a frame can straddle two)."""
    n, p = parse_name(g), g.split("_")
    iso = lambda s: dt.datetime.strptime(s, "%Y%m%dT%H%M%S").strftime("%Y-%m-%dT%H:%M:%SZ")
    side = "A" if n["dir"] == "ascending" else "D"
    best = {}
    for e in cmr({"short_name[]": RRSD_SHORT, "temporal": f"{iso(p[11])},{iso(p[12])}"}):
        q = e["title"].split("_")
        if len(q) > 9 and q[5] == n["track"] and q[6] == side:
            acq = (q[8], q[9])  # raw start and stop times
            if acq not in best or e["title"] > best[acq]["title"]:
                best[acq] = e
    if not best:
        die(
            f"{g}: no raw-data (RRSD) granule for this acquisition in the catalogue (RRSD is public for "
            "VALIDATED and PROVISIONAL passes, 2-10 h after the pass; some early passes have none)"
        )
    out = []
    for e in best.values():
        h = next(
            (
                l["href"]
                for l in e.get("links", [])
                if l.get("href", "").startswith("https") and l["href"].endswith(f"/{e['title']}.h5")
            ),
            None,
        )
        if h:
            out.append((e["title"], h))
    if not out:
        die(f"{', '.join(e['title'] for e in best.values())}: no HTTPS data link in the catalogue")
    return out
