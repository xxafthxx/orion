"""The settings panel of the HUD: which values the owner may edit there, how each one is checked, and how
config.yaml and .env are rewritten without losing a comment.

Rules this module keeps:
- Only the settings and secrets listed here can be changed; a key the panel does not know is refused.
- A stored secret never leaves this process: the panel learns only whether each one is set. Values are never
  logged and never put in an error message.
- config.yaml is edited line by line (its comments are the owner's documentation), then parsed again: unless the
  result is exactly the old settings plus the requested change, nothing is written.
- A private test copy (ORION_TEST=1) writes to copies in its own data folder, never to the owner's files.
"""
from __future__ import annotations

import io
import json
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import yaml

from . import config

_lock = threading.Lock()
_restart: list[str] = []          # labels of saved settings that wait for a restart (since this service started)
UNSET = None                      # a setting removed from config.yaml (its line is commented out)


def config_path() -> Path:
    if os.environ.get("ORION_CONFIG_FILE"):
        return Path(os.environ["ORION_CONFIG_FILE"])
    return config.DATA / "config.test.yaml" if config.TEST else config.ROOT / "config.yaml"


def env_path() -> Path:
    if os.environ.get("ORION_ENV_FILE"):
        return Path(os.environ["ORION_ENV_FILE"])
    return config.DATA / "test.env" if config.TEST else config.ROOT / ".env"


# ---------------------------------------------------------------- what can be edited

@dataclass
class Field:
    key: str                      # dotted path in config.yaml
    label: str
    kind: str                     # text | number | bool | choice
    help: str = ""
    default: object = ""
    applies: str = "now"          # now | restart
    low: float = 0
    high: float = 0
    step: float = 1
    unit: str = ""
    max_len: int = 120
    pattern: str = ""             # a text value must match this in full
    options: Callable[[], list[tuple[str, str]]] | None = None
    optional: bool = False        # text: may be empty; choice: '' removes the setting
    note: str = ""                # said after a change (what to expect)
    extra: dict = field(default_factory=dict)


def _kokoro_voices() -> list[tuple[str, str]]:
    names: list[str] = []
    try:
        import numpy as np
        with np.load(config.MODELS / "voices-v1.0.bin") as z:
            names = sorted(z.files)
    except Exception:  # noqa: BLE001  (the list is a convenience; the current voice is always offered)
        names = ["bm_george", "bm_lewis", "bm_daniel", "bm_fable", "am_michael", "am_adam", "af_heart", "bf_emma"]
    accent = {"a": "American", "b": "British"}
    sex = {"f": "female", "m": "male"}
    out = [(n, f"{n[3:].replace('_', ' ').title()} ({accent[n[0]]}, {sex[n[1]]})") for n in names
           if re.fullmatch(r"[ab][fm]_[a-z0-9_]+", n)]
    return sorted(out, key=lambda o: (o[0][0] != "b", o[0][1] != "m", o[0]))


def _ollama_models() -> list[tuple[str, str]]:
    try:
        from . import llm
        names = sorted(m.model for m in llm.client.list().models if "embed" not in m.model)
    except Exception:  # noqa: BLE001
        names = []
    return [(n, n) for n in names]


WHISPER = {"tiny": "75 MB, fastest, most mishearings", "base": "145 MB", "small": "480 MB, the default",
           "medium": "1.5 GB, fewer mishearings, about three times slower on the CPU"}


def _whisper_models() -> list[tuple[str, str]]:
    cache = Path(os.environ.get("HF_HUB_CACHE") or Path.home() / ".cache" / "huggingface" / "hub")
    out = []
    for name, about in WHISPER.items():
        have = (cache / f"models--Systran--faster-whisper-{name}").exists()
        out.append((name, f"{name} ({about}{'' if have else '; downloads at the restart'})"))
    return out


def _claude_models() -> list[tuple[str, str]]:
    return [("", "Claude Code's own default"), ("opus", "Opus (strongest, uses the plan fastest)"),
            ("sonnet", "Sonnet"), ("haiku", "Haiku (lightest)")]


HOST = r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?"

