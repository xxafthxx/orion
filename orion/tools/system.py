"""PC tools: system analysis, apps, windows, volume and media keys."""
from __future__ import annotations

from .. import control

import os
import subprocess
import time
from datetime import datetime

import psutil
import win32api
import win32con
import win32gui

from .. import config
from . import Ctx, tool, windows

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ---- live stats (also used by the HUD gauges) -------------------------------------------

def gpu_stats() -> dict | None:
    try:
        out = control.run(
            ["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
             "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=4,
            creationflags=NO_WINDOW).stdout.strip().splitlines()[0]
        name, util, used, total, temp = [x.strip() for x in out.split(",")]
        return {"name": name, "util": int(util), "vram_used_mb": int(used), "vram_total_mb": int(total),
                "vram_pct": round(int(used) / int(total) * 100), "temp_c": int(temp)}
    except Exception:  # noqa: BLE001
        return None


_net_last = {"t": 0.0, "sent": 0, "recv": 0}


def live_stats(with_gpu: bool = True) -> dict:
    vm = psutil.virtual_memory()
    net = psutil.net_io_counters()
    now = time.time()
    dt = max(now - _net_last["t"], 0.001)
    up = (net.bytes_sent - _net_last["sent"]) / dt / 1024 if _net_last["t"] else 0
    down = (net.bytes_recv - _net_last["recv"]) / dt / 1024 if _net_last["t"] else 0
    _net_last.update(t=now, sent=net.bytes_sent, recv=net.bytes_recv)
    d = {"cpu": round(psutil.cpu_percent(interval=None)), "ram": round(vm.percent),
         "ram_used_gb": round(vm.used / 2**30, 1), "ram_total_gb": round(vm.total / 2**30),
         "disk": round(psutil.disk_usage("C:\\").percent), "net_up_kb": round(up), "net_down_kb": round(down)}
    if with_gpu:
        d["gpu"] = gpu_stats()
    return d


# ---- tools -------------------------------------------------------------------------------

def _duration(seconds: float) -> str:
    """'3 days, 4 hours and 12 minutes': a form the voice can read out as is."""
    m = int(seconds // 60)
    parts = [(m // 1440, "day"), (m // 60 % 24, "hour"), (m % 60, "minute")]
    words = [f"{n} {u}{'s' if n != 1 else ''}" for n, u in parts if n]
    if not words:
        return "less than a minute"
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _fast_startup_on() -> bool:
    """With Windows Fast Startup, 'Shut down' does not reset uptime (only 'Restart' does); worth saying."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Power") as k:
            return bool(winreg.QueryValueEx(k, "HiberbootEnabled")[0])
    except Exception:  # noqa: BLE001
        return False


def uptime_info() -> dict:
    boot = datetime.fromtimestamp(psutil.boot_time())
    secs = (datetime.now() - boot).total_seconds()
    day = "today" if boot.date() == datetime.now().date() else boot.strftime("%A %d %B")
    d = {"uptime": _duration(secs), "switched_on_since": f"{day} at {boot.strftime('%H:%M')}",
         "uptime_hours": round(secs / 3600, 1)}
    if _fast_startup_on():
        d["uptime_note"] = ("Fast Startup is on, so this counts from the last Restart; "
                            "a normal Shut down does not reset it.")
    return d


@tool("system_report",
      "Analyse this PC right now: CPU, memory, GPU, disks, uptime (how long the PC has been switched on), heaviest "
      "processes, and any problems found. Use for 'system analysis', 'how is my PC', 'what is using my RAM', "
      "'is anything wrong', 'how long has my PC been on', 'what is the uptime', 'when did I turn the computer on'.",
      label="system analysis")
def system_report(ctx: Ctx) -> dict:
    ctx.progress("Sampling CPU load")
    cpu = psutil.cpu_percent(interval=1.0)
    per_core = psutil.cpu_percent(interval=0.3, percpu=True)
    vm = psutil.virtual_memory()
    ctx.progress("Checking memory, disks and GPU")
    disks = []
    for p in psutil.disk_partitions(all=False):
        try:
            u = psutil.disk_usage(p.mountpoint)
            disks.append({"drive": p.device, "total_gb": round(u.total / 2**30), "free_gb": round(u.free / 2**30),
                          "used_pct": round(u.percent)})
        except OSError:
            pass
    gpu = gpu_stats()
    ctx.progress("Ranking processes")
    procs: dict[str, dict] = {}
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            p.cpu_percent(None)
        except Exception:  # noqa: BLE001
            pass
    time.sleep(0.6)
    ncpu = psutil.cpu_count() or 1
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            name = p.info["name"] or "?"
            if name in ("System Idle Process",):
                continue
            e = procs.setdefault(name, {"name": name, "ram_mb": 0, "cpu_pct": 0.0, "count": 0})
            e["ram_mb"] += (p.info["memory_info"].rss if p.info["memory_info"] else 0) / 2**20
            e["cpu_pct"] += p.cpu_percent(None) / ncpu
            e["count"] += 1
        except Exception:  # noqa: BLE001
            pass
    for e in procs.values():
        e["ram_mb"] = round(e["ram_mb"]); e["cpu_pct"] = round(e["cpu_pct"], 1)
    top_ram = sorted(procs.values(), key=lambda e: -e["ram_mb"])[:6]
    top_cpu = [e for e in sorted(procs.values(), key=lambda e: -e["cpu_pct"])[:5] if e["cpu_pct"] >= 1]
    up = uptime_info()
    up_h = up["uptime_hours"]

    findings = []
    if cpu > 85:
        findings.append(f"CPU load is high ({cpu:.0f}%).")
    if vm.percent > 85:
        findings.append(f"Memory is nearly full ({vm.percent:.0f}%); biggest user is {top_ram[0]['name']}.")
    for d in disks:
        if d["used_pct"] >= 90:
            findings.append(f"Drive {d['drive']} is {d['used_pct']}% full ({d['free_gb']} GB free).")
    if gpu and gpu["temp_c"] >= 83:
        findings.append(f"GPU is hot ({gpu['temp_c']} °C).")
    if gpu and gpu["vram_pct"] >= 92:
        findings.append("GPU memory is almost full; local AI models may slow down.")
    if up_h > 24 * 7:
        findings.append(f"The PC has been up for {up['uptime']}; a restart may help.")
    return {
        "cpu": {"name": _cpu_name(), "load_pct": round(cpu), "cores_pct": [round(c) for c in per_core]},
        "memory": {"used_gb": round(vm.used / 2**30, 1), "total_gb": round(vm.total / 2**30), "used_pct": round(vm.percent)},
        "gpu": gpu, "disks": disks, **up,
        "top_memory": top_ram, "top_cpu": top_cpu,
        "findings": findings or ["No problems found. All systems nominal."],
    }


def _cpu_name() -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
    except Exception:  # noqa: BLE001
        return "CPU"


APPS = {
    "chrome": lambda: config.chrome_path(), "google chrome": lambda: config.chrome_path(),
    "notepad": "notepad.exe", "calculator": "calc.exe", "explorer": "explorer.exe", "file explorer": "explorer.exe",
    "files": "explorer.exe", "task manager": "taskmgr.exe", "paint": "mspaint.exe", "terminal": "wt.exe",
    "powershell": "powershell.exe", "cmd": "cmd.exe", "settings": "ms-settings:", "spotify": "spotify:",
    "vs code": "code", "vscode": "code", "visual studio code": "code", "steam": "steam://open/main",
    "snipping tool": "ms-screenclip:", "camera": "microsoft.windows.camera:", "store": "ms-windows-store:",
    "ollama": "ollama app.exe", "discord": "discord:",
}
# Speech recognition writes "Claude" as "cloud"; all of these mean the Claude desktop app.
ALIASES = {"cloud": "claude", "cloud code": "claude", "claude code": "claude", "claude desktop": "claude",
           "cloud ai": "claude", "anthropic": "claude", "claude ai": "claude"}
_start_apps: list[dict] = []


def start_apps() -> list[dict]:
    """Everything in the Start menu: [{Name, AppID}]. Lets ORION open any installed app by name."""
    if not _start_apps:
        try:
            import json
            out = control.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                  "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                                 capture_output=True, timeout=20, creationflags=NO_WINDOW).stdout.decode("utf-8", "replace")
            data = json.loads(out or "[]")
            _start_apps.extend(data if isinstance(data, list) else [data])
        except Exception:  # noqa: BLE001
            pass
    return _start_apps


def find_start_app(name: str) -> dict | None:
    key = name.lower().strip()
    apps = start_apps()
    for test in (lambda n: n == key, lambda n: n.startswith(key), lambda n: key in n):
        hit = [a for a in apps if test(str(a.get("Name", "")).lower())]
        if hit:
            return min(hit, key=lambda a: len(a["Name"]))
    return None


def _show(name: str) -> str:
    """After launching: wait for the app's window and really bring it to the front (a second launch of a running
    app usually only makes its taskbar button flash)."""
    for _ in range(16):
        time.sleep(0.25)
        h = windows.find(name)
        if h:
            windows.bring_to_front(h)
            return windows.status_line(h)
    return "Its window has not appeared yet."


@tool("open_app", "Open a program on this PC by name (chrome, spotify, notepad, explorer, calculator, task manager, "
      "terminal, vs code, steam, settings, ...). For websites use open_url instead.",
      {"name": {"type": "string", "description": "App name"}}, ["name"], label="launch app")
def open_app(ctx: Ctx, name: str) -> str:
    key = name.lower().strip().removeprefix("the ").removesuffix(" app")
    key = ALIASES.get(key, key)
    target = APPS.get(key)
    if callable(target):
        target = target()
    ctx.progress(f"Launching {key}")
    try:
        if target and ":" in target and not os.path.exists(target):       # URI scheme (spotify:, ms-settings:)
            os.startfile(target)
            return f"Opened {key}."
        if target and os.path.exists(target):
            control.check()
            subprocess.Popen([target])
            return f"Opened {key}. " + _show(key)
        app = find_start_app(key)
        if app:                                                 # anything installed, by its Start menu name
            control.check()
            subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + app["AppID"]])
            return f"Opened {app['Name']}. " + _show(app["Name"])
        import shutil
        exe = shutil.which(target or key)
        if exe:
            control.check()
            subprocess.Popen([exe])
            return f"Opened {key}."
    except Exception as e:  # noqa: BLE001
        return f"Could not open {name}: {e}"
    return f"I could not find an app called '{name}' on this PC. Nothing was opened."


@tool("arrange_windows", "Reset the screen layout. 'orion_full' = ORION full screen again on its monitor; 'split' = ORION "
      "beside the topmost other window. To act on one particular window use control_window instead.",
      {"layout": {"type": "string", "enum": ["split", "orion_full"]}}, ["layout"], label="arrange windows")
def arrange_windows(ctx: Ctx, layout: str) -> str:
    ctx.progress(f"Layout: {layout}")
    return windows.layout("orion_full" if layout == "orion_full" else "split")


@tool("move_window", "Move a window to another monitor (display). Use for 'move ORION to the second monitor', 'put Chrome on "
      "the other screen'. Leave 'window' empty to move ORION itself.",
      {"window": {"type": "string", "description": "Part of the window title, or 'orion' / empty for ORION's own window"},
       "monitor": {"type": "string", "description": "next (the other one), second, primary, 1, 2, left or right. Default next"}},
      label="move to monitor")
def move_window(ctx: Ctx, window: str = "", monitor: str = "next") -> str:
    w = window.lower().strip()
    own = w in ("", "orion", "you", "yourself", "hud", "orion screen", "orion window", "the orion screen")
    hwnd = windows.orion_hwnd() if own else windows.find(window)
    if not hwnd:
        return "My own window is not open." if own else f"No open window matches '{window}'."
    ctx.progress(f"Moving to monitor: {monitor}")
    msg = windows.move_to_monitor(hwnd, monitor, maximize=own or None)    # ORION always fills its screen
    return msg + " " + windows.status_line(hwnd)


@tool("list_windows", "The real state of the desktop right now: every open window, front to back, with its monitor, "
      "whether it is maximised or minimised, and which windows cover it. Call this whenever you are unsure what the "
      "user can see, or which window he means.", label="scan windows")
def list_windows(ctx: Ctx) -> list[str]:
    out = []
    for w in windows.describe()[:20]:
        bits = [f"monitor {w['monitor']}", w["state"]]
        if w["active"]:
            bits.append("active")
        bits.append("fully visible" if w["visible"] else
                    "minimised" if w["state"] == "minimized" else "covered by " + ", ".join(c[:30] for c in w["covered_by"][:2]))
        out.append(f"{w['z']}. {w['title'][:70]}{' (this is you, ORION)' if w['is_orion'] else ''} | " + " | ".join(bits))
    return out


@tool("control_window", "Act on one open window, chosen by part of its title (e.g. 'Facebook', 'Claude', 'YouTube'): "
      "front = bring it in front of everything so the user can see it; maximize = make it fill its screen and bring it "
      "to the front; minimize = hide it to the taskbar; restore = un-maximise / un-minimise. Use this for 'show me', "
      "'bring to the front', 'I can't see it', 'it is covered', 'make it full screen', 'maximise', 'hide'. The result "
      "tells you what really happened; repeat that to the user, do not assume.",
      {"title": {"type": "string", "description": "Part of the window title"},
       "action": {"type": "string", "enum": ["front", "maximize", "minimize", "restore"]}},
      ["title", "action"], label="window control")
def control_window(ctx: Ctx, title: str, action: str = "front") -> str:
    own = title.lower().strip() in ("orion", "you", "yourself", "hud")
    hits = [windows.orion_hwnd()] if own else windows.find_all(title)
    hits = [h for h in hits if h]
    if not hits:
        names = "; ".join(t[:40] for _, t in windows.top_windows()[:8])
        return f"No open window matches '{title}'. Open windows: {names}."
    h = hits[0]
    ctx.progress(f"{action}: {win32gui.GetWindowText(h)[:50]}")
    if action == "minimize":
        windows.set_state(h, "minimize")
        return f"Minimised '{win32gui.GetWindowText(h)}'."
    if action in ("maximize", "restore"):
        windows.set_state(h, action)
    windows.bring_to_front(h)
    msg = windows.status_line(h)
    if len(hits) > 1:
        others = "; ".join(win32gui.GetWindowText(x)[:40] for x in hits[1:4])
        msg += f" Other windows that also matched '{title}': {others}."
    return msg


@tool("focus_window", "Same as control_window with action 'front': bring a window in front of everything.",
      {"title": {"type": "string"}}, ["title"], label="focus window", hidden=True)
def focus_window(ctx: Ctx, title: str) -> str:
    return control_window(ctx, title, "front")


@tool("close_window", "Politely close an open window by part of its title (same as clicking its X; apps may ask to save).",
      {"title": {"type": "string"}}, ["title"], label="close window")
def close_window(ctx: Ctx, title: str) -> str:
    h = windows.find(title)
    if not h:
        return f"No open window matches '{title}'."
    name = win32gui.GetWindowText(h)
    win32gui.PostMessage(h, win32con.WM_CLOSE, 0, 0)
    return f"Asked '{name}' to close."


VK = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2,
      "mute": 0xAD, "volume_down": 0xAE, "volume_up": 0xAF}


def _press(vk: int, times: int = 1) -> None:
    for _ in range(times):
        win32api.keybd_event(vk, 0, 0, 0)
        win32api.keybd_event(vk, 0, win32con.KEYEVENTF_KEYUP, 0)
        time.sleep(0.03)


def _set_volume(pct: int) -> bool:
    try:
        import comtypes
        comtypes.CoInitialize()
        from pycaw.pycaw import AudioUtilities
        dev = AudioUtilities.GetSpeakers()
        vol = getattr(dev, "EndpointVolume", None)
        if vol is None:
            from ctypes import POINTER, cast
            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import IAudioEndpointVolume
            vol = cast(dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None), POINTER(IAudioEndpointVolume))
        vol.SetMasterVolumeLevelScalar(max(0, min(100, pct)) / 100, None)
        return True
    except Exception:  # noqa: BLE001
        return False


@tool("media_control", "Control whatever is playing and the system volume: play_pause, next, previous, stop, mute, "
      "volume_up, volume_down, or set_volume with a percent.",
      {"action": {"type": "string", "enum": ["play_pause", "next", "previous", "stop", "mute", "volume_up",
                                             "volume_down", "set_volume"]},
       "percent": {"type": "integer", "description": "Only for set_volume, 0-100"}}, ["action"], label="media control")
def media_control(ctx: Ctx, action: str, percent: int | None = None) -> str:
    if action == "set_volume":
        if percent is None:
            return "Tell me the volume percent."
        return f"Volume set to {percent}%." if _set_volume(int(percent)) else "Could not set the volume."
    if action not in VK:
        return f"Unknown action {action}."
    _press(VK[action], 4 if action.startswith("volume_") else 1)
    return f"Done: {action.replace('_', ' ')}."


@tool("free_memory", "Free up memory and graphics memory: shuts down the idle image server and unloads spare models. Use for "
      "'free up memory', 'clear the VRAM', 'why is my RAM so full'.", {}, [], label="free memory")
def free_memory(ctx: Ctx) -> str:
    import httpx
    from .. import comfyui, llm
    before = live_stats()
    stopped = comfyui.stop()
    host, unloaded, kept = str(config.get("llm.host", "http://localhost:11434")).rstrip("/"), [], ""
    try:
        for m in httpx.get(host + "/api/ps", timeout=8).json().get("models", []):
            if m.get("name") == llm.model() or m.get("model") == llm.model():
                kept = f" The model I am speaking with stays loaded (about {round(m.get('size_vram', 0) / 2**30, 1)} GB of the graphics card); " \
                       f"it unloads by itself {config.get('llm.keep_alive', '30m')} after we last speak (llm.keep_alive in Settings)."
                continue
            httpx.post(host + "/api/generate", json={"model": m["name"], "keep_alive": 0}, timeout=20)
            unloaded.append(m["name"])
    except Exception:  # noqa: BLE001  (Ollama not answering: nothing of its to unload)
        pass
    time.sleep(2)
    after = live_stats()
    did = [x for x in ("shut down the image server" if stopped else "", f"unloaded {', '.join(unloaded)}" if unloaded else "") if x]
    gpu = ""
    if before.get("gpu") and after.get("gpu"):
        gpu = f" Graphics memory: {before['gpu']['vram_used_mb'] / 1024:.1f} GB before, {after['gpu']['vram_used_mb'] / 1024:.1f} GB now."
    return ((f"I {' and '.join(did)}." if did else "There was nothing of mine to release: the image server is not running and no spare model is loaded.")
            + f" Memory: {before['ram_used_gb']} GB before, {after['ram_used_gb']} GB now ({after['ram']}% of {after['ram_total_gb']} GB).{gpu}{kept}")
