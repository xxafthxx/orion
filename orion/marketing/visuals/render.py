"""Render HTML to PNG images and MP4 videos with headless Chrome (+ ffmpeg for video).

Videos are rendered frame by frame: CSS animations are paused and stepped to exact times, so
every frame is sharp and the timing is identical on every run, regardless of PC speed.
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from ..config import DATA, settings

log = logging.getLogger(__name__)
RENDER_DIR = DATA / "render"
# Set by ORION (tools/marketing.py) to watch a video being drawn: called as PROGRESS(frame, total, jpg_path).
PROGRESS = None


def ffmpeg_exe() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as e:  # noqa: BLE001
        raise RuntimeError("ffmpeg not found. Run setup.bat again (installs imageio-ffmpeg).") from e


class Renderer:
    """Use as a context manager; reuses one headless browser for several renders."""

    def __enter__(self):
        self._pw = sync_playwright().start()
        channel = settings()["browser"].get("channel") or None
        try:
            self.browser = self._pw.chromium.launch(channel=channel, headless=True,
                                                    args=["--allow-file-access-from-files"])
        except Exception:  # noqa: BLE001  (fall back to Playwright's bundled Chromium if installed)
            self.browser = self._pw.chromium.launch(headless=True, args=["--allow-file-access-from-files"])
        return self

    def __exit__(self, *exc):
        try:
            self.browser.close()
        finally:
            self._pw.stop()

    def _open(self, html: str, size: tuple[int, int]):
        RENDER_DIR.mkdir(parents=True, exist_ok=True)
        f = tempfile.NamedTemporaryFile("w", suffix=".html", dir=RENDER_DIR, delete=False, encoding="utf-8")
        f.write(html)
        f.close()
        page = self.browser.new_page(viewport={"width": size[0], "height": size[1]}, device_scale_factor=1)
        page.goto(Path(f.name).as_uri())
        page.wait_for_function("window.__ready === true", timeout=30000)
        return page, Path(f.name)

    def png(self, html: str, size: tuple[int, int], out: Path) -> Path:
        page, tmp = self._open(html, size)
        try:
            page.evaluate("document.getAnimations().forEach(a => { a.pause(); a.currentTime = 1e7; })")
            page.screenshot(path=str(out), clip={"x": 0, "y": 0, "width": size[0], "height": size[1]})
        finally:
            page.close()
            tmp.unlink(missing_ok=True)
        return out

    def mp4(self, html: str, size: tuple[int, int], out: Path, fps: int = 30) -> Path:
        page, tmp = self._open(html, size)
        frames = Path(tempfile.mkdtemp(dir=RENDER_DIR))
        try:
            duration = float(page.evaluate("+(document.body.dataset.duration || 8)"))
            fps = int(page.evaluate(f"+(document.body.dataset.fps || {fps})"))
            page.evaluate("document.getAnimations().forEach(a => a.pause())")
            n = int(duration * fps)
            for i in range(n):
                t = i * 1000 / fps
                # CSS animations are stepped to the exact time; templates can also drive
                # elements from script with window.__seek(seconds) for precise, eased motion.
                page.evaluate(f"document.getAnimations().forEach(a => a.currentTime = {t});"
                              f"if (window.__seek) window.__seek({t / 1000});")
                page.screenshot(path=str(frames / f"f{i:05d}.jpg"), type="jpeg", quality=92,
                                clip={"x": 0, "y": 0, "width": size[0], "height": size[1]})
                if PROGRESS and (i % 12 == 0 or i == n - 1):
                    try:
                        PROGRESS(i + 1, n, frames / f"f{i:05d}.jpg")
                    except Exception:  # noqa: BLE001  (display only)
                        pass
            cmd = [ffmpeg_exe(), "-y", "-loglevel", "error", "-framerate", str(fps), "-i", str(frames / "f%05d.jpg"),
                   "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
                   "-movflags", "+faststart", str(out)]
            r = subprocess.run(cmd, capture_output=True, text=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode != 0:
                raise RuntimeError(f"ffmpeg failed: {r.stderr[-500:]}")
        finally:
            page.close()
            tmp.unlink(missing_ok=True)
            shutil.rmtree(frames, ignore_errors=True)
        return out
