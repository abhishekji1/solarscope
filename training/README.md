# Training: roof and obstacle segmentation (deferred)

The blueprint's go/no-go decision is to **proceed with footprint-based estimates and defer automated
obstacle detection and shading until suitable imagery and elevation data are available.**

SolarScope v0.1 follows it. There is no trained model, no dataset and no weights in this repository.
Obstacles are entered by the user, with heights, and shading is computed analytically (see
`docs/METHODOLOGY.md`).

## Why it stays deferred

1. **Imagery licence.** Residential obstacles (water tanks, stair rooms, AC units) need imagery at roughly
   30 cm or finer. Sentinel-2's 10 m pixels cannot resolve them. The free basemaps (Esri World Imagery)
   allow display but not bulk download or ML inference. Commercial imagery or the Google Solar API needs
   a paid licence.
2. **Labels.** Public datasets (Inria Aerial, SpaceNet) label building footprints, not roof obstacles. A
   custom-labelled set of a few thousand Indian rooftops would be needed for YOLO-seg obstacle detection.
3. **Elevation.** Pitch and DSM ray casting need a DSM or LiDAR, which is not openly available for most
   Indian cities.

## Plan once the go criteria are met

| Step | Kaggle notebook | Output |
|---|---|---|
| 1 | `01_acquisition_audit`: licence check, tile sampling, region split (hold out whole cities) | dataset licence record, split IDs |
| 2 | `02_preprocess`: tiles at 0.3 m, masks for roof / obstacle / existing panels | versioned dataset, checksums |
| 3 | `03_baseline`: U-Net (ResNet-34) roof segmentation | IoU/Dice on the held-out region |
| 4 | `04_advanced`: SegFormer-B2 roofs + YOLO-seg obstacles | mask AP, latency on CPU |
| 5 | `05_evaluate`: geometry area MAE vs surveyed roofs, layout-count error vs manual layouts | evaluation report |
| 6 | `06_export`: ONNX export with checksums, to a private model registry (HF Hub / S3) | model artefact and card |

**Integration point.** Predicted obstacle polygons would feed the same `obstacles` list the UI produces
today, with model confidence attached. No change to the layout, shading or energy stages is needed.

**Go criteria:**
- licensed imagery at ≤ 0.3 m for the target region;
- at least 2,000 labelled roofs across at least 3 cities;
- a held-out-region IoU ≥ 0.85 (roof) and mask AP50 ≥ 0.6 (obstacles) before the model replaces manual
  entry. Below that, keep it as a suggestion that the user confirms.
