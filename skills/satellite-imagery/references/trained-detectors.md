# Trained vessel detectors (vesselnet.py): whole tiles and scenes

```
vesselnet.py setup                                       # one-off: models + their venv (~6 GB, 10-20 min)
vesselnet.py s2 ITEM [ITEM ...] [--min-length M] [--out DIR]   # Sentinel-2 tiles (ITEM from s2tool scenes)
vesselnet.py s1 ITEM [--historical ITEM] [--threshold 0.7] [--min-length M] [--out DIR]   # Sentinel-1 GRD scene
vesselnet.py sheet DIR [DIR ...] [--min-length M] [--top 24] [--sheet PNG]   # redo the table and contact sheet
```
These are the detectors Ai2 runs for Skylight ([allenai/rslearn_projects](https://github.com/allenai/rslearn_projects),
Apache-2.0): Faster R-CNN on Swin backbones, plus a second model per satellite that predicts each
vessel's length, width, type, speed and heading. Use them for wide searches (whole 110 km tiles or
250 km scenes), rough seas, or a short list of big ships; use `s2tool.py ships` and `s1tool.py ships`
for small boxes, fixed-object and ghost flags, and calibrated radar values.

- Inputs: `s2` takes an Earth Search L2A id from `s2tool.py scenes` (it finds the matching L1C
  product, which the model reads from Google's public Sentinel-2 bucket) or an L1C product id. L1C
  appears ~1-2 h after the pass, earlier than L2A. `s1` takes a GRD id from `s1tool.py scenes`,
  picks a historical scene of the same relative orbit ~60 days earlier (the model compares the two
  to tell ships from fixed structures; override with `--historical`), and downloads both as VV/VH
  GRD from Planetary Computer (~1.6 GB per scene, cached in `$VESSELNET_HOME/s1`). GRD appears ~4 h
  after the pass.
- Output in `vesselnet_out/<scene>/` (or `--out`): `out.geojson` (one point per vessel with score
  and attributes), `crops/` (RGB or VV/VH chips), and `sheet.png`, a contact sheet of the longest
  detections with their predicted size, type, speed and heading. The table it prints is sorted by
  predicted length. Neighbouring S2 tiles overlap, so the same ship can appear in two runs; `sheet`
  over several directories merges them.
- Ai2 drops detections within 50 m of known marine infrastructure. The S1 score threshold
  defaults to Ai2's 0.7, which suits a search for one ship. Before calling any detection
  unexplained or a "dark" ship, use only those scoring >= 0.9: on the AIS benchmark that cost 3 of
  99 ships and cut unexplained detections from 4.8 to 1.2 per 1000 km2. The S2 detector reports
  nothing below a score of ~0.83, so it has no threshold to lower.
- Sentinel-2 misses ships near cloud, not only under it: thin cloud or cumulus within ~300 m hid
  more than half the ships it missed. A miss in a cloudy scene means nothing; use Sentinel-1.
- Ship types: `cargo`, `tanker`, `passenger`, `service`, `tug`, `pleasure`, `fishing`,
  `enforcement`, `sar`. They come from AIS training labels and there is no military class: a
  warship gets one of these (the two carriers below came out as "tanker" and "passenger"). Never
  report the type of a possible warship. Use the predicted length and the crop instead. For
  merchant ships and fishing boats the type is usually right (Sentinel-1 70/86 against AIS, all 20
  fishing boats; the usual error is tanker called cargo); say it is the model's guess.
- Length is the useful attribute. To shortlist a big ship, filter with `--min-length` (for a
  284 m carrier, 230 m) and look at the crops: a carrier is a wide, uniform grey block in
  Sentinel-2 and a broad diffuse patch in Sentinel-1 VH, while merchant ships are narrow, often
  with red or multicoloured decks, and show as bright lines with wakes in radar. Sentinel-1
  widths come out low (38 m for a 73 m wide carrier). Confirm candidates with `s2tool.py crop` or
  `s1tool.py ships`, and never name a ship from the model alone.
- Times on an Apple M3 Pro (MPS): ~3.5 min per Sentinel-2 tile, ~25 min per Sentinel-1 scene plus
  downloads. A CUDA GPU is much faster. If a run fails, the log is `log.txt` in the output
  directory.
- AIS benchmark (Danish waters, 12 Oct 2026; same boxes, open-water mask and matching as the
  `s1tool.py` benchmark). Sentinel-1 (99 ships, 15,200 km2): found at score >= 0.9 46/47 ships
  >= 100 m, 14/16 at 50-100 m, 21/26 at 15-50 m, 6/9 under 15 m; 1.2 unexplained per 1000 km2.
  Sentinel-2 (88 ships on 11,700 km2 of clear water): 17/35 with no cloud within 300 m (6/6
  >= 100 m, 3/4 at 50-100 m, 7/15 at 15-50 m, 0/8 under 15 m), 20/53 with cloud nearby; 0.6
  unexplained per 1000 km2. Attributes against AIS (S1 / S2): length median error 6 m / 4 m,
  heading 4 / 3 deg (no 180 deg flips), speed 0.8 / 0.3 kt. One pass each.
- Validation (two known carriers, Oct 2026, positions from a public Bluesky analyst): HMS Queen
  Elizabeth in Sentinel-2B, 13 Oct, tile T30UUB: found 30 m from the true position, score 1.00,
  275 x 48 m. HMS Prince of Wales in Sentinel-1D, 18 Oct 17:49Z: found 70 m away, score 0.92,
  277 x 38 m, one of 12 detections of 230 m or more out of 297. Ai2 reports 77% precision and 79%
  recall for the Sentinel-2 detector on its validation set. Details in `validation.md`.
