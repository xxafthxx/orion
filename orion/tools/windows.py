"""Window control (pywin32): find, move and tile real windows so you can watch ORION work."""
from __future__ import annotations

from .. import control

import ctypes
import re
import subprocess
import time
from ctypes import wintypes

import win32api
import win32con
import win32gui
import win32process

from ..config import chrome_path

ORION_TITLE = "ORION"
SPLIT = 0.40          # ORION keeps this share of the screen (left) while a work window is open


def monitors() -> list[dict]:
    """All displays, left to right: [{index (1-based), work (l, t, r, b), primary}]."""
    out = []
    for h, _, _ in win32api.EnumDisplayMonitors():
        m = win32api.GetMonitorInfo(h)
        out.append({"handle": int(h), "work": tuple(m["Work"]), "primary": bool(m["Flags"] & 1)})
    out.sort(key=lambda m: (m["work"][0], m["work"][1]))
    for i, m in enumerate(out, 1):
        m["index"] = i
    return out


def monitor_of(hwnd: int | None) -> dict:
    """The display a window is on (the primary one when there is no window)."""
    mons = monitors()
    if hwnd:
        try:
            h = int(win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST))
            for m in mons:
                if m["handle"] == h:
                    return m
        except Exception:  # noqa: BLE001
            pass
    return next((m for m in mons if m["primary"]), mons[0])


def other_monitor() -> dict | None:
    """A display ORION is not on, if there is one: work windows go there so both stay full size."""
    home = monitor_of(orion_hwnd())
    rest = [m for m in monitors() if m["handle"] != home["handle"]]
    return rest[0] if rest else None


def work_area() -> tuple[int, int, int, int]:
    """Usable area (left, top, right, bottom) of the display ORION is on."""
    return monitor_of(orion_hwnd())["work"]


def pick_monitor(which: str, current: dict) -> dict | None:
    mons = monitors()
    w = str(which or "next").lower().strip()
    if w in ("next", "other", "another", ""):
        return mons[current["index"] % len(mons)] if len(mons) > 1 else None
    if w in ("second", "secondary"):
        return next((m for m in mons if not m["primary"]), None)
    if w in ("primary", "main", "first"):
        return next((m for m in mons if m["primary"]), mons[0])
    if w == "left":
        return mons[0]
    if w == "right":
        return mons[-1]
    digits = "".join(ch for ch in w if ch.isdigit())
    if digits and 1 <= int(digits) <= len(mons):
        return mons[int(digits) - 1]
    return None


def put_on(hwnd: int, mon: dict, rect: tuple[int, int, int, int] | None = None, maximize: bool = True) -> None:
    """Put a window on a display. SetWindowPlacement is used because apps such as Chrome maximise onto the
    display of their remembered 'normal' rectangle, not where MoveWindow last left them."""
    l, t, r, b = mon["work"]
    rect = rect or (l + 60, t + 60, l + 60 + min(1280, r - l - 120), t + 60 + min(800, b - t - 120))
    try:
        pl = list(win32gui.GetWindowPlacement(hwnd))
        pl[1], pl[4] = win32con.SW_SHOWNORMAL, rect
        win32gui.SetWindowPlacement(hwnd, tuple(pl))
        if maximize:
            control.sleep(0.25)
            win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
            control.sleep(0.25)
            if monitor_of(hwnd)["handle"] != mon["handle"]:        # the app refused: fill the display by hand
                place(hwnd, l, t, r - l, b - t, front=False)
    except Exception:  # noqa: BLE001
        pass
    bring_to_front(hwnd)


