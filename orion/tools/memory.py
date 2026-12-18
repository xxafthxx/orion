"""Memory tools: remember on request, recall what is stored, forget on request (core logic in orion/memory.py)."""
from __future__ import annotations

import re

from .. import memory
from . import Ctx, tool


@tool("capture_note",
      "Save a complete discussion, insight, behavior pattern list or action plan as a searchable topic note "
      "and automatically export it as Markdown to the configured Obsidian Second Brain vault. "
      "Use for 'remember these patterns', 'save this discussion', 'make a note of these insights'. Preserve every "
      "point actually discussed, with its context; never fill gaps with general knowledge. recall retrieves notes.",
      {"title": {"type": "string", "description": "Descriptive topic, e.g. Successful people's behavior patterns"},
       "content": {"type": "string", "description": "All discussed points as newline bullets, with context and attribution"}},
      ["title", "content"], label="save topic note")
def capture_note(ctx: Ctx, title: str, content: str) -> str:
    if not title.strip() or not content.strip():
        raise RuntimeError("A topic and the actual discussion points are needed to save a note.")
    ctx.progress("Saving discussion note")
    status, row = memory.add(f"# {title.strip()}\n\n{content.strip()}", "insight", source="told")
    if status == "refused":
        raise RuntimeError(row["text"])
    return (f"{'Already saved' if status == 'kept' else 'Saved'} topic note #{row['id']}:\n{row['text']}\n"
            + str(row.get('obsidian', {}).get('status', '')))


@tool("remember",
      "Store a fact, preference or detail in long-term memory so you still know it in future conversations. Use when "
      "the user says 'remember that ...', 'don't forget ...', 'keep in mind ...', 'note that I prefer ...'. Write the "
      "fact as one standalone sentence about him, e.g. 'Alex's sister is called Sam.'",
      {"fact": {"type": "string", "description": "The fact as one complete sentence"},
       "kind": {"type": "string", "enum": list(memory.KINDS), "description": "Type of fact, default fact"},
       "scope": {"type": "string", "description": "personal, or a project name; default personal"},
       "expires_at": {"type": "string", "description": "Optional local expiry YYYY-MM-DD HH:MM"}},
      ["fact"], label="remember")
def remember(ctx: Ctx, fact: str, kind: str = "fact", scope: str = "personal", expires_at: str = "") -> str:
    ctx.progress("Saving to memory")
    status, row = memory.add(fact, kind, source="told", scope=scope, expires_at=expires_at)
    if status == "refused":
        raise RuntimeError(f"Not stored: {row['text']}")
    if row.get('obsidian'):
        return f"Saved in memory: {row['text']}\n{row['obsidian']['status']}"
    if status == "kept":
        return f"I already had that in memory: {row['text']}"
    if status == "updated":
        return f"Updated my memory. Before: {row['old']} Now: {row['text']}"
    return f"Stored in long-term memory: {row['text']}"


@tool("recall",
      "Look up what you remember from earlier conversations. Use for 'what do you remember about ...', 'do you "
      "remember ...', 'what do you know about me', 'what is my favourite ...', 'what did I tell you about ...'. "
      "Also retrieves complete discussion notes, insights, lists and behavior patterns. Do not invent missing "
      "points. Leave the topic empty to list memories. If more remain, use the returned offset to read the next page.",
      {"topic": {"type": "string", "description": "What to look up, in a few words; empty = everything"},
       "offset": {"type": "integer", "description": "Start at this result number; default 0"}},
      label="recall")
def recall(ctx: Ctx, topic: str = "", offset: int = 0) -> str:
    ctx.progress(f"Searching memory: {topic}" if topic.strip() else "Reading my memory")
    general = not topic.strip() or re.fullmatch(r"\W*(me|myself|everything|all|anything|about me|you know)\W*",
                                                topic.strip().lower())
    offset = max(0, offset)
    rows = memory.all_memories(offset + 26) if general else memory.search(topic, offset + 26)
    rows = rows[offset:]
    if not rows:
        if offset:
            return "No more memories on this page."
        total = memory.count()
        return (f"Nothing in my memory matches '{topic}'. I have {total} other memories." if total and not general
                else "My memory is empty so far.")
    lines = []
    for m in rows:
        line = f"#{m['id']} ({m['updated_at'][:10]}, {m['source']}, {m['verification']}): {m['text']}"
        if len(lines) >= 25 or (lines and sum(map(len, lines)) + len(line) > 5200):
            break
        lines.append(line)
    if len(lines) < len(rows):
        lines.append(f"More memories remain: call memory with action recall, the same text and offset={offset + len(lines)}.")
    head = f"{memory.count()} memories in total; most recent first:" if general else f"Memories about '{topic}':"
    return head + "\n" + "\n".join(lines)


@tool("forget",
      "Delete something from long-term memory. Use for 'forget that ...', 'forget what I said about ...', 'delete the "
      "memory about ...'. Removes the single best match (or the memory with that number) and says what it removed.",
      {"what": {"type": "string", "description": "What to forget, in a few words, or a memory number like 12"}},
      ["what"], label="forget")
def forget(ctx: Ctx, what: str) -> str:
    ctx.progress("Searching memory")
    num = re.fullmatch(r"\D*#?(\d+)\D*", what.strip())
    if num and len(what.strip()) <= 12:
        row = memory.delete(int(num.group(1)))
    else:
        hits = memory.search(what, 1)
        row = memory.delete(hits[0]["id"]) if hits else None
    if not row:
        raise RuntimeError(f"Nothing in my memory matches '{what}', so nothing was deleted.")
    return (f"Forgotten (deleted from memory): {row['text']}"
            "\nPreviously exported Obsidian files are independent copies and remain in the vault.")


SELFTEST = [("recall", {"topic": "favourite"})]          # read-only
