"""Combined tools: what the model is offered in place of 60 narrower ones (12 Dec 2026).

Every tool here only routes. A call such as window(action="close", title="Notepad") is resolved by `tools.resolve`
into close_window(title="Notepad") before anything runs, so the original tool's checks, confirmations, background
running, goal rules and records apply unchanged. The original tools stay registered under their own names (goals,
old plans, tests and the self-test still call them); they are only taken off the model's list.

To add an ability to one of these, add its action here and point it at the tool that does it.
"""
from . import combined


def _s(desc: str = "") -> dict:
    return {"type": "string", "description": desc} if desc else {"type": "string"}


def _i(desc: str = "") -> dict:
    return {"type": "integer", "description": desc} if desc else {"type": "integer"}


def _same(a: dict) -> dict:
    return a


def _only(*keys: str):
    return lambda a: {k: a[k] for k in keys if k in a}


def _rename(**names: str):
    """Keep the listed arguments, renamed: _rename(title='window') turns title into window."""
    return lambda a: {new: a[old] for old, new in names.items() if old in a}


# ------------------------------------------------------------------------------------------------- the PC

combined(
    "window",
    "Windows on this PC. list = what is open, on which monitor, what covers what. front, maximize, minimize, "
    "restore, close = one window by part of its title. move = to another monitor (empty title moves ORION). "
    "orion_full = ORION full screen again; split = ORION beside the top window. "
    "Use for 'show me Chrome', 'maximize Facebook', 'close Notepad', 'move ORION to the second monitor'.",
    {"action": {"type": "string", "enum": ["list", "front", "maximize", "minimize", "restore", "close", "move",
                                           "orion_full", "split"]},
     "title": _s("Part of the window title"),
     "monitor": _s("For move: next, second, primary, 1, 2, left or right")},
    ["action"],
    {"list": ("list_windows", lambda a: {}),
     "front": ("control_window", lambda a: {"title": a.get("title", ""), "action": "front"}),
     "maximize": ("control_window", lambda a: {"title": a.get("title", ""), "action": "maximize"}),
     "minimize": ("control_window", lambda a: {"title": a.get("title", ""), "action": "minimize"}),
     "restore": ("control_window", lambda a: {"title": a.get("title", ""), "action": "restore"}),
     "close": ("close_window", lambda a: {"title": a.get("title", "")}),
     "move": ("move_window", _rename(title="window", monitor="monitor")),
     "orion_full": ("arrange_windows", lambda a: {"layout": "orion_full"}),
     "split": ("arrange_windows", lambda a: {"layout": "split"})},
    label="windows")

combined(
    "files",
    "Files and folders anywhere on the PC. find = say where something is; open = open a file or folder by path, "
    "place (desktop, downloads, D drive, a project) or name; new_folder = create a folder (location default "
    "desktop). Use for 'where is my invoice pdf', 'open my downloads', 'make a folder Invoices on the D drive'.",
    {"action": {"type": "string", "enum": ["find", "open", "new_folder"]},
     "name": _s("File or folder name, path or place"),
     "location": _s("Optional: where to look or create it"),
     "kind": {"type": "string", "enum": ["any", "file", "folder"], "description": "Default any"}},
    ["action", "name"],
    {"find": ("find_items", _rename(name="query", location="location", kind="kind")),
     "open": ("open_item", _rename(name="target", location="location", kind="kind")),
     "new_folder": ("create_folder", _only("name", "location"))},
    label="files")

combined(
    "workspace",
    "Text files in his local development workspace (Desktop\\local_development): list, read, or write code, notes, "
    "HTML, lists. write mode: create (default, never replaces), overwrite (backs up the old one) or append. "
    "Use for 'write notes.txt with ...', 'what is in my local development folder', 'read my todo list'.",
    {"action": {"type": "string", "enum": ["list", "read", "write"]},
     "path": _s("File or folder inside the workspace, e.g. 'TestProject/notes.md'"),
     "content": _s("For write: the full text"),
     "mode": {"type": "string", "enum": ["create", "overwrite", "append"]}},
    ["action"],
    {"list": ("list_workspace", _rename(path="folder")),
     "read": ("read_file", _only("path")),
     "write": ("write_file", _only("path", "content", "mode"))},
    label="workspace")

combined(
    "media",
    "Music and sound. play = a song, artist, genre or mood (a local file, else YouTube in Chrome). The others "
    "control whatever is playing and the volume. Use for 'play some Hans Zimmer', 'pause', 'next song', "
    "'volume to 30'.",
    {"action": {"type": "string", "enum": ["play", "play_pause", "next", "previous", "stop", "mute", "volume_up",
                                           "volume_down", "set_volume"]},
     "query": _s("For play: what to play"),
     "percent": _i("For set_volume: 0-100")},
    ["action"],
    {"play": ("play_music", _only("query")),
     **{a: ("media_control", (lambda a_: lambda x: {"action": a_, **_only("percent")(x)})(a))
        for a in ("play_pause", "next", "previous", "stop", "mute", "volume_up", "volume_down", "set_volume")}},
    label="media")