def move_to_monitor(hwnd: int, which: str = "next", maximize: bool | None = None) -> str:
    """Move a window to another display, keeping it maximised if it was."""
    cur = monitor_of(hwnd)
    dst = pick_monitor(which, cur)
    if dst is None:
        n = len(monitors())
        return "Only one monitor is connected." if n < 2 else f"There is no monitor '{which}'; {n} are connected."
    name = win32gui.GetWindowText(hwnd) or "The window"
    if dst["handle"] == cur["handle"]:
        return f"{name} is already on monitor {dst['index']}."
    was_max = win32gui.GetWindowPlacement(hwnd)[1] == win32con.SW_SHOWMAXIMIZED
    l, t, r, b = dst["work"]
    if was_max or maximize:
        put_on(hwnd, dst)
    else:                                       # keep its size and its position relative to the display
        cl, ct, _, _ = cur["work"]
        wl, wt, wr, wb = win32gui.GetWindowRect(hwnd)
        w, h = min(wr - wl, r - l), min(wb - wt, b - t)
        x, y = max(l, min(l + (wl - cl), r - w)), max(t, min(t + (wt - ct), b - h))
        put_on(hwnd, dst, (x, y, x + w, y + h), maximize=False)
    return f"Moved {name} to monitor {dst['index']}."


_dwm = ctypes.WinDLL("dwmapi")
_dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
SKIP_TITLES = ("Program Manager", "Windows Input Experience", "Settings")


def _cloaked(hwnd: int) -> bool:
    """Hidden by Windows (another virtual desktop, a suspended Store app) although 'visible'."""
    v = ctypes.c_int(0)
    try:
        _dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(v), ctypes.sizeof(v))
    except Exception:  # noqa: BLE001
        return False
    return bool(v.value)


def top_windows() -> list[tuple[int, str]]:
    """Real application windows in Z order (topmost first), minimised ones included."""
    out: list[tuple[int, str]] = []

    def cb(hwnd, _):
        try:
            if not win32gui.IsWindowVisible(hwnd) or win32gui.GetWindow(hwnd, win32con.GW_OWNER):
                return True
            title = win32gui.GetWindowText(hwnd)
            if not title or title in SKIP_TITLES:
                return True
            ex = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            if ex & (win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_NOACTIVATE) or \
                    (ex & win32con.WS_EX_TRANSPARENT and ex & win32con.WS_EX_LAYERED):
                return True                                   # overlays, tool palettes, click-through layers
            if _cloaked(hwnd) or win32gui.GetClassName(hwnd).startswith("Cua."):
                return True
            if not win32gui.IsIconic(hwnd):
                l, t, r, b = win32gui.GetWindowRect(hwnd)
                if r - l <= 120 or b - t <= 80:
                    return True
            out.append((hwnd, title))
        except Exception:  # noqa: BLE001
            pass
        return True

    win32gui.EnumWindows(cb, None)
    return out


def orion_hwnd() -> int | None:
    for hwnd, title in top_windows():
        if title == ORION_TITLE or title.startswith(ORION_TITLE + " "):
            if win32gui.GetClassName(hwnd).startswith("Chrome_WidgetWin"):
                return hwnd
    return None


NOISE_WORDS = {"the", "a", "an", "window", "windows", "app", "application", "google", "chrome", "browser", "page",
               "tab", "screen", "one", "my", "code"}


def find_all(title_part: str, include_orion: bool = False) -> list[int]:
    """Windows whose title matches, best match first, then topmost first. Spoken names are loose, so match the
    whole phrase, then every word, then any distinctive word ("the Facebook window" -> "Facebook - Google Chrome")."""
    part = re.sub(r"\s+", " ", title_part.lower()).strip()
    part = {"cloud code": "claude", "claude code": "claude", "cloud": "claude"}.get(part, part)
    me = None if include_orion else orion_hwnd()
    wins = [(h, t.lower()) for h, t in top_windows() if h != me]
    words = [w for w in re.findall(r"[\w']+", part)]
    keys = [w for w in words if w not in NOISE_WORDS] or words
    for test in (lambda t: part in t, lambda t: all(w in t for w in words), lambda t: all(w in t for w in keys),
                 lambda t: any(len(w) > 2 and w in t for w in keys)):
        hit = [h for h, t in wins if test(t)]
        if hit:
            return hit
    return []


def find(title_part: str) -> int | None:
    hit = find_all(title_part)
    return hit[0] if hit else None


