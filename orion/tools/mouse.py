"""Hands: ORION moves the mouse pointer and clicks things on the screen.

Finding the target, most precise first:
1. Windows UI Automation: the real buttons, links, tabs and menu items of the visible windows (Chrome pages
   included), with their exact rectangles. Fast, and exact when the thing has a name.
2. Sight: a screenshot with a labelled grid goes to the local vision model, which picks the cell; that cell is
   zoomed in with a finer grid twice more, so the final point is within about a dozen pixels.

Owner's rules enforced here, not just in the prompt: no clicking anything that sends, posts, approves, likes,
follows, comments, buys or deletes, nothing inside the Marketing Agent dashboard, and no captchas.
"""
from __future__ import annotations

from .. import control

import ctypes
import io
import json
import re
import time
from contextlib import contextmanager

import win32api
import win32con
import win32gui
from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageGrab, ImageStat

from .. import config, llm
from ..config import DATA
from . import Ctx, tool, windows

user32 = ctypes.windll.user32
user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]

FORBIDDEN = re.compile(
    r"(?<!looks )(?<!look )(?<!something )\blike\b|"
    r"\b(send|sent|post|publish|approve|submit|unlike|follow|subscribe|comment|share|repost|retweet|buy|purchase|"
    r"pay|checkout|check out|place order|donate|delete|trash|remove|uninstall|erase|captcha|recaptcha|"
    r"i'?m not a robot|i am not a robot)\b", re.I)
TYPE_WORDS = re.compile(r"\b(the|a|an|button|link|icon|tab|menu|item|option|field|box|entry|thing|"
                        r"called|named|labell?ed|that says|which says)\b", re.I)


@contextmanager
def physical_pixels():
    """Per-monitor DPI awareness for this thread only: screenshots, UI Automation and the cursor then share one
    coordinate system even on scaled displays, without changing the rest of the service."""
    old = None
    try:
        old = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:  # noqa: BLE001
        pass
    try:
        yield
    finally:
        if old:
            user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(old))


def monitors() -> list[dict]:
    """Whole displays (taskbar included), numbered left to right like windows.monitors()."""
    out = []
    for h, _, _ in win32api.EnumDisplayMonitors():
        m = win32api.GetMonitorInfo(h)
        out.append({"rect": tuple(m["Monitor"]), "primary": bool(m["Flags"] & 1)})
    out.sort(key=lambda m: (m["rect"][0], m["rect"][1]))
    for i, m in enumerate(out, 1):
        m["index"] = i
    return out


def _root(x: int, y: int) -> int:
    h = win32gui.WindowFromPoint((x, y))
    return win32gui.GetAncestor(h, win32con.GA_ROOT) if h else 0


def _title(hwnd: int) -> str:
    try:
        return win32gui.GetWindowText(hwnd) or win32gui.GetClassName(hwnd)
    except Exception:  # noqa: BLE001
        return ""


# ---- UI Automation -----------------------------------------------------------------------------

def _uia():
    import comtypes
    import comtypes.client as cc
    comtypes.CoInitialize()                      # tools run on worker threads; harmless if already done
    cc.GetModule("UIAutomationCore.dll")
    from comtypes.gen import UIAutomationClient as U
    return U, cc.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", TYPE_WORDS.sub(" ", text.lower().replace('"', " ").replace("'", " "))).strip()


NUMBERS = "zero one two three four five six seven eight nine".split()


def _variants(want: str) -> set[str]:
    """'7' and 'seven' are the same key: Calculator names its buttons in words, people say digits."""
    words = re.sub(r"\b\d\b", lambda m: NUMBERS[int(m.group(0))], want)
    digits = re.sub(r"\b(" + "|".join(NUMBERS) + r")\b", lambda m: str(NUMBERS.index(m.group(0))), want)
    return {want, words, digits}


def _score(name: str, want: str) -> int:
    n = re.sub(r"\s+", " ", name.lower()).strip()
    if not n or not want:
        return 0
    if n == want:
        return 100
    if re.match(re.escape(want) + r"\b", n):
        return 75
    if len(n) >= 3 and len(n) * 2 >= len(want) and re.search(r"\b" + re.escape(n) + r"\b", want):   # not 1 word of many
        return 65
    if re.search(r"\b" + re.escape(want) + r"\b", n) and len(n) <= len(want) * 3:
        return 60
    words = want.split()
    if len(words) > 1 and all(re.search(r"\b" + re.escape(w) + r"\b", n) for w in words):
        return 50
    return 0


