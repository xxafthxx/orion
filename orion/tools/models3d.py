"""3D models made on this PC: an object from words (FLUX, TripoSG, Blender) or a name in solid letters (Blender)."""
from __future__ import annotations

from pathlib import Path

from ..agency import models3d
from . import Ctx, tool, windows


@tool("make_3d_model", "Make a 3D model on this PC, free: an OBJECT from a few words (about five minutes) or a WORDMARK (a "
      "name as solid 3D letters, seconds). Name a lead and its 3D redesign or build will use it. Use for 'make a 3D model "
      "of a tooth', 'make a 3D wrench for lead 3', 'make the name Acme in 3D letters'. One plain object, not a person, "
      "animal or scene.",
      {"subject": {"type": "string", "description": "The object in a few English words, or the exact letters of a wordmark"},
       "kind": {"type": "string", "enum": ["object", "wordmark"], "description": "Default object"},
       "material": {"type": "string", "enum": list(models3d.MATERIALS), "description": "Default clay"},
       "lead": {"type": "string", "description": "A saved lead to give it to, else empty"}},
      ["subject"], label="3D model", background=True)
def make_3d_model(ctx: Ctx, subject: str, kind: str = "object", material: str = "", lead: str = "") -> str:
    from . import leads
    target = leads._resolve(lead) if lead else None
    if lead and not target:
        return "No saved lead matches that. Call leads with action list to see them."
    if kind == "wordmark":
        ctx.plan("setting the letters")
        meta = models3d.wordmark(subject, material or "steel", say=ctx.progress)
        said = f"The name '{meta['text']}' is now a 3D model in {meta['material']}"
    else:
        ctx.plan("drawing the object", "turning it into a 3D shape", "cleaning it up in Blender")
        meta = models3d.generate(ctx, subject, material or "clay")
        verdict = meta["judged"]
        said = (f"A 3D model of {meta['subject']} is made ({meta['triangles']:,} triangles, {meta['material']}). "
                + ("The local model looked at it and recognises it." if verdict["recognisable"] else
                   f"Check it before using it: the local model says it looks like '{verdict['shows']}'." if verdict["recognisable"] is False
                   else "It was not checked by the local model: look at it before using it."))
    if target:
        models3d.attach(target["domain"], meta["name"])
        said += f" It is attached to {target['name']}: say 'redesign lead {target['id']} in 3D' to see it on their site."
    return f"{said} It is called {meta['name']} in the model library; its picture is {meta['preview']}."


@tool("list_3d_models", "List the 3D models in ORION's library, or open their folder. Use for 'which 3D models do we have'.",
      {"open": {"type": "boolean", "description": "true to open the folder"}}, [], label="3D models")
def list_3d_models(ctx: Ctx, open: bool = False) -> str:  # noqa: A002  (the model reads the parameter's name)
    found = models3d.library()
    if open and models3d.LIB.is_dir():
        import os
        os.startfile(str(models3d.LIB))  # noqa: S606  (Explorer, on a folder ORION itself wrote)
    if not found:
        return "The model library is empty. Say 'make a 3D model of ...' to add one."
    return f"{len(found)} models: " + "; ".join(
        f"{m['name']} ({m.get('subject') or m.get('text')}, {m['material']})" for m in found[:20]) + "."


SELFTEST = [("list_3d_models", {})]
