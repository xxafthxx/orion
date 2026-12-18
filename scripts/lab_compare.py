"""Put a lab screenshot under the design reference, for judging the embodiment by eye.

    python scripts/lab_compare.py t-greet            -> data/lab/compare.jpg (reference on top, ours below)
Uses design-reference/orion-target.png when the owner has saved it, else the lower-resolution preview capture.
"""
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
REF = next((p for p in (ROOT / "design-reference" / "orion-target.png", ROOT / "design-reference" / "orion-target-preview.jpg") if p.exists()), None)


def main() -> int:
    name = sys.argv[1] if len(sys.argv) > 1 else "t-greet"
    ours = Image.open(ROOT / "data" / "lab" / f"{name}.png").convert("RGB").resize((1000, 563))
    sheet = Image.new("RGB", (1000, 1126))
    if REF:
        sheet.paste(Image.open(REF).convert("RGB").resize((1000, 563)), (0, 0))
    sheet.paste(ours, (0, 563))
    sheet.save(ROOT / "data" / "lab" / "compare.jpg", quality=88)
    # close-ups of the figure only, side by side
    crop = (300, 0, 760, 520)
    close = Image.new("RGB", (920, 520))
    if REF:
        close.paste(Image.open(REF).convert("RGB").resize((1000, 563)).crop(crop), (0, 0))
    close.paste(ours.crop(crop), (460, 0))
    close.save(ROOT / "data" / "lab" / "compare-close.jpg", quality=90)
    print("WROTE compare.jpg, compare-close.jpg using", REF.name if REF else "no reference")
    return 0


if __name__ == "__main__":
    sys.exit(main())