def find_by_uia(target: str, roots: list[int]) -> dict | None:
    """Best named control matching the target in these windows (front first) that is really visible."""
    want = _clean(target)
    if not want:
        return None
    wants = _variants(want)
    U, uia = _uia()
    kinds = {U.UIA_ButtonControlTypeId: 8, U.UIA_HyperlinkControlTypeId: 8, U.UIA_MenuItemControlTypeId: 8,
             U.UIA_TabItemControlTypeId: 8, U.UIA_CheckBoxControlTypeId: 7, U.UIA_RadioButtonControlTypeId: 7,
             U.UIA_ListItemControlTypeId: 6, U.UIA_TreeItemControlTypeId: 6, U.UIA_SplitButtonControlTypeId: 8,
             U.UIA_ComboBoxControlTypeId: 5, U.UIA_EditControlTypeId: 5, U.UIA_DataItemControlTypeId: 4,
             U.UIA_ImageControlTypeId: 3, U.UIA_TextControlTypeId: 2}
    cond = uia.CreateOrConditionFromArray([uia.CreatePropertyCondition(U.UIA_ControlTypePropertyId, k) for k in kinds])
    best = None
    for z, hwnd in enumerate(roots):
        els = None
        for attempt in range(2):
            try:
                els = uia.ElementFromHandle(hwnd).FindAll(U.TreeScope_Descendants, cond)
            except Exception:  # noqa: BLE001
                break
            # Chrome only exposes the page to UI Automation once a client has asked; give it a moment once.
            if attempt == 0 and els.Length < 40 and win32gui.GetClassName(hwnd) == "Chrome_WidgetWin_1":
                time.sleep(0.6)
                continue
            break
        for i in range(min(els.Length, 4000) if els is not None else 0):
            try:
                e = els.GetElement(i)
                s = max(_score(e.CurrentName or "", w) for w in wants)
                if not s or e.CurrentIsOffscreen:
                    continue
                r = e.CurrentBoundingRectangle
                if r.right - r.left < 3 or r.bottom - r.top < 3:
                    continue
                x, y = (r.left + r.right) // 2, (r.top + r.bottom) // 2
                if _root(x, y) != hwnd:                     # covered by another window at that point
                    continue
                total = s + kinds.get(e.CurrentControlType, 0) - z * 3
                if not best or total > best["score"]:
                    best = {"score": total, "x": x, "y": y, "what": e.CurrentName.strip()[:80], "window": hwnd}
            except Exception:  # noqa: BLE001
                continue
        if best and best["score"] >= 100:
            break
    return best


def name_at(x: int, y: int) -> str:
    """Name of the control under a point (for the safety check and the report)."""
    try:
        U, uia = _uia()
        pt = U.tagPOINT(x, y)
        return (uia.ElementFromPoint(pt).CurrentName or "").strip()[:80]
    except Exception:  # noqa: BLE001
        return ""


def chrome_url(hwnd: int) -> str:
    try:
        if win32gui.GetClassName(hwnd) != "Chrome_WidgetWin_1":
            return ""
        U, uia = _uia()
        cond = uia.CreatePropertyCondition(U.UIA_ControlTypePropertyId, U.UIA_EditControlTypeId)
        edits = uia.ElementFromHandle(hwnd).FindAll(U.TreeScope_Descendants, cond)
        for i in range(edits.Length):
            e = edits.GetElement(i)
            if "address" in (e.CurrentName or "").lower():
                p = e.GetCurrentPattern(U.UIA_ValuePatternId).QueryInterface(U.IUIAutomationValuePattern)
                return p.CurrentValue or ""
    except Exception:  # noqa: BLE001
        pass
    return ""


# ---- sight ----------------------------------------------------------------------------------------

def _font(size: int):
    try:
        return ImageFont.truetype("arialbd.ttf", size)
    except OSError:
        return ImageFont.load_default()


