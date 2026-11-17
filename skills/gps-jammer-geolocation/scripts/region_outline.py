# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy", "matplotlib"]
# ///
"""Trace the calibrated 90% and 95% location-region outlines from a full fit's saved profile-likelihood surface.

Usage: uv run region_outline.py fullfit_NAME.json region_NAME.geojson
Writes a GeoJSON FeatureCollection of Polygons (property `level` = "90" or "95"; a level can have several pieces,
which means the likelihood has more than one peak) plus the best fit. Prints each piece's extent."""
import json, sys
import numpy as np
import matplotlib; matplotlib.use('Agg')
import matplotlib.pyplot as plt
d = json.load(open(sys.argv[1])); out = sys.argv[2]
s = d['surface']; la = np.array(s['lat']); lo = np.array(s['lon']); df = np.array(s['deficit'])
lats = np.unique(la); lons = np.unique(lo)
Z = np.full((len(lats), len(lons)), np.nan)
Z[np.searchsorted(lats, la), np.searchsorted(lons, lo)] = df
feats = []
for name, c in [('90', d['calibration']['cutoff_location_90']), ('95', d['calibration']['cutoff_location'])]:
    cs = plt.contour(lons, lats, Z, levels=[c])
    for path in cs.allsegs[0]:
        ring = [[round(float(x), 4), round(float(y), 4)] for x, y in path]
        if ring[0] != ring[-1]: ring.append(ring[0])
        feats.append({'type': 'Feature', 'properties': {'level': name, 'cutoff': c}, 'geometry': {'type': 'Polygon', 'coordinates': [ring]}})
        print(name, 'piece', len(ring), 'pts lat', min(p[1] for p in ring), max(p[1] for p in ring), 'lon', min(p[0] for p in ring), max(p[0] for p in ring))
json.dump({'type': 'FeatureCollection', 'features': feats, 'best': d['best_fine']}, open(out, 'w'))