GROUPS: list[tuple[str, str, str, list[Field]]] = [
    ("conversation", "Conversation", "How ORION decides it is your turn and when you have finished.", [
        Field("voice.end_of_turn.pause_ms", "Pause that ends a finished sentence", "number", default=1300,
              low=600, high=4000, step=50, unit="ms",
              help="Shorter answers faster; longer lets you breathe between sentences."),
        Field("voice.end_of_turn.unfinished_pause_ms", "Pause when you stop mid-thought", "number", default=3200,
              low=1000, high=10000, step=100, unit="ms",
              help="Used when your words end on \"and\", \"the\", \"um\": ORION waits this long for the rest."),
        Field("voice.follow_up.after_answer_s", "Keep listening after ORION answers", "number", default=15,
              low=4, high=90, step=1, unit="s",
              help="No wake word is needed for this long after ORION finishes speaking in a spoken conversation."),
        Field("voice.follow_up.after_question_s", "Keep listening after ORION asks you something", "number",
              default=30, low=5, high=180, step=1, unit="s"),
        Field("voice.follow_up.barge_in", "Interrupt ORION by simply talking", "bool", default=True,
              help="Your voice (it must have been taught under VOICE) stops ORION mid-sentence and is heard. "
                   "Off: only \"Orion\" interrupts."),
        Field("voice.wake_model", "Wake on your trained \"Orion\"", "bool", default=True,
              help="Off: every phrase is transcribed and searched for the word (slower, hears more background)."),
    ]),
    ("voice", "Voice", "How ORION sounds and how it hears.", [
        Field("voice.tts.voice", "ORION's voice", "choice", default="bm_george", options=_kokoro_voices,
              note="The next sentence ORION speaks uses it."),
        Field("voice.tts.speed", "Speaking speed", "number", default=1.08, low=0.7, high=1.5, step=0.01,
              help="1.0 is the voice's natural pace."),
        Field("voice.stt.model", "Speech recognition model", "choice", default="small", options=_whisper_models,
              applies="restart", help="Bigger hears you better and answers later."),
    ]),
    ("assistant", "Assistant", "Who ORION is talking to and which model thinks.", [
        Field("owner.name", "Your name", "text", default="User", max_len=40, pattern=r"[^\W\d_][\w .'-]{0,39}",
              note="ORION re-reads its instructions once: the next reply takes about ten seconds longer."),
        Field("owner.address", "How ORION addresses you", "text", default="sir", max_len=30,
              pattern=r"[^\W\d_][\w .'-]{0,29}", help="\"sir\", \"boss\", your first name...",
              note="ORION re-reads its instructions once: the next reply takes about ten seconds longer."),
        Field("llm.model", "Chat model", "choice", default="gemma4:12b", options=_ollama_models,
              help="From the models installed in Ollama. It must support tool calling, and one that does not fit "
                   "the graphics card answers slowly.",
              note="The model loads now; the first reply after a change is slow."),
        Field("claude.model", "Claude Code model", "choice", default="", options=_claude_models, optional=True,
              help="For coding jobs ORION hands to Claude. \"Switch Claude to Opus\", said to ORION, overrides "
                   "this until you say \"default\"."),
    ]),
    ("clients", "Clients", "Who the redesign previews, reports and draft emails are from, and where previews go.", [
        Field("leads.business.name", "Business name", "text", default="", max_len=80),
        Field("leads.business.role", "What you do", "text", default="", max_len=80, optional=True),
        Field("leads.business.email", "Email shown to businesses", "text", default="", max_len=120,
              pattern=r"[^@\s]+@[^@\s]+\.[^@\s]+"),
        Field("leads.business.website", "Website", "text", default="", max_len=120, optional=True,
              pattern=HOST + r"(?:/\S*)?"),
        Field("leads.business.phone", "Phone (optional)", "text", default="", max_len=40, optional=True,
              pattern=r"[+0-9][0-9 ()./-]{4,39}"),
        Field("leads.business.address", "Postal address (optional)", "text", default="", max_len=160, optional=True),
        Field("leads.min_opportunity", "Pitch only sites scoring at least", "number", default=35, low=0, high=100,
              step=1, help="Opportunity score, 0 to 100. A well-kept modern site scores under 20."),
        Field("leads.max_sites_per_run", "Sites audited per search", "number", default=8, low=1, high=12, step=1),
        Field("leads.default_location", "Where to look for clients", "text", default="", max_len=80, optional=True,
              help="The town, region or country 'find me clients' searches when you name none. Empty: where most of your leads are."),
        Field("comfyui.stop_after_idle_minutes", "Shut the image server down after idle minutes", "number", default=5, low=0, high=120,
              step=1, help="It holds about 12 GB of memory while it waits. 0 leaves it running."),
        Field("leads.redesign.section_pictures", "Pictures for sections that have none (per site)", "number", default=10, low=0, high=30,
              help="Text sections with no picture get a free photograph from Unsplash, Pexels or Openverse. 0 turns it off."),
        Field("leads.redesign.generated_pictures", "…of which made with FLUX when no photograph fits", "number", default=3, low=0, high=12,
              help="About a minute each on this PC. 0 = never generate."),
        Field("leads.redesign.stock_photos", "Placeholder photos when a site has none", "bool", default=True,
              help="Free photographs matched to the business, credited in the footer and never shown as its own work."),
        Field("leads.preview.host", "Preview upload: FTP server", "text", default="", max_len=253, optional=True,
              pattern=HOST),
        Field("leads.preview.tls_name", "Preview upload: certificate name", "text", default="", max_len=253,
              optional=True, pattern=HOST,
              help="The name the FTP server's certificate is issued for (cPanel shows your server name)."),
        Field("leads.preview.remote_dir", "Preview upload: folder on the server", "text", default="", max_len=200,
              optional=True, pattern=r"[A-Za-z0-9_./-]*",
              help="Below the FTP account's own folder. Empty when the account already is the preview folder."),
        Field("leads.preview.base_url", "Preview upload: public address", "text", default="", max_len=300,
              optional=True, pattern=r"https://" + HOST + r"(?::\d{1,5})?(?:/[\w./%-]*)?"),
    ]),
    ("marketing", "Marketing reminders", "What ORION says about the post queue.", [
        Field("marketing.announce_posts", "Say when a post goes live or fails", "bool", default=True),
        Field("marketing.reminders.warn_if_nothing_scheduled_hours", "Warn when nothing is scheduled for", "number",
              default=36, low=1, high=336, step=1, unit="h"),
        Field("marketing.reminders.heads_up_minutes_before_post", "Heads-up before a post", "number", default=15,
              low=0, high=240, step=1, unit="min"),
        Field("marketing.reminders.check_every_minutes", "Check the queue every", "number", default=20, low=2,
              high=240, step=1, unit="min", applies="restart"),
    ]),
]
FIELDS: dict[str, Field] = {f.key: f for _, _, _, fields in GROUPS for f in fields}

