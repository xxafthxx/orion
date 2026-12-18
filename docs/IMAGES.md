# Images and local FLUX in ORION

After ORION loads the updated source, use IMAGE, paste an image, or drop it onto the HUD. Attach up to four
PNG/JPEG/WebP images (12 MB and 24 megapixels each), type instructions, and send. Uploads are decoded into
metadata-free PNGs, resized to at most 2048 pixels per side, stored locally under data/images and accessible
only through an authenticated ORION session. Chat history retains image references. USE IMAGE reattaches an
older image for another instruction, including after a restart.

Examples:
- Attach a screenshot: "Explain this error and suggest a fix."
- "Generate a 768 by 768 image of a futuristic workshop using FLUX."
- Reuse an image: "Make a blue variation of this teapot using FLUX."
- "Save that image to Marketing Agency Homepage/assets/hero.png."
- "Use Codex to integrate that saved image into my homepage."

Tools: inspect_image, generate_image and save_image. Image-to-image uses the source as a starting latent,
with a center crop to the requested dimensions; it is not masked inpainting or a promise of exact edits.
Generation uses the installed FLUX.2 Klein BASE 4B workflow: Qwen 3 4B encoder, flux2 VAE, Euler, 20 steps,
CFG 5. The distilled four-step model is not installed and is not silently substituted. No model downloads.

ComfyUI runs at 127.0.0.1:8188 from the folder set in `comfyui.root`. ORION can start it in the background when needed.
Configuration is under comfyui in config.yaml. Generation dimensions are multiples of 64 from 256 to 1024,
with a 20-minute deadline. Progress is reported as queued/rendering, not a fabricated percentage. Stop cancels
only ORION's prompt ID and checks that it left the queue. The shared server is not killed and other jobs are
not interrupted. Cached ComfyUI models are released when its queue is idle; disable with
comfyui.release_idle_models: false if retaining the cache is preferred. Large models compete with Ollama for
RAM/VRAM, so generation can be slower while other models are loaded.

Generated images appear in chat and remain under data/images (ComfyUI also retains its output). save_image
exports PNG/JPEG/WebP into the workspace, configured projects, Desktop or Pictures. Existing files are not
overwritten. This does not automatically modify a website, publish content or send files; request the separate
coding/integration action with your selected coding provider. Other export locations currently require adding
them as a configured project or manually copying the file.

Validation: real FLUX text-to-image and image-to-image outputs inspected; real targeted cancellation confirmed
in 2.3 seconds. Private browser test exercised file selection, synthetic paste/drop, send, actual vision reply,
history reload and reuse. ORION correctly identified an orange teapot. Full quick/private live suite passed
35/35; 9 image regressions passed after the final idle-cache cleanup change. Security suite includes upload,
read and WebSocket attachment authentication tests. No production restart was performed.


## Precise editing (2026-11-19)

Attach a photo, or use SELECT AREA beside a photo already in chat. Paint the part to change, then
choose Use selection and send your instruction. The brush has an eraser, Clear and Invert; Escape
closes the selector without stopping unrelated tasks. A source and its selection occupy two of the
four attachment slots. The selection currently belongs to that message; select again for a new edit.

- Recolor: paint the suit (avoid skin/shirt/background), then say "Change only the selected suit to
  navy blue. Keep everything else identical. Use recolor mode." This uses local FLUX reference editing to regenerate natural material, folds and lighting in the
  requested color. It does not tint pixels. The selection's accuracy determines the edges; inspect
  the generated result for alignment and fabric/detail quality.
- Background removal: paint the subject to KEEP, then say "Remove the background, keep the selected
  subject, use cutout mode." Unselected pixels become transparent; selected subject colors stay intact.
  This is a manual cutout, not automatic hair/subject segmentation. Export PNG/WebP to retain alpha.
- Other edits: edit_image uses FLUX ReferenceLatent conditioning for instructed reference editing.
  With a mask the result is composited into the original; outside the mask pixels remain unchanged.
  Without a mask face identity and incidental details are not guaranteed. This is separate from
  generate_image's older image-to-image variation workflow.

The original artifact is never overwritten. Exact preservation refers to ORION's normalized upload
(maximum 2048 pixels per side), not the original camera file before upload normalization.

Image requests are now validated before a background task starts. FLUX recolor requires a valid single
color and mask; a missing color can be resolved from a clear instruction such as "to navy blue".
A same-photo follow-up can reuse the earlier selection, while a different photo cannot inherit it.
Requests containing multiple colors/accents with a selection use generative FLUX reference editing
with the complete instructions. For exact separate colors, use separate selections and recolor each.
Automatic suit/subject segmentation is not available. A mask legend's white/black labels are never
interpreted as requested colors. No job should be announced when required parameters are invalid.