def _gridded(img: Image.Image, cols: int, rows: int) -> Image.Image:
    """Grid lines over the screenshot, labels on rulers in a margin around it so no screen content is hidden."""
    img = img.convert("RGB")
    m = 30
    out = Image.new("RGB", (img.width + 2 * m, img.height + 2 * m), (0, 0, 0))
    out.paste(img, (m, m))
    d = ImageDraw.Draw(out, "RGBA")
    cw, ch = img.width / cols, img.height / rows
    for c in range(1, cols):
        d.line([(m + c * cw, 0), (m + c * cw, out.height)], fill=(255, 0, 200, 150), width=1)
    for r in range(1, rows):
        d.line([(0, m + r * ch), (out.width, m + r * ch)], fill=(255, 0, 200, 150), width=1)
    f = _font(20)
    for c in range(cols):
        x = m + (c + 0.5) * cw
        for y in (m / 2, out.height - m / 2):
            d.text((x, y), chr(65 + c), font=f, fill=(255, 235, 0), anchor="mm")
    for r in range(rows):
        y = m + (r + 0.5) * ch
        for x in (m / 2, out.width - m / 2):
            d.text((x, y), str(r + 1), font=f, fill=(255, 235, 0), anchor="mm")
    return out


def _jpeg(img: Image.Image, name: str) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    try:
        (DATA / "screens").mkdir(exist_ok=True)
        (DATA / "screens" / name).write_bytes(buf.getvalue())
    except OSError:
        pass
    return buf.getvalue()


ANSWER = {"type": "object", "properties": {
    "found": {"type": "boolean"}, "image": {"type": "integer"}, "cell": {"type": "string"},
    "what": {"type": "string"}}, "required": ["found", "image", "cell", "what"]}


CHECK = {"type": "object", "properties": {"what": {"type": "string"}, "match": {"type": "boolean"}},
         "required": ["what", "match"]}
LOCATE_SYSTEM = (
    "You locate things on a computer screen. Each screenshot has a thin magenta grid. Yellow rulers in the black "
    "margin name the columns with letters (A = leftmost) along the top and bottom, and the rows with numbers (1 = top) "
    "along the left and right. A cell is named column then row, like C4: exactly one letter and one whole number. "
    "Answer in JSON only. Pick the cell that contains the CENTRE of the thing asked for; for something large, the "
    "cell at its middle. If it is not visible, set found to false. Never guess.")


def _ask(images: list[bytes], prompt: str, schema: dict = ANSWER, system: str = LOCATE_SYSTEM) -> dict:
    r = llm.chat(
        model=config.get("vision.model") or llm.model(), think=False, format=schema,
        keep_alive=config.get("llm.keep_alive", "30m"), options=llm.options(temperature=0.0),
        messages=[{"role": "system", "content": system}, {"role": "user", "images": images, "content": prompt}])
    try:
        return json.loads(r.message.content or "{}")
    except json.JSONDecodeError:
        return {}


def _cell(label: str, cols: int, rows: int) -> tuple[float, float] | None:
    """'C4' -> (2, 3). The model sometimes says 'D3.5' for a thing on a grid line: that is the line itself."""
    m = re.fullmatch(r"\s*([A-Za-z])\s*(\d+(?:\.\d+)?)\s*", label or "")
    if not m:
        return None
    c, r = ord(m.group(1).upper()) - 65, float(m.group(2)) - 1
    return (c, r) if 0 <= c < cols and 0 <= r <= rows - 0.5 else None


def _refine(ctx: Ctx, target: str, bound: tuple, cell: tuple[int, int], cols: int, rows: int) -> tuple[int, int, str]:
    """Zoom twice into the 3x3 neighbourhood of the chosen cell with a 9x9 grid: about a dozen pixels at the end."""
    l, t, r, b = bound
    cw, ch = (r - l) / cols, (b - t) / rows
    cx, cy = l + (cell[0] + 0.5) * cw, t + (cell[1] + 0.5) * ch
    what = ""
    for stage in (1, 2):
        if cw <= 30:
            break                                    # already precise enough (small window)
        w, h = 3 * cw, 3 * ch
        zl = min(max(cx - w / 2, l), r - w)
        zt = min(max(cy - h / 2, t), b - h)
        img = ImageGrab.grab(bbox=tuple(round(v) for v in (zl, zt, zl + w, zt + h)), all_screens=True)
        img = img.resize((1008, round(img.height * 1008 / img.width)), Image.LANCZOS)
        ctx.progress(f"Zooming in ({stage} of 2)")
        a = _ask([_jpeg(_gridded(img, 9, 9), f"mouse-zoom-{stage}.jpg")],
                 f"This is a zoomed-in part of the screen. Find: {target}. Which cell contains its centre?")
        c = _cell(a.get("cell", ""), 9, 9)
        if not a.get("found") or not c:
            break                                    # keep the previous, coarser point
        cw, ch = w / 9, h / 9
        cx, cy = zl + (c[0] + 0.5) * cw, zt + (c[1] + 0.5) * ch
        what = a.get("what") or what
    return round(cx), round(cy), what