combined(
    "pc",
    "This PC's health. report = CPU, memory, GPU, disks, uptime, heaviest processes and any problems; "
    "free_memory = shut the idle image server and unload spare models. Use for 'how is my PC', "
    "'what is using my RAM', 'free up memory'.",
    {"action": {"type": "string", "enum": ["report", "free_memory"]}},
    ["action"],
    {"report": ("system_report", lambda a: {}), "free_memory": ("free_memory", lambda a: {})},
    label="PC")

combined(
    "reminder",
    "Reminders. add with in_minutes or an exact local 'at' (YYYY-MM-DD HH:MM; work it out from the date in the "
    "live context); list; delete by id. Use for 'remind me at 6 pm to post the reel', 'what reminders do I have'.",
    {"action": {"type": "string", "enum": ["add", "list", "delete"]},
     "text": _s("For add: what to remind about"),
     "at": _s("YYYY-MM-DD HH:MM"), "in_minutes": _i(),
     "repeat": {"type": "string", "enum": ["none", "daily", "weekly"]},
     "reminder_id": _i("For delete")},
    ["action"],
    {"add": ("add_reminder", _only("text", "at", "in_minutes", "repeat")),
     "list": ("list_reminders", lambda a: {}),
     "delete": ("delete_reminder", _only("reminder_id"))},
    label="reminders")

# ------------------------------------------------------------------------------------------------- memory

combined(
    "memory",
    "Long-term memory. remember = store one fact or preference ('remember that ...'); recall = look up what was "
    "said or saved before ('what do you remember about ...', 'what do you know about me'); forget = delete the "
    "best match or memory number; save_note = keep a whole discussion, list or plan as a note (also written to "
    "Obsidian); sync = retry the Obsidian export.",
    {"action": {"type": "string", "enum": ["remember", "recall", "forget", "save_note", "sync"]},
     "text": _s("remember: the fact as one sentence. recall/forget: what, in a few words. save_note: every point"),
     "title": _s("save_note: the topic"),
     "kind": {"type": "string", "enum": ["preference", "personal", "person", "project", "plan", "fact", "insight"]},
     "offset": _i("recall: start at this result number")},
    ["action"],
    {"remember": ("remember", lambda a: {"fact": a.get("text", ""), **_only("kind")(a)}),
     "recall": ("recall", lambda a: {**_rename(text="topic")(a), **_only("offset")(a)}),
     "forget": ("forget", lambda a: {"what": a.get("text", "")}),
     "save_note": ("capture_note", lambda a: {"title": a.get("title") or a.get("text", "")[:80],
                                              "content": a.get("text", "")}),
     "sync": ("sync_obsidian", lambda a: {})},
    label="memory")

# ------------------------------------------------------------------------------------------------- the HUD

_GESTURES = ["salute", "stretch", "shake_head", "dismiss", "defeat", "tablet"]
_LAYOUT = ["full", "panels", "hide_left", "show_left", "hide_right", "show_right", "coding_window",
           "marketing_window", "production_window", "review_window", "settings_window", "close_windows",
           "floating_windows", "classic_panels"]

combined(
    "hud",
    "ORION's own screen and body. body / core = show the holographic humanoid or the plain core sphere. "
    "salute, stretch, shake_head, dismiss, defeat, tablet = one gesture. mirror_on / mirror_off = copy his "
    "movements through the camera. full / panels / hide_left / show_left / hide_right / show_right = side panels. "
    "coding_window, marketing_window, production_window, review_window, settings_window, close_windows, "
    "floating_windows, classic_panels = the floating windows. Not for the mind map (mind_map).",
    {"action": {"type": "string", "enum": ["body", "core", *_GESTURES, "mirror_on", "mirror_off", *_LAYOUT]}},
    ["action"],
    {"body": ("hud_form", lambda a: {"action": "humanoid"}),
     "core": ("hud_form", lambda a: {"action": "core"}),
     **{g: ("hud_gesture", (lambda g_: lambda a: {"gesture": g_})(g)) for g in _GESTURES},
     "mirror_on": ("hud_mirror", lambda a: {"action": "on"}),
     "mirror_off": ("hud_mirror", lambda a: {"action": "off"}),
     **{x: ("hud_layout", (lambda x_: lambda a: {"action": x_})(x)) for x in _LAYOUT}},
    label="HUD")

# ------------------------------------------------------------------------------------------------- work

