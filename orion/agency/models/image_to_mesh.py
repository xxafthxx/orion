"""One picture of one object in, one raw mesh out, with the local TripoSG. Runs in the generator's own Python:

    <gen3d>/env-triposg/Scripts/python.exe image_to_mesh.py <gen3d folder> <picture.png> <out.glb> [--seed 1] [--depth 8]

The picture is ORION's own: a pale object on a plain dark ground, which is what makes the cut-out certain without
a background-removal model. The mask is the pale blob; holes inside it stay part of the object.
"""
import argparse
import sys
import time
import types
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("gen3d"); ap.add_argument("picture"); ap.add_argument("out")
ap.add_argument("--seed", type=int, default=1)
ap.add_argument("--depth", type=int, default=8, help="the mesh grid is 2^depth a side: 8 is about 600,000 triangles, 9 four times that")
ap.add_argument("--steps", type=int, default=50)
a = ap.parse_args()
HERE = Path(a.gen3d).resolve()
sys.modules.setdefault("diso", types.SimpleNamespace(DiffDMC=None))     # only its unused import is needed
sys.path[:0] = [str(HERE / "TripoSG"), str(HERE / "TripoSG" / "scripts")]

import cv2  # noqa: E402
import numpy as np  # noqa: E402

bgr = cv2.imread(a.picture, cv2.IMREAD_COLOR)
grey = cv2.GaussianBlur(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), (5, 5), 0)
edge = np.concatenate([grey[:30].ravel(), grey[-30:].ravel(), grey[:, :30].ravel(), grey[:, -30:].ravel()])
ground = float(np.median(edge))
mask = (np.abs(grey.astype(np.float32) - ground) > 34).astype(np.uint8)
mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
n, lab, stats, _ = cv2.connectedComponentsWithStats(mask)
if n < 2:
    raise SystemExit("CUTOUT nothing stands out from the background")
big = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
mask = (lab == big).astype(np.uint8)
cnt, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
mask = cv2.drawContours(np.zeros_like(mask), cnt, -1, 1, cv2.FILLED)
covers = float(mask.mean())
x, y, w, h, _ = stats[big]
touches = x <= 1 or y <= 1 or x + w >= mask.shape[1] - 1 or y + h >= mask.shape[0] - 1
print(f"CUTOUT covers {covers * 100:.1f}% touches_edge {touches}", flush=True)
if covers < 0.04 or covers > 0.85:
    raise SystemExit("CUTOUT the object is not clearly separate from the background")
mask = cv2.erode(mask, np.ones((3, 3), np.uint8))
alpha = cv2.GaussianBlur(mask.astype(np.float32), (3, 3), 0)
cut = Path(a.out).with_suffix(".cutout.png")
cv2.imwrite(str(cut), np.dstack([bgr, (alpha * 255).astype(np.uint8)]))

import torch  # noqa: E402
import trimesh  # noqa: E402
from image_process import prepare_image  # noqa: E402
from triposg.pipelines.pipeline_triposg import TripoSGPipeline  # noqa: E402

t = time.time()
pipe = TripoSGPipeline.from_pretrained(str(HERE / "weights" / "TripoSG")).to("cuda", torch.float16)
img = prepare_image(str(cut), bg_color=np.array([1.0, 1.0, 1.0]), rmbg_net=None)
v, f = pipe(image=img, generator=torch.Generator(device="cuda").manual_seed(a.seed), num_inference_steps=a.steps, guidance_scale=7.0,
            use_flash_decoder=False, hierarchical_octree_depth=a.depth).samples[0]
trimesh.Trimesh(v.astype(np.float32), np.ascontiguousarray(f)).export(a.out)
print(f"MESH triangles {len(f)} seconds {time.time() - t:.0f} vram_gb {torch.cuda.max_memory_allocated() / 2**30:.1f}", flush=True)
