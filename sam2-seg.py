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
    a = ap.parse_args()

    os.makedirs(a.out, exist_ok=True)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    print("device:", device)

    sam2 = build_sam2(a.config, a.checkpoint, device=device, apply_postprocessing=False)
    generator = SAM2AutomaticMaskGenerator(sam2, points_per_batch=8) if a.mode == "auto" else None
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


if __name__ == "__main__":
    main()