def _rect(hwnd: int) -> tuple[int, int, int, int]:
    try:
        return win32gui.GetWindowRect(hwnd)
    except Exception:  # noqa: BLE001
        return 0, 0, 0, 0


def covered_by(hwnd: int) -> list[str]:
    """Titles of windows stacked above this one that hide a real part of it (what the user actually sees)."""
    l, t, r, b = _rect(hwnd)
    area = max(1, (r - l) * (b - t))
    out = []
    for h, title in top_windows():
        if h == hwnd:
            break
        if win32gui.IsIconic(h):
            continue
        ol, ot, o_r, ob = _rect(h)
        w, hh = min(r, o_r) - max(l, ol), min(b, ob) - max(t, ot)
        if w > 0 and hh > 0 and w * hh / area > 0.2:
            out.append(title)
    return out


def state(hwnd: int) -> str:
    if win32gui.IsIconic(hwnd):
        return "minimized"
    return "maximized" if win32gui.GetWindowPlacement(hwnd)[1] == win32con.SW_SHOWMAXIMIZED else "normal"


def describe() -> list[dict]:
    """What is really on the desktop right now, topmost first."""
    fg, me, out = win32gui.GetForegroundWindow(), orion_hwnd(), []
    for z, (h, title) in enumerate(top_windows(), 1):
        st = state(h)
        cov = [] if st == "minimized" else covered_by(h)
        out.append({"hwnd": h, "title": title, "z": z, "monitor": monitor_of(h)["index"], "state": st,
                    "active": h == fg, "is_orion": h == me, "covered_by": cov,
                    "visible": st != "minimized" and not cov})
    return out


def status_line(hwnd: int) -> str:
    """One honest sentence about a window, for tool results."""
    title = win32gui.GetWindowText(hwnd) or "The window"
    st = state(hwnd)
    if st == "minimized":
        return f"'{title}' is minimised."
    cov = covered_by(hwnd)
    where = f"on monitor {monitor_of(hwnd)['index']}, {'maximised' if st == 'maximized' else 'not maximised'}"
    if cov:
        return f"'{title}' is {where}, but it is still covered by: {', '.join(c[:40] for c in cov[:3])}."
    return f"'{title}' is in front and fully visible {where}."


def bring_to_front(hwnd: int) -> bool:
    """Really raise a window. Windows refuses SetForegroundWindow from a background program (the taskbar button
    just flashes), so this escalates: plain call, the Alt-key unlock, attaching to the foreground thread, and
    finally a topmost/not-topmost flip, which raises the window even when focus is refused."""
    try:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        for attempt in range(3):
            attached = None
            try:
                if attempt == 1:
                    win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
                elif attempt == 2:
                    fg = win32gui.GetForegroundWindow()
                    if fg:
                        attached = (win32api.GetCurrentThreadId(), win32process.GetWindowThreadProcessId(fg)[0])
                        win32process.AttachThreadInput(attached[0], attached[1], True)
                win32gui.BringWindowToTop(hwnd)
                win32gui.SetForegroundWindow(hwnd)
            except Exception:  # noqa: BLE001
                pass
            finally:
                if attempt == 1:
                    win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
                if attached:
                    try:
                        win32process.AttachThreadInput(attached[0], attached[1], False)
                    except Exception:  # noqa: BLE001
                        pass
            control.sleep(0.1)
            if win32gui.GetForegroundWindow() == hwnd:
                break
        flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW
        if win32gui.GetForegroundWindow() != hwnd:
            flags |= win32con.SWP_NOACTIVATE
        win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0, flags)
        win32gui.SetWindowPos(hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0, flags)
        control.sleep(0.1)
    except Exception:  # noqa: BLE001
        pass
    return not covered_by(hwnd)


