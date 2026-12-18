"""Start ACE-Step's Gradio app with ORION's generation defaults. Run with ACE-Step's Python, cwd = its install.

The Gradio API route builds `GenerationParams` without `shift`, `infer_method` or `use_cot_caption`, so every
request ran at shift 1.0 (the turbo model's own UI uses 3.0) and let the 5 Hz planning model rewrite ORION's caption
(7 Dec 2026, the owner: "still not right", the sound quality). Nothing inside ACE-Step is edited: this wraps the
class before the app starts, and a value a request does send still wins."""
import os
import runpy
import sys

sys.path[0] = os.getcwd()  # ACE-Step's own packages, never ORION's modules beside this file

import acestep.inference as inference  # noqa: E402

DEFAULTS = {"shift": float(os.environ.get("ORION_ACE_SHIFT", "3")),
            "infer_method": os.environ.get("ORION_ACE_INFER_METHOD", "ode"),
            "use_cot_caption": os.environ.get("ORION_ACE_COT_CAPTION", "0") == "1"}
Base = inference.GenerationParams


class GenerationParams(Base):
    def __init__(self, *args, **kwargs):
        for key, value in DEFAULTS.items():
            kwargs.setdefault(key, value)
        super().__init__(*args, **kwargs)


GenerationParams.__qualname__ = Base.__qualname__
GenerationParams.__module__ = Base.__module__
inference.GenerationParams = GenerationParams

arguments = sys.argv[1:]
if "ORION_MUSIC_CHILD_API_KEY" in os.environ:
    # Keep the optional credential out of the system-visible process arguments.
    arguments += ["--api-key", os.environ.pop("ORION_MUSIC_CHILD_API_KEY")]
sys.argv = ["acestep.acestep_v15_pipeline", *arguments]
runpy.run_module("acestep.acestep_v15_pipeline", run_name="__main__", alter_sys=True)