def _confirm(target: str, x: int, y: int) -> tuple[bool, str]:
    """Close-up of the chosen point with a red ring: is that really the thing? Catches look-alikes elsewhere."""
    img = ImageGrab.grab(bbox=(x - 150, y - 90, x + 150, y + 90), all_screens=True).convert("RGB")
    img = img.resize((900, 540), Image.LANCZOS)
    ImageDraw.Draw(img).ellipse((450 - 30, 270 - 30, 450 + 30, 270 + 30), outline=(255, 0, 0), width=4)
    a = _ask([_jpeg(img, "mouse-check.jpg")],
             f"The red ring marks where the mouse would click. Say in a few words what is under the ring, and "
             f"whether it is (part of) this: {target}.", CHECK,
             "You check a close-up of a computer screen. Answer in JSON only. Describe specifically what is under "
             "the ring (its text, number or icon). match is true only if the ring is clearly on the thing asked "
             "for, or on its own label or icon. A different button, a vague 'a button', or empty space is false.")
    return bool(a.get("match")), str(a.get("what", ""))


def find_by_sight(ctx: Ctx, target: str, regions: list[tuple[int, int, int, int]]) -> dict | None:
    """Grid search over the screen(s), zoom in, then confirm with a close-up; next screen if it was a look-alike."""
    cols, rows = 8, 6
    shots = []
    for i, reg in enumerate(regions, 1):
        img = ImageGrab.grab(bbox=reg, all_screens=True)
        if img.width > 1344 or img.width < 900:      # big screens shrink, small windows grow (readable)
            w = 1344 if img.width > 1344 else 900
            img = img.resize((w, round(img.height * w / img.width)), Image.LANCZOS)
        shots.append(_jpeg(_gridded(img, cols, rows), f"mouse-find-{i}.jpg"))

    def candidates():
        tried = set()
        if len(shots) > 1:
            ctx.progress("Looking for it on screen")
            a = _ask(shots, f"There are {len(shots)} screenshots, image 1 first. Find: {target}. "
                            "Which image and which cell contains its centre?")
            idx, cell = int(a.get("image") or 0) - 1, _cell(a.get("cell", ""), cols, rows)
            if a.get("found") and cell and 0 <= idx < len(shots):
                tried.add(idx)
                yield idx, cell
        for idx, shot in enumerate(shots):           # small things get lost among several images: one at a time
            if idx in tried:
                continue
            ctx.progress(f"Looking at screen {idx + 1}" if len(shots) > 1 else "Looking for it on screen")
            a = _ask([shot], f"Find: {target}. Which cell contains its centre?")
            cell = _cell(a.get("cell", ""), cols, rows)
            if a.get("found") and cell:
                yield idx, cell

    for idx, cell in candidates():
        x, y, what = _refine(ctx, target, regions[idx], cell, cols, rows)
        ctx.progress("Checking the spot")
        ok, seen = _confirm(target, x, y)
        if ok:
            return {"x": x, "y": y, "what": (seen or what).strip()[:80], "window": _root(x, y)}
    return None


# ---- the hand --------------------------------------------------------------------------------------

def glide(x: int, y: int, seconds: float = 0.35) -> None:
    """Move the pointer visibly rather than teleporting it, so the user can follow."""
    sx, sy = win32api.GetCursorPos()
    steps = 14
    for i in range(1, steps + 1):
        t = i / steps
        t = t * t * (3 - 2 * t)
        win32api.SetCursorPos((round(sx + (x - sx) * t), round(sy + (y - sy) * t)))
        control.sleep(seconds / steps)
    win32api.SetCursorPos((x, y))