# name -> (label, help). The only names the panel can write to .env.
SECRETS: dict[str, tuple[str, str]] = {
    "BRAVE_API_KEY": ("Brave Search API key", "Web search, and topping up client searches."),
    "PREVIEW_FTP_USER": ("Preview upload: FTP user", "The FTP account whose folder is your website's /preview."),
    "PREVIEW_FTP_PASSWORD": ("Preview upload: FTP password", "Used only over an encrypted, verified connection."),
    "UNSPLASH_ACCESS_KEY": ("Unsplash access key (optional)", "Better placeholder photographs for redesigns. Free at "
                                                              "unsplash.com/developers; without it public-domain photos are used."),
    "PEXELS_API_KEY": ("Pexels API key (optional)", "A second source of placeholder photographs. Free at pexels.com/api."),
}
MAX_SECRET = 512

# The few voice settings the HUD itself needs (sent in `hello` and after a change).
HUD_VOICE = {"pause_ms": "voice.end_of_turn.pause_ms", "unfinished_pause_ms": "voice.end_of_turn.unfinished_pause_ms",
             "after_answer_s": "voice.follow_up.after_answer_s", "after_question_s": "voice.follow_up.after_question_s",
             "barge_in": "voice.follow_up.barge_in"}


def voice_settings() -> dict:
    return {name: _current(FIELDS[key]) for name, key in HUD_VOICE.items()}


# ---------------------------------------------------------------- reading

def _current(f: Field):
    value = config.get(f.key, f.default)
    if f.kind == "bool":
        return value is not False if f.default is True else value is True
    if f.kind == "number":
        try:
            return _number(f, value)
        except ValueError:
            return f.default
    return "" if value is None else str(value)