combined(
    "marketing",
    "The Marketing Agent's post queue (Facebook, LinkedIn, Instagram). queue = drafts, scheduled posts, failures, "
    "last post; stats = results; open = show one post in the dashboard; start = start its runner; write = one new "
    "draft post with its picture; week = a new week of drafts (1-2 minutes). Approving, posting, editing and "
    "deleting have their own tools.",
    {"action": {"type": "string", "enum": ["queue", "stats", "open", "start", "write", "week"]},
     "topic": _s("write: what the post is about, in his words"),
     "channel": _s("facebook, linkedin or instagram; default facebook"),
     "kind": _s("write: tip, offer, question, showcase or use_case"),
     "when": _s("write: 'YYYY-MM-DD HH:MM', 'today HH:MM' or 'tomorrow HH:MM'"),
     "post_id": _i("open: the post number"),
     "days": _i("stats: look-back days, default 30"),
     "brand": _s("week: brand slug, empty for the default")},
    ["action"],
    {"queue": ("marketing_status", lambda a: {}),
     "stats": ("marketing_stats", _only("days")),
     "open": ("marketing_open_post", _only("post_id")),
     "start": ("marketing_start", lambda a: {}),
     "write": ("marketing_write_post", _only("topic", "channel", "kind", "when")),
     "week": ("marketing_generate_week", _only("brand"))},
    label="marketing")

combined(
    "leads",
    "Saved leads (potential clients) and what ORION made for them. list = best first; open = the lead's site, "
    "redesign, report (PDF), picture, folder or Claude build; draft_email = write or rewrite the first email (en or "
    "bg; never sent); upload_preview / remove_preview = put the redesign on his website for a private link, or take "
    "it down; library = open the section design library. Lead = id number, domain or business name.",
    {"action": {"type": "string", "enum": ["list", "open", "draft_email", "upload_preview", "remove_preview",
                                           "library"]},
     "lead": _s("id number, domain or business name"),
     "what": {"type": "string", "enum": ["site", "redesign", "report", "picture", "folder", "build"]},
     "language": {"type": "string", "enum": ["", "en", "bg"]},
     "instruction": _s("draft_email: how to change the current draft, in his words")},
    ["action"],
    {"list": ("list_leads", lambda a: {}),
     "open": ("open_lead", _only("lead", "what")),
     "draft_email": ("draft_outreach", _only("lead", "language", "instruction")),
     "upload_preview": ("publish_preview", lambda a: {**_only("lead")(a), "action": "upload"}),
     "remove_preview": ("publish_preview", lambda a: {**_only("lead")(a), "action": "remove"}),
     "library": ("show_section_library", lambda a: {})},
    label="leads")

combined(
    "model_3d",
    "3D models made on this PC, free. make = an object from a few English words (about five minutes) or a wordmark "
    "(a name as solid letters, seconds); name a lead to give it to its 3D redesign. list = the library (open=true "
    "opens the folder). Use for 'make a 3D model of a tooth', 'which 3D models do we have'.",
    {"action": {"type": "string", "enum": ["make", "list"]},
     "subject": _s("make: the object, or the exact letters of a wordmark"),
     "kind": {"type": "string", "enum": ["object", "wordmark"]},
     "material": {"type": "string", "enum": ["clay", "porcelain", "plastic", "rubber", "steel", "chrome", "gold",
                                             "glass"]},
     "lead": _s("make: a saved lead to give it to"),
     "open": {"type": "boolean"}},
    ["action"],
    {"make": ("make_3d_model", _only("subject", "kind", "material", "lead")),
     "list": ("list_3d_models", _only("open"))},
    label="3D models")

combined(
    "music_studio",
    "Music Studio for your music channel channel, all local. playlist = a complete playlist video (music, "
    "opening scene, artwork, render; genres noir jazz, lo-fi jazz hop, bossa nova lounge; keep his words in brief); "
    "tracks = queue original instrumental tracks; scene = a short old-movie opening recorded by the cast; "
    "new_voice = design a character voice and audition it; keep_voice / drop_voice = the cast; compare_voices; "
    "revise_dialogue = rewrite one beat; fixed_camera_cut = a locked-camera cut of a finished package; status.",
    {"action": {"type": "string", "enum": ["playlist", "tracks", "scene", "new_voice", "keep_voice", "drop_voice",
                                           "compare_voices", "revise_dialogue", "fixed_camera_cut", "status"]},
     "brief": _s("What he wants, in his words (genre, mood, track count, length)"),
     "title": _s("tracks: album title"),
     "minutes": {"type": "number", "description": "Total minutes, if he said"},
     "count": _i("playlist: number of tracks, if he said"),
     "character": _s("new_voice: e.g. The Gentleman, The Lady, The Detective"),
     "voice": _s("new_voice: age, gender, pitch, texture, accent"),
     "text": _s("new_voice: a short line; revise_dialogue: the new line"),
     "voice_id": _s("keep_voice / drop_voice / re-audition: casting id"),
     "production_id": _s(), "beat": _i(), "package_id": _s()},
    ["action"],
    {"playlist": ("produce_playlist", _only("brief", "count", "minutes")),
     "tracks": ("produce_music", lambda a: {"title": a.get("title") or a.get("brief", "New tracks")[:60],
                                            "minutes": a.get("minutes") or 10, **_only("brief")(a)}),
     "scene": ("studio_scene", _only("brief")),
     "new_voice": ("studio_audition", _only("character", "text", "voice", "voice_id")),
     "keep_voice": ("studio_cast_voice", lambda a: {**_only("voice_id")(a), "keep": True}),
     "drop_voice": ("studio_cast_voice", lambda a: {**_only("voice_id")(a), "keep": False}),
     "compare_voices": ("compare_studio_voices", lambda a: {"brief": a.get("brief") or "A noir scene."}),
     "revise_dialogue": ("studio_revise_dialogue", _only("production_id", "beat", "text")),
     "fixed_camera_cut": ("studio_replace_zoom", _only("package_id")),
     "status": ("studio_production_status", lambda a: {})},
    label="Music Studio")