def set_state(hwnd: int, action: str) -> None:
    """maximize / minimize / restore, in a way apps accept."""
    if action == "minimize":
        win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
        return
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        control.sleep(0.15)
    if action == "maximize":
        win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
        control.sleep(0.25)
        if state(hwnd) != "maximized":                         # some apps ignore ShowWindow: ask like a user would
            win32gui.PostMessage(hwnd, win32con.WM_SYSCOMMAND, win32con.SC_MAXIMIZE, 0)
            control.sleep(0.3)
    elif action == "restore" and state(hwnd) == "maximized":
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    control.sleep(0.1)


def place(hwnd: int, x: int, y: int, w: int, h: int, front: bool = True) -> None:
    try:
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        # Chrome windows carry an invisible ~7 px resize border; overlap it so tiles sit flush.
        win32gui.MoveWindow(hwnd, x - 7, y, w + 14, h + 7, True)
        if front:
            bring_to_front(hwnd)
    except Exception:  # noqa: BLE001
        pass


def glide(hwnd: int, x: int, y: int, w: int, h: int, steps: int = 10) -> None:
    """Animate a window from where it is to the target rectangle."""
    try:
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        l, t, r, b = win32gui.GetWindowRect(hwnd)
    except Exception:  # noqa: BLE001
        return
    sx, sy, sw, sh = l + 7, t, r - l - 14, b - t - 7
    for i in range(1, steps + 1):
        k = 1 - (1 - i / steps) ** 3
        place(hwnd, int(sx + (x - sx) * k), int(sy + (y - sy) * k), int(sw + (w - sw) * k),
              int(sh + (h - sh) * k), front=False)
        control.sleep(0.016)
    place(hwnd, x, y, w, h)


def right_pane() -> tuple[int, int, int, int]:
    """Where a work window goes: the whole other display if there is one, else the right 60% beside ORION."""
    other = other_monitor()
    if other:
        l, t, r, b = other["work"]
        return l, t, r - l, b - t
    l, t, r, b = work_area()
    x = l + int((r - l) * SPLIT)
    return x, t, r - x, b - t


def layout(mode: str, work_hwnd: int | None = None) -> str:
    """split: ORION left, work window right. orion_full: ORION maximised. work_full: work window maximised."""
    l, t, r, b = work_area()
    o = orion_hwnd()
    if mode == "orion_full":
        if o:
            win32gui.ShowWindow(o, win32con.SW_MAXIMIZE)
            bring_to_front(o)
        return "ORION is full screen."
    if work_hwnd is None:
        others = [h for h, _ in top_windows() if h != o]
        work_hwnd = others[0] if others else None     # EnumWindows is in Z order: first = topmost
    if mode == "work_full":
        if work_hwnd:
            win32gui.ShowWindow(work_hwnd, win32con.SW_MAXIMIZE)
        return "Work window maximised."
    other = other_monitor()
    if other:                                   # two displays: ORION keeps its own, work goes to the other one
        if work_hwnd:
            put_on(work_hwnd, other)
        if o and win32gui.GetWindowPlacement(o)[1] != win32con.SW_SHOWMAXIMIZED:
            put_on(o, monitor_of(o))
        return f"ORION is on monitor {monitor_of(o)['index']} and the work window is on monitor {other['index']}."
    if o:
        glide(o, l, t, int((r - l) * SPLIT), b - t)
    if work_hwnd:
        glide(work_hwnd, *right_pane())
    return "Windows arranged side by side."


def open_in_chrome(url: str, split: bool = True) -> str:
    """Open a URL in a new window of your own Chrome (your normal profile and logins) and tile it."""
    control.check()
    exe = chrome_path()
    before = {h for h, _ in top_windows()}
    if exe:
        subprocess.Popen([exe, "--new-window", url])
    else:
        import webbrowser
        webbrowser.open(url)
    if not split:
        return "opened"
    new = None
    for _ in range(40):
        control.sleep(0.15)
        fresh = [h for h, _ in top_windows() if h not in before and h != orion_hwnd()]
        if fresh:
            new = fresh[0]
            break
    if new:
        control.sleep(0.25)
        layout("split", new)
    return "opened"
