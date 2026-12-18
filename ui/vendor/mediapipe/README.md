# MediaPipe body and hand models (mirror mode)

Used by `ui/js/mirror.js` and `ui/js/pose-worker.js`: ORION watches the user through the camera and its body copies
their upper body, hands and fingers. Everything runs in the HUD's browser window, on two worker threads (one for the
body, one for the hands) and on the processor; no picture leaves this PC.

Why the processor and not the graphics card: measured on an RTX 3060 PC on 25 Nov 2026 in a private HUD copy
(`scripts/check_mirror_browser.py --hud-only --gpu`), with the models on the graphics card the HUD fell from 75 to 25
frames a second and the body was found 0 times a second; on the processor the HUD keeps its 75 and the body is found
in 34 to 42 ms. `?pose=gpu` on the HUD's address tries the graphics card again (for a PC where it is free).

| File | What | Source | Licence |
|---|---|---|---|
| `vision_bundle.mjs`, `wasm/vision_wasm_module_internal.js`, `wasm/vision_wasm_module_internal.wasm` | MediaPipe Tasks Vision 1.2.3, the runtime in its build for module workers (three files of the npm package) | https://registry.npmjs.org/@mediapipe/tasks-vision/-/tasks-vision-1.2.3.tgz | Apache-2.0 (Google) |
| `pose_landmarker_full.task` | Pose Landmarker, full model, float16 (33 body points) | https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_full/float16/latest/pose_landmarker_full.task | Apache-2.0 (Google) |
| `hand_landmarker.task` | Hand Landmarker, float16 (21 points per hand, two hands) | https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task | Apache-2.0 (Google) |

**Not included in this repository** (the three binaries are 7-15 MB each). `setup.bat` downloads them from the
sources above into this folder; without them the HUD works normally and only mirror mode is unavailable. To update,
replace the files with the same names from a newer package; `scripts/check_mirror_browser.py` checks that both
models still load and that a figure is found.