# ------------------------------------------------------------------------------------------------- ORION itself

combined(
    "task",
    "Running and recent jobs (coding, self-development, clients, videos, music, any background tool). status = the "
    "real stage and latest steps, never a guess ('how is it going', 'what are you doing'); cancel = stop one "
    "(task id, tool, claude/codex/local, coding or all); pause / resume / revise = steer a coding job mid-way "
    "('make it blue instead', 'use Codex for that'). A correction revises the existing job: never start a second.",
    {"action": {"type": "string", "enum": ["status", "cancel", "pause", "resume", "revise"]},
     "task": _s("Task id, tool name or project; empty = all / the only one"),
     "instruction": _s("revise: the full correction in his words"),
     "engineer": _s("Only if he names one: claude, codex or local"),
     "model": _s("Only if he names an exact model")},
    ["action"],
    {"status": ("task_status", _only("task")),
     "cancel": ("cancel_task", _only("task")),
     **{x: ("control_coding_task", (lambda x_: lambda a: {"action": x_, **_only("task", "instruction", "engineer",
                                                                                 "model")(a)})(x))
        for x in ("pause", "resume", "revise")}},
    label="tasks")

combined(
    "orion_status",
    "Facts about ORION itself. capabilities = what it can do, which models run, whether saved changes are loaded; "
    "engineers = Claude Code / Codex / local model, their models and usage limits; coding_choice = who would get a "
    "coding job and why; problems = recent failures; reliability = measured failures and latency; last_update = "
    "the report of the last self-development; changes = CHANGES.md and git; goal = how a goal stands; "
    "phone = phone access.",
    {"action": {"type": "string", "enum": ["capabilities", "models", "updates_loaded", "engineers", "coding_choice",
                                           "problems", "reliability", "last_update", "changes", "goal", "phone"]},
     "about": _s("coding_choice: the job; goal: words from the goal"),
     "count": _i("problems: how many, default 3"),
     "refresh": {"type": "boolean", "description": "engineers: measure Claude usage fresh"}},
    ["action"],
    {"capabilities": ("system_status", lambda a: {}),
     "models": ("system_status", lambda a: {"focus": "models"}),
     "updates_loaded": ("system_status", lambda a: {"focus": "activation"}),
     "engineers": ("engineer_status", _only("refresh")),
     "coding_choice": ("coding_choice", _rename(about="request")),
     "problems": ("what_went_wrong", _only("count")),
     "reliability": ("reliability_status", lambda a: {"focus": "failures"}),
     "last_update": ("update_report", lambda a: {}),
     "changes": ("recent_changes", lambda a: {}),
     "goal": ("goal_status", _rename(about="goal")),
     "phone": ("mobile_connection", lambda a: {})},
    label="ORION status")

combined(
    "self_care",
    "Look after ORION itself. restart = reload so changes take effect ('restart', 'reboot yourself', 'apply the "
    "changes'); self_test = check everything works; undo = put the code back to before the last self-development "
    "and restart; set_model = which model a coding engineer uses (claude: opus, fable, sonnet, haiku; codex: a "
    "model name; default).",
    {"action": {"type": "string", "enum": ["restart", "self_test", "undo", "set_model"]},
     "phrase": _s("self_test: a safe command to try on the test copy"),
     "engineer": _s("set_model: claude or codex"),
     "model": _s("set_model: the model")},
    ["action"],
    {"restart": ("restart_orion", lambda a: {}),
     "self_test": ("run_self_test", _only("phrase")),
     "undo": ("undo_last_change", lambda a: {}),
     "set_model": ("set_engineer_model", _only("engineer", "model"))},
    label="self care")
