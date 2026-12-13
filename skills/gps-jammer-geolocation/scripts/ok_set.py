# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Aircraft that reported good quality at least once anywhere in the world in a window (every 2nd snapshot):
NACp >= 8 (ok_nacp) and NIC >= 7 (ok_nic). label_snapshots.py --mode continuous --ok-set makes these aircraft eligible from their first sample.
usage: uv run ok_set.py snap 2023-12-25 143000 163000 > ok_1225.json"""

import bz2
import glob
import json
import sys
from concurrent.futures import ProcessPoolExecutor


def one(fn):
    try:
        d = json.load(bz2.open(fn))
    except Exception:
        return set(), set()
    a = d.get("aircraft", d.get("ac", []))
    return (
        {x["hex"] for x in a if (x.get("nac_p") or 0) >= 8},
        {x["hex"] for x in a if (x.get("nic") or 0) >= 7},
    )


if __name__ == "__main__":
    root, date, t0, t1 = sys.argv[1:5]
    fs = [f for f in sorted(glob.glob(f"{root}/{date}/*.json.bz2")) if t0 <= f[-15:-9] < t1][::2]
    A, B = set(), set()
    with ProcessPoolExecutor(3) as ex:
        for a, b in ex.map(one, fs, chunksize=8):
            A |= a
            B |= b
    json.dump(dict(window=[t0, t1], files=len(fs), ok_nacp=sorted(A), ok_nic=sorted(B)), sys.stdout)