def snapshot() -> dict:
    """Everything the panel shows. Secrets appear by name and as set / not set, never by value."""
    groups = []
    for gid, title, about, fields in GROUPS:
        items = []
        for f in fields:
            item = {"key": f.key, "label": f.label, "kind": f.kind, "help": f.help, "value": _current(f),
                    "applies": f.applies}
            if f.kind == "number":
                item.update(min=f.low, max=f.high, step=f.step, unit=f.unit)
            if f.kind == "text":
                item.update(max_len=f.max_len, optional=f.optional)
            if f.kind == "choice":
                options = f.options() if f.options else []
                if item["value"] not in [v for v, _ in options]:        # keep what is set even if it is unusual
                    options.insert(0, (item["value"], f"{item['value']} (current)"))
                item["options"] = [{"value": v, "label": label} for v, label in options]
            items.append(item)
        groups.append({"id": gid, "title": title, "about": about, "fields": items})
    return {"groups": groups, "restart": list(_restart),
            "secrets": [{"name": n, "label": label, "help": about, "set": bool(config.secret(n))}
                        for n, (label, about) in SECRETS.items()],
            "test": bool(config.TEST)}


# ---------------------------------------------------------------- checking one value

def _number(f: Field, value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError("Give a number.")
    try:
        n = float(value)
    except ValueError:
        raise ValueError("Give a number.") from None
    if n != n or not f.low <= n <= f.high:
        raise ValueError(f"Between {f.low:g} and {f.high:g}{' ' + f.unit if f.unit else ''}.")
    whole = float(f.step).is_integer()
    return int(round(n)) if whole else round(n, 3)


def check(key: str, value):
    """The value as it will be stored, or ValueError with a sentence for the owner."""
    f = FIELDS.get(key)
    if f is None:
        raise ValueError("This setting cannot be changed here.")
    if f.kind == "bool":
        if not isinstance(value, bool):
            raise ValueError("Choose on or off.")
        return value
    if f.kind == "number":
        return _number(f, value)
    if not isinstance(value, str):
        raise ValueError("Give text.")
    value = value.strip()
    if len(value) > f.max_len or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError(f"At most {f.max_len} characters, on one line.")
    if f.kind == "choice":
        if value == "" and f.optional:
            return UNSET
        if value not in [v for v, _ in (f.options() if f.options else [])]:
            raise ValueError("Choose one of the listed values.")
        return value
    if not value:
        if not f.optional:
            raise ValueError("This cannot be empty.")
        return ""
    if f.pattern and not re.fullmatch(f.pattern, value):
        raise ValueError("That does not look right for this setting.")
    return value


# ---------------------------------------------------------------- config.yaml, line by line

_KEY = r"(?P<indent>[ ]*)(?P<key>{key})[ ]*:(?P<rest>.*)$"


def _scalar(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return f"{value:g}" if isinstance(value, float) else str(value)
    text = str(value)
    plain = re.fullmatch(r"[A-Za-z0-9_./@+][A-Za-z0-9_./:@+ -]*", text) and ": " not in text and not text.endswith((" ", ":"))
    if plain:
        try:
            if yaml.safe_load(text) == text:
                return text
        except yaml.YAMLError:
            pass
    return json.dumps(text, ensure_ascii=False)


def _split_comment(rest: str) -> tuple[str, str]:
    """' value   # note' -> (' value', '   # note'), leaving a # inside quotes alone."""
    quote = ""
    for i, ch in enumerate(rest):
        if quote:
            if ch == quote and (quote == "'" or rest[i - 1] != "\\"):
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == "#" and (i == 0 or rest[i - 1] in " \t"):
            return rest[:i].rstrip(), rest[len(rest[:i].rstrip()):]
    return rest.rstrip(), ""


def _real(line: str) -> bool:
    return bool(line.strip()) and not line.lstrip().startswith("#")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _block(lines: list[str], start: int, indent: int) -> int:
    """Index just past the last real line of the block that the key on line `start` opens."""
    end = start + 1
    for i in range(start + 1, len(lines)):
        if _real(lines[i]):
            if _indent(lines[i]) <= indent:
                break
            end = i + 1
    return end


def _find(lines: list[str], key: str, lo: int, hi: int, indent: int | None) -> int | None:
    pattern = re.compile(_KEY.format(key=re.escape(key)))
    for i in range(lo, hi):
        m = pattern.match(lines[i])
        if m and _real(lines[i]) and (indent is None or len(m["indent"]) == indent):
            return i
    return None


def set_yaml(text: str, path: str, value) -> str:
    """config.yaml text with one scalar set (or commented out when value is UNSET); everything else untouched."""
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.replace("\r\n", "\n").split("\n")
    parts = path.split(".")
    lo, hi, indent, parent_indent = 0, len(lines), 0, -2
    for depth, part in enumerate(parts):
        last = depth == len(parts) - 1
        at = _find(lines, part, lo, hi, indent)
        if at is None:
            if value is UNSET:
                return text                                    # already not set
            new_line = f"{' ' * indent}{part}:" + (f" {_scalar(value)}" if last else "")
            # A commented-out example of this key ("  # model: opus") is where the owner expects it to appear.
            hint = re.compile(rf"[ ]*#[ ]?{re.escape(part)}[ ]*:") if last else None
            spot = next((i for i in range(lo, hi) if hint and hint.match(lines[i])), None)
            if spot is not None:
                lines[spot] = new_line
                at = spot
            else:
                at = hi
                lines.insert(at, new_line)
                hi += 1
            if last:
                break
            lo, hi, parent_indent, indent = at + 1, at + 1, indent, indent + 2
            continue
        m = re.match(_KEY.format(key=re.escape(part)), lines[at])
        if last:
            body, comment = _split_comment(m["rest"])
            block_end = _block(lines, at, indent)
            if body.strip() in ("", "|", ">") and block_end > at + 1:
                raise ValueError(f"{path} holds a group of settings, not one value.")
            if body.strip().startswith(("[", "{")):
                raise ValueError(f"{path} holds a list, not one value.")
            if value is UNSET:
                lines[at] = f"{' ' * indent}# {part}:{body}{comment}"
                break
            head = f"{' ' * indent}{part}: {_scalar(value)}"
            if comment:                                        # the note stays, in its old column when it fits
                column = len(lines[at]) - len(comment.lstrip())
                head = head.ljust(max(column, len(head) + 2)) + comment.lstrip()
            lines[at] = head
            break
        end = _block(lines, at, indent)
        child = next((_indent(lines[i]) for i in range(at + 1, end) if _real(lines[i])), indent + 2)
        lo, hi, parent_indent, indent = at + 1, end, indent, child
    return newline.join(lines)


def _assign(tree: dict, path: str, value) -> None:
    parts = path.split(".")
    node = tree
    for part in parts[:-1]:
        nxt = node.get(part)
        if not isinstance(nxt, dict):
            if value is UNSET:
                return
            nxt = node[part] = {}
        node = nxt
    if value is UNSET:
        node.pop(parts[-1], None)
    else:
        node[parts[-1]] = value


def _same(a, b) -> bool:
    """Equal settings, where an empty group and a missing or null one are the same thing."""
    if isinstance(a, dict) or isinstance(b, dict):
        a, b = a or {}, b or {}
        if not isinstance(a, dict) or not isinstance(b, dict):
            return False
        return all(_same(a.get(k), b.get(k)) for k in set(a) | set(b))
    return a == b and type(a) is type(b) or (isinstance(a, (int, float)) and isinstance(b, (int, float))
                                             and not isinstance(a, bool) and not isinstance(b, bool) and a == b)


def _write(path: Path, text: str) -> None:
    """Replace a file in one step, so a crash never leaves half a file."""
    tmp = path.with_name(path.name + ".orion-tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


def _config_text() -> str:
    path = config_path()
    if not path.exists() and path != config.ROOT / "config.yaml":      # a test copy starts from the real settings
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((config.ROOT / "config.yaml").read_bytes())
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def save(changes: dict) -> dict:
    """Check and store settings. Returns {saved: [{key, label, applies, note}], errors: {key: sentence}, ...}.

    Valid changes are saved even when others in the same request are refused, and each refusal says why.
    """
    if not isinstance(changes, dict) or len(changes) > len(FIELDS):
        raise ValueError("Send the changed settings as key and value pairs.")
    good, errors = {}, {}
    for key, value in changes.items():
        try:
            good[str(key)] = check(str(key), value)
        except ValueError as e:
            errors[str(key)] = str(e)
    saved = []
    with _lock:
        # Only what really differs is written, so an untouched field never rewrites a line.
        good = {k: v for k, v in good.items() if not _same(config.get(k), v)
                and not (v is UNSET and config.get(k) in (None, ""))}
        if good:
            old_text = _config_text()
            want = yaml.safe_load(old_text) or {}
            text = old_text
            try:
                for key, value in good.items():
                    text = set_yaml(text, key, value)
                    _assign(want, key, value)
                got = yaml.safe_load(text) or {}
            except (ValueError, yaml.YAMLError) as e:
                raise RuntimeError(f"config.yaml could not be edited safely, so nothing was changed ({e}).") from None
            if not _same(got, want):
                raise RuntimeError("config.yaml could not be edited safely, so nothing was changed. "
                                   "Edit the file by hand for this setting.")
            _write(config_path(), text)
            for key, value in good.items():
                _assign(config.CFG, key, value)
                f = FIELDS[key]
                if f.applies == "restart" and f.label not in _restart:
                    _restart.append(f.label)
                saved.append({"key": key, "label": f.label, "applies": f.applies, "note": f.note})
    if saved:
        _applied({s["key"] for s in saved})
    return {"saved": saved, "errors": errors, "restart": list(_restart), "voice": voice_settings()}


def _applied(keys: set[str]) -> None:
    """Make saved settings take effect in the running service where that is possible."""
    from .hub import hub
    if "voice.wake_model" in keys:
        from .voice import listener
        listener.MODELS.stamp = None
        listener.MODELS.checked = 0
    if "llm.model" in keys and not config.TEST:
        from . import brain
        threading.Thread(target=brain.prewarm, daemon=True, name="orion-prewarm").start()
    hub.emit("settings", keys=sorted(keys), voice=voice_settings(), llm=str(config.get("llm.model", "")),
             owner=config.get("owner.name"), listener="voice.wake_model" in keys)


# ---------------------------------------------------------------- .env

def _env_line(name: str, value: str) -> str:
    """NAME=value in a form python-dotenv reads back exactly; ValueError if no form does."""
    from dotenv import dotenv_values
    candidates = [f"{name}={value}"]
    if "'" not in value and "\\" not in value:
        candidates.append(f"{name}='{value}'")
    candidates.append(name + '="' + value.replace("\\", "\\\\").replace('"', '\\"') + '"')
    for line in candidates:
        if dotenv_values(stream=io.StringIO(line + "\n")).get(name) == value:
            return line
    raise ValueError("This value has characters that cannot be stored in .env.")


def set_secret(name: str, value: str | None) -> dict:
    """Store (or with value None, remove) one secret in .env. Returns only {name, set}: never the value."""
    from dotenv import dotenv_values
    if name not in SECRETS:
        raise ValueError("This key cannot be changed here.")
    if value is not None:
        if not isinstance(value, str):
            raise ValueError("Give the value as text.")
        value = value.strip()
        if not value:
            raise ValueError("Type the new value first.")
        if len(value) > MAX_SECRET or any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError(f"At most {MAX_SECRET} characters, on one line.")
    with _lock:
        path = env_path()
        text = ""
        if path.exists():
            with open(path, encoding="utf-8", newline="") as f:
                text = f.read()
        newline = "\r\n" if "\r\n" in text else "\n"
        lines = text.replace("\r\n", "\n").split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        before = dotenv_values(stream=io.StringIO(text))
        mine = re.compile(rf"\s*(?:export\s+)?{re.escape(name)}\s*=")
        hits = [i for i, line in enumerate(lines) if mine.match(line)]
        if value is None:
            lines = [line for i, line in enumerate(lines) if i not in hits]
        else:
            line = _env_line(name, value)
            if hits:
                lines[hits[0]] = line
                lines = [x for i, x in enumerate(lines) if i not in hits[1:]]
            else:
                lines.append(line)
        new_text = newline.join(lines) + (newline if lines else "")
        after = dotenv_values(stream=io.StringIO(new_text))
        expected = {k: v for k, v in before.items() if k != name}
        if value is not None:
            expected[name] = value
        if dict(after) != expected:       # another line would have changed: refuse rather than damage the file
            raise RuntimeError(".env could not be edited safely, so nothing was changed.")
        path.parent.mkdir(parents=True, exist_ok=True)
        _write(path, new_text)
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    return {"name": name, "set": value is not None}
