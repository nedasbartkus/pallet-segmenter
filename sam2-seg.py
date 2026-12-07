"""Run stock SAM2.1 Large on a folder of images.

Modes:
  auto   - SAM2AutomaticMaskGenerator, no prompts (good first look)
  boxes  - box prompts from a JSON file: {"frame.jpg": [[x0,y0,x1,y1], ...]}

Outputs per image: <name>_labels.png (uint16 instance map, 0 = background)
and <name>_overlay.jpg (contours drawn on the image).

Untested on your setup: check the first image or two before a full run.
"""
import argparse
import glob
import json
import os

import cv2
import numpy as np
import torch
from sam2.automatic_mask_generator import SAM2AutomaticMaskGenerator
from sam2.build_sam import build_sam2
from sam2.sam2_image_predictor import SAM2ImagePredictor


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--images", required=True, help="folder with .jpg/.png frames")
    ap.add_argument("--out", required=True)
    ap.add_argument("--checkpoint", default="weights/SAM2_pretrained/sam2.1_hiera_large.pt")
    ap.add_argument("--config", default="configs/sam2.1/sam2.1_hiera_l.yaml")
    ap.add_argument("--mode", choices=["auto", "boxes"], default="auto")
    ap.add_argument("--boxes", help="JSON of boxes per image (boxes mode)")
    ap.add_argument("--max-images", type=int, default=5)
    ap.add_argument("--min-area", type=int, default=100)
    ap.add_argument("--max-area", type=int, default=200000)
    ap.add_argument("--min-contrast", type=float, default=25.0)
    a = ap.parse_args()

    os.makedirs(a.out, exist_ok=True)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    print("device:", device)

    sam2 = build_sam2(a.config, a.checkpoint, device=device, apply_postprocessing=False)
    generator = SAM2AutomaticMaskGenerator(
        sam2,
        points_per_side=64,
        points_per_batch=8,
        crop_n_layers=1,
        crop_n_points_downscale_factor=2,
        pred_iou_thresh=0.8,
        stability_score_thresh=0.9,
    ) if a.mode == "auto" else None
    predictor = SAM2ImagePredictor(sam2) if a.mode == "boxes" else None
    boxes = json.load(open(a.boxes)) if a.mode == "boxes" else {}

    paths = sorted(glob.glob(os.path.join(a.images, "*.jpg")) +
                   glob.glob(os.path.join(a.images, "*.png")))[: a.max_images]

    for p in paths:
        name = os.path.basename(p)
        stem = os.path.splitext(name)[0]
        img = cv2.cvtColor(cv2.imread(p), cv2.COLOR_BGR2RGB)
        masks = []
        with torch.inference_mode(), torch.autocast(device, dtype=torch.bfloat16):
            if a.mode == "auto":
                for m in generator.generate(img):
                    if a.min_area <= m["area"] <= a.max_area:
                        masks.append(m["segmentation"])
            else:
                predictor.set_image(img)
                for box in boxes.get(name, []):
                    m, _, _ = predictor.predict(box=np.array(box), multimask_output=False)
                    masks.append(m[0].astype(bool))

        bgr = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
        before = len(masks)
        masks = [m for m in masks if edge_contrast(bgr, m) >= a.min_contrast]
        print(f"  removed {before - len(masks)} low-contrast masks")

        # paint large masks first so small ones stay visible on top
        masks.sort(key=lambda m: -int(m.sum()))
        labels = np.zeros(img.shape[:2], np.uint16)
        vis = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
        for i, m in enumerate(masks, 1):
            labels[m] = i
            cnts, _ = cv2.findContours(m.astype(np.uint8), cv2.RETR_EXTERNAL,
                                       cv2.CHAIN_APPROX_SIMPLE)
            cv2.drawContours(vis, cnts, -1, (0, 255, 0), 2)

        cv2.imwrite(os.path.join(a.out, f"{stem}_labels.png"), labels)
        cv2.imwrite(os.path.join(a.out, f"{stem}_overlay.jpg"), vis)
        print(f"{name}: {len(masks)} masks")

def edge_contrast(img_bgr, m, pad=30):
    """90th-percentile colour distance between mask pixels and the ring around them."""
    x, y, w, h = cv2.boundingRect(m.astype(np.uint8))
    x0, y0 = max(x - pad, 0), max(y - pad, 0)
    x1, y1 = min(x + w + pad, img_bgr.shape[1]), min(y + h + pad, img_bgr.shape[0])
    sub = m[y0:y1, x0:x1].astype(np.uint8)
    patch = img_bgr[y0:y1, x0:x1].astype(np.float32)
    k_small = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))
    k_big = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (51, 51))
    ring = (cv2.dilate(sub, k_big) - cv2.dilate(sub, k_small)) > 0
    inside = sub > 0
    if ring.sum() < 10 or inside.sum() < 10:
        return 0.0
    bg = patch[ring].mean(axis=0)
    return float(np.percentile(np.linalg.norm(patch[inside] - bg, axis=1), 90))

if __name__ == "__main__":
    main()