def press(button: str, times: int = 1) -> None:
    down, up = ((win32con.MOUSEEVENTF_RIGHTDOWN, win32con.MOUSEEVENTF_RIGHTUP) if button == "right"
                else (win32con.MOUSEEVENTF_LEFTDOWN, win32con.MOUSEEVENTF_LEFTUP))
    for _ in range(times):
        win32api.mouse_event(down, 0, 0, 0, 0)
        time.sleep(0.04)
        win32api.mouse_event(up, 0, 0, 0, 0)
        time.sleep(0.07)


def _snapshot(rect: tuple[int, int, int, int]) -> Image.Image:
    """Half-size grey copy of the monitor: enough to see whether a click changed anything (a display, a menu)."""
    img = ImageGrab.grab(bbox=rect, all_screens=True).convert("L")
    return img.resize((img.width // 2, img.height // 2))


def _changed(before: Image.Image, after: Image.Image) -> bool:
    diff = ImageChops.difference(before, after).point(lambda v: 255 if v > 30 else 0)
    return ImageStat.Stat(diff).sum[0] / 255 >= 6              # a handful of clearly changed pixels


PLACE = re.compile(r"\b(cent(?:er|re)|middle|corner|top|bottom|left|right|edge)\b", re.I)
AREA = re.compile(r"\b(screen|monitor|display|desktop|window)\b", re.I)


def _position(target: str, mons: list[dict], window_rect: tuple | None) -> tuple[int, int, str] | None:
    """'the center of the screen', 'top right corner of monitor 2', 'middle of the window': a place, not a thing,
    so it is worked out from the rectangles instead of searched for."""
    t = target.lower()
    if not PLACE.search(t) or not AREA.search(t):
        return None
    rest = re.sub(r"\b(the|of|a|an|at|on|in|to|my|this|that|very|exact|exactly|mouse|pointer|cursor|hand|side|"
                  r"first|second|third|\d)\b", " ", AREA.sub(" ", PLACE.sub(" ", t)))
    if re.search(r"[a-z]", rest):
        return None                                  # 'the close button in the top right corner' is a thing
    if re.search(r"\bwindow\b", t) and window_rect:
        rect, name = window_rect, "the window"
    else:
        num = re.search(r"\b(?:monitor|screen|display)\s*(\d)\b|\b(first|second|third|left|right)\s+"
                        r"(?:monitor|screen|display)\b", t)
        pick = None
        if num:
            key = num.group(1) or num.group(2)
            order = {"first": 1, "second": 2, "third": 3, "left": 1, "right": len(mons)}
            idx = int(key) if key.isdigit() else order[key]
            pick = next((m for m in mons if m["index"] == idx), None)
        pick = pick or next((m for m in mons if m["primary"]), mons[0])
        rect, name = pick["rect"], f"monitor {pick['index']}"
    l, t_, r, b = rect
    inset = 24                                       # 'corner' means near it, not the last pixel
    has = lambda w: re.search(rf"\b{w}\b", t) is not None    # noqa: E731
    x = l + inset if has("left") else r - inset if has("right") else (l + r) // 2
    y = t_ + inset if has("top") else b - inset if has("bottom") else (t_ + b) // 2
    where = " ".join(w for w in ("top", "bottom", "left", "right") if has(w)) or "centre"
    return x, y, f"the {where} of {name}"


def _blocked(*texts: str) -> str | None:
    for t in texts:
        m = FORBIDDEN.search(t or "")
        if m:
            return m.group(0)
    return None


@tool("click_on_screen",
      "Use the mouse on anything visible (button, link, icon, tab, video, text, or a place such as 'the center of "
      "monitor 2'): click, double_click, right_click, move (hover) or find (say where it is). It looks and brings "
      "the window forward itself; call it directly. Use for 'click X', 'press the X button', 'hover over X'. "
      "Sending, posting, approving, liking, following, commenting, buying and deleting are refused.",
      {"target": {"type": "string", "description": "What to click, as the user described it, e.g. 'the Compose "
                                                     "button', 'the second video', 'Downloads'"},
       "action": {"type": "string", "enum": ["click", "double_click", "right_click", "move", "find"],
                  "description": "click (default); move = only point at it; find = only say where it is"},
       "window": {"type": "string", "description": "Optional: part of the title of the window it is in"}},
      ["target"], label="mouse")
def click_on_screen(ctx: Ctx, target: str, action: str = "click", window: str = "") -> str:
    action = action if action in ("click", "double_click", "right_click", "move", "find") else "click"
    word = _blocked(target)
    if word and action not in ("move", "find"):
        raise RuntimeError(f"I won't click '{target}': '{word}' actions are left to the owner by his rules.")
    with physical_pixels():
        mons = monitors()
        if window:
            hits = windows.find_all(window, include_orion=True)
            if not hits:
                raise RuntimeError(f"No open window matches '{window}'.")
            if windows.state(hits[0]) == "minimized" or windows.covered_by(hits[0]):
                windows.bring_to_front(hits[0])
                time.sleep(0.4)
            roots = hits[:1]
        else:
            roots = [h for h, _ in windows.top_windows() if not win32gui.IsIconic(h)][:5]
        roots += [h for h in (win32gui.FindWindow("Shell_TrayWnd", None),
                              win32gui.FindWindow("Shell_SecondaryTrayWnd", None)) if h]      # taskbars

        place = _position(target, mons, win32gui.GetWindowRect(roots[0]) if window else None)
        hit, how = None, ""
        if place:
            hit = {"x": place[0], "y": place[1], "what": place[2], "window": _root(place[0], place[1])}
            how = "by position"
        else:
            ctx.progress("Searching the window controls")
            hit = find_by_uia(target, roots)
            how = "from the window's own controls"
        if not hit:
            if window:
                l, t, r, b = win32gui.GetWindowRect(roots[0])
                mon = next((m for m in mons if m["rect"][0] <= (l + r) // 2 < m["rect"][2]), mons[0])
                ml, mt, mr, mb = mon["rect"]
                regions = [(max(l, ml), max(t, mt), min(r, mr), min(b, mb))]
            else:
                fg = win32gui.GetForegroundWindow()
                fx = sum(win32gui.GetWindowRect(fg)[0:3:2]) // 2 if fg else 0
                mons.sort(key=lambda m: not m["rect"][0] <= fx < m["rect"][2])     # active monitor first
                regions = [m["rect"] for m in mons]
            hit = find_by_sight(ctx, target, regions)
            how = "by looking at the screen"
        if not hit:
            raise RuntimeError(f"I could not find '{target}' on the screen. Nothing was clicked.")

        x, y = hit["x"], hit["y"]
        win = _title(hit["window"])
        under = name_at(x, y)
        mon = next((m["index"] for m in mons
                    if m["rect"][0] <= x < m["rect"][2] and m["rect"][1] <= y < m["rect"][3]), 0)
        win = {"Shell_TrayWnd": "the taskbar", "Shell_SecondaryTrayWnd": "the taskbar"}.get(win, win)
        where = f"'{hit['what'] or under or target}' in {win or 'the screen'} on monitor {mon} (x {x}, y {y})"
        if action == "find":
            return f"Found {where}, {how}. The pointer was not moved."
        if action != "move":
            word = _blocked(hit["what"], under)
            if word:
                raise RuntimeError(f"Not clicked: the thing there is '{hit['what'] or under}', a '{word}' control, "
                                   "and those are left to the owner.")
            dash = str(config.get("marketing.url", "http://127.0.0.1:8765")).split("//")[-1].rstrip("/")
            if "marketing agent" in win.lower() or (dash and dash in chrome_url(hit["window"])):
                raise RuntimeError("Not clicked: that is the Marketing Agent dashboard, where approval stays with "
                                   "the owner.")
        ctx.progress(f"Moving to {hit['what'] or target}"[:60])
        glide(x, y)
        if action == "move":
            return f"The pointer is on {where}, found {how}."
        screen = next((m["rect"] for m in mons if m["index"] == mon), mons[0]["rect"])
        before = _snapshot(screen)
        ctx.check()
        press("right" if action == "right_click" else "left", 2 if action == "double_click" else 1)
        time.sleep(0.8)
        changed = _changed(before, _snapshot(screen))
        done = {"click": "Clicked", "double_click": "Double-clicked", "right_click": "Right-clicked"}[action]
        return (f"{done} {where}, found {how}. " +
                ("Something on that screen changed after the click." if changed else
                 "Nothing on that screen changed visibly, so the click may not have done anything."))


SELFTEST = [("click_on_screen", {"target": "Start", "action": "find"})]      # read-only: finds the taskbar Start button
