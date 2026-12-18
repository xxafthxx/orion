"""Screen capture + window report so Claude (or the owner) can SEE what is on the monitors.

Standard library only (ctypes + GDI + zlib), so it runs with any Python on Windows.

Usage (from the ORION folder):
    .venv\\Scripts\\python.exe scripts\\screenshot.py                 # every monitor, one PNG each + window list
    .venv\\Scripts\\python.exe scripts\\screenshot.py --monitor 2     # only monitor 2 (1-based, left to right)
    .venv\\Scripts\\python.exe scripts\\screenshot.py --all           # one PNG of the whole virtual desktop
    .venv\\Scripts\\python.exe scripts\\screenshot.py --window ORION  # one window (PrintWindow, works if covered)
    .venv\\Scripts\\python.exe scripts\\screenshot.py --windows-only  # no images, just the window report
    options: --max-width 1600 (downscale, 0 = full size)  --out data\\screens  --json

PNGs go to data/screens/ (latest files are overwritten: monitor1.png, monitor2.png, all.png, window.png).
The report lists monitors and visible top-level windows in Z order (topmost first) with their rectangles,
the monitor they are on, and whether they are minimised/maximised/foreground.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import struct
import sys
import zlib
from ctypes import wintypes as W
from pathlib import Path

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

# Per-monitor DPI awareness: real pixel coordinates on every display (must run before any other user32 call).
try:
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except Exception:  # noqa: BLE001
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:  # noqa: BLE001
        user32.SetProcessDPIAware()

SRCCOPY, CAPTUREBLT, HALFTONE = 0x00CC0020, 0x40000000, 4
PW_RENDERFULLCONTENT = 2
DWMWA_EXTENDED_FRAME_BOUNDS, DWMWA_CLOAKED = 9, 14
GWL_EXSTYLE, WS_EX_TOOLWINDOW = -20, 0x00000080
SW_SHOWMAXIMIZED = 3

ROOT = Path(__file__).resolve().parent.parent


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG), ("biPlanes", W.WORD),
                ("biBitCount", W.WORD), ("biCompression", W.DWORD), ("biSizeImage", W.DWORD),
                ("biXPelsPerMeter", W.LONG), ("biYPelsPerMeter", W.LONG), ("biClrUsed", W.DWORD),
                ("biClrImportant", W.DWORD)]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", W.DWORD), ("rcMonitor", W.RECT), ("rcWork", W.RECT), ("dwFlags", W.DWORD),
                ("szDevice", W.WCHAR * 32)]


class WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [("length", W.UINT), ("flags", W.UINT), ("showCmd", W.UINT), ("ptMinPosition", W.POINT),
                ("ptMaxPosition", W.POINT), ("rcNormalPosition", W.RECT)]


user32.GetDC.restype = W.HDC
user32.MonitorFromWindow.restype = W.HMONITOR
user32.GetForegroundWindow.restype = W.HWND
gdi32.CreateCompatibleDC.restype = W.HDC
gdi32.CreateCompatibleBitmap.restype = W.HBITMAP
gdi32.SelectObject.restype = W.HGDIOBJ
user32.ReleaseDC.argtypes = [W.HWND, W.HDC]
gdi32.DeleteDC.argtypes = [W.HDC]
gdi32.DeleteObject.argtypes = [W.HGDIOBJ]
gdi32.SelectObject.argtypes = [W.HDC, W.HGDIOBJ]
gdi32.CreateCompatibleBitmap.argtypes = [W.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleDC.argtypes = [W.HDC]
gdi32.BitBlt.argtypes = [W.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.HDC, ctypes.c_int,
                         ctypes.c_int, W.DWORD]
gdi32.StretchBlt.argtypes = [W.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.HDC, ctypes.c_int,
                             ctypes.c_int, ctypes.c_int, ctypes.c_int, W.DWORD]
gdi32.GetDIBits.argtypes = [W.HDC, W.HBITMAP, W.UINT, W.UINT, ctypes.c_void_p, ctypes.c_void_p, W.UINT]
user32.PrintWindow.argtypes = [W.HWND, W.HDC, W.UINT]
user32.MonitorFromWindow.argtypes = [W.HWND, W.DWORD]
user32.GetWindowLongW.argtypes = [W.HWND, ctypes.c_int]
user32.GetDC.argtypes = [W.HWND]
user32.GetMonitorInfoW.argtypes = [W.HMONITOR, ctypes.c_void_p]
user32.IsWindowVisible.argtypes = [W.HWND]
user32.IsIconic.argtypes = [W.HWND]
user32.GetWindow.argtypes = [W.HWND, W.UINT]
user32.GetWindow.restype = W.HWND
user32.GetWindowTextLengthW.argtypes = [W.HWND]
user32.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, ctypes.c_int]
user32.GetWindowPlacement.argtypes = [W.HWND, ctypes.c_void_p]
user32.GetWindowRect.argtypes = [W.HWND, ctypes.c_void_p]
gdi32.SetStretchBltMode.argtypes = [W.HDC, ctypes.c_int]
gdi32.SetBrushOrgEx.argtypes = [W.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
dwmapi.DwmGetWindowAttribute.argtypes = [W.HWND, W.DWORD, ctypes.c_void_p, W.DWORD]


# ---------------------------------------------------------------- monitors and windows

def monitors() -> list[dict]:
    out: list[dict] = []
    proc = ctypes.WINFUNCTYPE(W.BOOL, W.HMONITOR, W.HDC, ctypes.POINTER(W.RECT), W.LPARAM)

    def cb(hmon, _hdc, _rc, _lp):
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(mi)
        user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
        r, w = mi.rcMonitor, mi.rcWork
        out.append({"handle": int(hmon), "device": mi.szDevice, "primary": bool(mi.dwFlags & 1),
                    "rect": [r.left, r.top, r.right, r.bottom], "work": [w.left, w.top, w.right, w.bottom]})
        return True

    user32.EnumDisplayMonitors(None, None, proc(cb), 0)
    out.sort(key=lambda m: (m["rect"][0], m["rect"][1]))       # same numbering as orion/tools/windows.py
    for i, m in enumerate(out, 1):
        m["index"] = i
    return out


def _frame(hwnd) -> list[int]:
    """Visible frame rectangle (without the invisible resize border), falling back to GetWindowRect."""
    r = W.RECT()
    if dwmapi.DwmGetWindowAttribute(W.HWND(hwnd), DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)):
        user32.GetWindowRect(W.HWND(hwnd), ctypes.byref(r))
    return [r.left, r.top, r.right, r.bottom]


def windows(mons: list[dict] | None = None) -> list[dict]:
    """Visible top-level windows that would appear in the taskbar / Alt-Tab, topmost first."""
    mons = mons or monitors()
    by_handle = {m["handle"]: m["index"] for m in mons}
    fg = user32.GetForegroundWindow()
    out: list[dict] = []
    proc = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

    def cb(hwnd, _lp):
        if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):     # GW_OWNER
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if not n:
            return True
        if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
            return True
        cloaked = ctypes.c_int(0)
        dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        if cloaked.value:                                   # other virtual desktop / suspended UWP
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        if buf.value in ("Program Manager",):
            return True
        pl = WINDOWPLACEMENT()
        pl.length = ctypes.sizeof(pl)
        user32.GetWindowPlacement(hwnd, ctypes.byref(pl))
        minimized = bool(user32.IsIconic(hwnd))
        rect = _frame(hwnd)
        out.append({
            "hwnd": int(hwnd), "title": buf.value, "class": cls.value, "rect": rect,
            "size": [rect[2] - rect[0], rect[3] - rect[1]],
            "monitor": by_handle.get(int(user32.MonitorFromWindow(hwnd, 2)) or 0),
            "state": "minimized" if minimized else ("maximized" if pl.showCmd == SW_SHOWMAXIMIZED else "normal"),
            "foreground": bool(fg) and int(hwnd) == int(fg),
        })
        return True

    user32.EnumWindows(proc(cb), 0)
    for z, w in enumerate(out):
        w["z"] = z
    return out


def find_window(part: str) -> dict | None:
    part = part.lower()
    ws = windows()
    return (next((w for w in ws if w["title"].lower() == part), None)
            or next((w for w in ws if part in w["title"].lower()), None))


# ---------------------------------------------------------------- capture

def _read_bitmap(hdc, hbm, w: int, h: int) -> bytes:
    bmi = BITMAPINFOHEADER(biSize=ctypes.sizeof(BITMAPINFOHEADER), biWidth=w, biHeight=-h, biPlanes=1,
                           biBitCount=32, biCompression=0)
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(hdc, hbm, 0, h, buf, ctypes.byref(bmi), 0)
    bgra = buf.raw
    rgb = bytearray(w * h * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = bgra[2::4], bgra[1::4], bgra[0::4]
    return bytes(rgb)


def _scaled(w: int, h: int, max_w: int) -> tuple[int, int]:
    if max_w and w > max_w:
        return max_w, max(1, round(h * max_w / w))
    return w, h


def grab_screen(rect: list[int], max_w: int) -> tuple[int, int, bytes]:
    """Copy a rectangle of the desktop (virtual-screen coordinates), downscaled with GDI halftone."""
    l, t, r, b = rect
    w, h = r - l, b - t
    ow, oh = _scaled(w, h, max_w)
    src = user32.GetDC(None)
    mem = gdi32.CreateCompatibleDC(src)
    hbm = gdi32.CreateCompatibleBitmap(src, ow, oh)
    old = gdi32.SelectObject(mem, hbm)
    try:
        if (ow, oh) == (w, h):
            gdi32.BitBlt(mem, 0, 0, w, h, src, l, t, SRCCOPY | CAPTUREBLT)
        else:
            gdi32.SetStretchBltMode(mem, HALFTONE)
            gdi32.SetBrushOrgEx(mem, 0, 0, None)
            gdi32.StretchBlt(mem, 0, 0, ow, oh, src, l, t, w, h, SRCCOPY | CAPTUREBLT)
        return ow, oh, _read_bitmap(mem, hbm, ow, oh)
    finally:
        gdi32.SelectObject(mem, old)
        gdi32.DeleteObject(hbm)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(None, src)


def grab_window(hwnd: int, max_w: int) -> tuple[int, int, bytes]:
    """Render one window with PrintWindow (works when it is covered; Chrome needs PW_RENDERFULLCONTENT)."""
    wr = W.RECT()
    user32.GetWindowRect(W.HWND(hwnd), ctypes.byref(wr))
    w, h = wr.right - wr.left, wr.bottom - wr.top
    src = user32.GetDC(None)
    mem = gdi32.CreateCompatibleDC(src)
    hbm = gdi32.CreateCompatibleBitmap(src, w, h)
    old = gdi32.SelectObject(mem, hbm)
    small = small_bm = small_old = None
    try:
        user32.PrintWindow(W.HWND(hwnd), mem, PW_RENDERFULLCONTENT)
        # crop the invisible resize border so the image matches the visible frame
        fl, ft, fr, fb = _frame(hwnd)
        cx, cy, cw, ch = fl - wr.left, ft - wr.top, fr - fl, fb - ft
        ow, oh = _scaled(cw, ch, max_w)
        small = gdi32.CreateCompatibleDC(src)
        small_bm = gdi32.CreateCompatibleBitmap(src, ow, oh)
        small_old = gdi32.SelectObject(small, small_bm)
        gdi32.SetStretchBltMode(small, HALFTONE)
        gdi32.SetBrushOrgEx(small, 0, 0, None)
        gdi32.StretchBlt(small, 0, 0, ow, oh, mem, cx, cy, cw, ch, SRCCOPY)
        return ow, oh, _read_bitmap(small, small_bm, ow, oh)
    finally:
        if small:
            gdi32.SelectObject(small, small_old)
            gdi32.DeleteObject(small_bm)
            gdi32.DeleteDC(small)
        gdi32.SelectObject(mem, old)
        gdi32.DeleteObject(hbm)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(None, src)


def write_png(path: Path, w: int, h: int, rgb: bytes) -> None:
    stride = w * 3
    raw = b"".join(b"\x00" + rgb[y * stride:(y + 1) * stride] for y in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


# ---------------------------------------------------------------- report

def report(mons: list[dict], wins: list[dict]) -> str:
    lines = ["MONITORS"]
    for m in mons:
        l, t, r, b = m["rect"]
        lines.append(f"  {m['index']}: {r - l}x{b - t} at ({l},{t})  work={m['work']}"
                     f"{'  PRIMARY' if m['primary'] else ''}  {m['device']}")
    lines.append("WINDOWS (topmost first)")
    for w in wins:
        flag = " *FOREGROUND*" if w["foreground"] else ""
        lines.append(f"  [{w['z']:>2}] mon{w['monitor']} {w['state']:<9} {str(w['rect']):<26} "
                     f"{w['size'][0]}x{w['size'][1]:<5} {w['title'][:70]!r} ({w['class']}){flag}")
    return "\n".join(lines)


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")     # window titles are not always Latin
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--monitor", type=int, help="capture only this monitor (1-based, left to right)")
    ap.add_argument("--all", action="store_true", help="one image of the whole virtual desktop")
    ap.add_argument("--window", help="capture one window whose title contains this text")
    ap.add_argument("--windows-only", action="store_true", help="print the report, no images")
    ap.add_argument("--max-width", type=int, default=1600, help="downscale wider images (0 = full size)")
    ap.add_argument("--out", default=str(ROOT / "data" / "screens"))
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    a = ap.parse_args()

    out = Path(a.out)
    mons = monitors()
    wins = windows(mons)
    files: list[str] = []

    if not a.windows_only:
        if a.window:
            w = find_window(a.window)
            if not w:
                print(f"No visible window title contains {a.window!r}.", file=sys.stderr)
                return 2
            if w["state"] == "minimized":
                print(f"Warning: {w['title']!r} is minimised; the image will be blank.", file=sys.stderr)
            p = out / "window.png"
            write_png(p, *grab_window(w["hwnd"], a.max_width))
            files.append(str(p))
        elif a.all:
            rect = [min(m["rect"][0] for m in mons), min(m["rect"][1] for m in mons),
                    max(m["rect"][2] for m in mons), max(m["rect"][3] for m in mons)]
            p = out / "all.png"
            write_png(p, *grab_screen(rect, a.max_width * max(1, len(mons)) if a.max_width else 0))
            files.append(str(p))
        else:
            chosen = [m for m in mons if a.monitor in (None, m["index"])]
            if not chosen:
                print(f"No monitor {a.monitor}; {len(mons)} connected.", file=sys.stderr)
                return 2
            for m in chosen:
                p = out / f"monitor{m['index']}.png"
                write_png(p, *grab_screen(m["rect"], a.max_width))
                files.append(str(p))

    if a.json:
        print(json.dumps({"files": files, "monitors": mons, "windows": wins}, indent=1))
    else:
        for f in files:
            print("saved", f)
        print(report(mons, wins))
    return 0


if __name__ == "__main__":
    sys.exit(main())
