"""Goals: ORION carries a many-step request through (plans, checks the plan against its real tools, does the steps,
has missing tools built, keeps a note) instead of stopping, and makes videos.

The sentences are the owner's from 29 Nov 2026, when "create the channel and do everything" ran an unrelated tool, was
answered "I have initiated the process" and nothing was made.

    .venv\\Scripts\\python.exe scripts\\test_goals.py
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from orion import brain as brain_module, config, control, execution, goals, store, video  # noqa: E402
from orion.tools import TOOLS, Ctx, load_all  # noqa: E402

sys.path.insert(0, str(ROOT / "scripts"))
import test_no_asking  # noqa: E402
from test_no_asking import reply  # noqa: E402

load_all()


class Routing(unittest.TestCase):
    def test_research_and_then_make_it_is_not_research_only(self):
        said = ("I told you already skip this research. You can use Codex to research on the faceless channel and "
                "everything and then just start making it happen like reasoned and you know.")
        self.assertFalse(execution.research_request(said))
        self.assertTrue(execution.research_request("Ask Codex to research faceless channels, research only."))

    def test_the_tools_are_registered_and_described_briefly(self):
        for name in ("pursue_goal", "goal_status", "make_video"):
            self.assertIn(name, TOOLS)
            self.assertLess(len(TOOLS[name].description), 480, name)
        self.assertTrue(TOOLS["pursue_goal"].background and TOOLS["make_video"].background)


class TurnGoals(test_no_asking.Turn):
    """The real turn loop with a scripted model (setup shared with test_no_asking)."""

    def test_create_the_channel_and_do_everything_becomes_a_goal(self):
        heard = self.turn("No, I want you to actually create the channel and do everything that we need to do from "
                          "your suggestion.", [
                              reply("I have initiated the process to set up the channel."),
                              reply("I will handle the necessary steps."),
                              {"tool": "pursue_goal"},
                              reply(calls=[("pursue_goal", {"goal": "create the channel and everything it needs"})]),
                              reply("It is under way; I will report each step.")])
        self.assertEqual([n for n, _ in self.ran], ["pursue_goal"])
        self.assertNotIn("initiated the process", heard)

    def test_when_the_model_cannot_name_a_tool_the_request_still_becomes_a_goal(self):
        # 29 Nov: "You could just start doing it" ended in "No action was started. My model did not produce a valid
        # tool request." Now the request is carried as a goal instead of dropped.
        self.turn("Oh, I don't think you need to research any further. You could just start doing it.", [
            reply("I am starting now."), reply("I have started."), "not json at all",
            reply("Started; I will report back.")])
        self.assertEqual([n for n, _ in self.ran], ["pursue_goal"])


class Plans(unittest.TestCase):
    def test_a_plan_is_checked_against_the_real_tools(self):
        steps = goals.check_steps([
            {"title": "Write the channel identity", "how": "write"},
            {"title": "Logo", "how": "tool", "tool": "generate_image", "args": {"prompt": "a logo"}},
            {"title": "Edit the episode", "how": "tool", "tool": "premiere_pro_edit", "args": {"clip": "a"}},
            {"title": "Approve the posts", "how": "tool", "tool": "marketing_approve_posts", "args": {}},
            {"title": "Sign in to YouTube and rename the channel", "how": "tool", "tool": "click_on_screen",
             "args": {"target": "Customise channel"}},
            {"title": "Make the video", "how": "tool", "tool": "make_video", "args": {"script": "{result:1}",
                                                                                    "bogus": 1}},
            {"title": "Choose the niche", "how": "owner"}, "not a step"])
        hows = [s["how"] for s in steps]
        self.assertEqual(hows, ["write", "tool", "build", "owner", "owner", "tool", "owner"])
        self.assertTrue(steps[0]["file"].endswith(".md"))
        self.assertIn("premiere_pro_edit", steps[2]["ability"])
        self.assertEqual(steps[5]["args"], {"script": "{result:1}"})          # the unknown argument is dropped

    def test_a_later_step_uses_an_earlier_result(self):
        goal = {"steps": [{"output": "C:/goals/x/script.json", "result": "Written"}]}
        self.assertEqual(goals.substitute({"script": "{result:1}", "n": 2}, goal),
                         {"script": "C:/goals/x/script.json", "n": 2})
        self.assertEqual(goals.output_of(json.dumps({"video": "a.mp4", "seconds": 3})), "a.mp4")


class Pursuit(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=config.DATA)
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        for obj, name, value in [(store, "DB_PATH", root / "test.db"), (config, "DATA", root), (config, "TEST", True),
                                 (goals, "ROOT", root / "goals")]:
            p = patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)
        store.init()
        self.ran = []
        work = root / "work"
        patches = [
            patch.object(goals, "folder", lambda g: (work / g["slug"]).mkdir(parents=True, exist_ok=True) or
                         work / g["slug"]),
            patch.object(goals, "run_tool", self.fake_tool),
            patch.object(goals, "write_document", lambda ctx, g, s: str(goals.folder(g) / s["file"])),
            patch.object(goals.hub, "emit", lambda *a, **k: None),
            patch.object(goals.hub, "feed_line", lambda *a, **k: None)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.plans = []
        p = patch.object(goals, "ask_planner", lambda ctx, goal, progress="": self.plans.pop(0))
        p.start()
        self.addCleanup(p.stop)

    def fake_tool(self, ctx, name, args):
        self.ran.append((name, args))
        if args.get("prompt") == "fails":
            return False, "generate_image failed: ComfyUI is not running"
        return True, json.dumps({"video": "D:/v/final.mp4"}) if name == "make_video" else "ok"

    def test_the_goal_is_carried_through_replanned_after_a_failure_and_noted(self):
        self.plans = [
            {"title": "Economics channel", "steps": [
                {"title": "Episode script", "how": "write", "file": "episode1.json"},
                {"title": "Channel art", "how": "tool", "tool": "generate_image", "args": {"prompt": "fails"}},
                {"title": "Rename the channel in YouTube Studio", "how": "owner", "why": "his account"}]},
            {"title": "x", "steps": [
                {"title": "Video", "how": "tool", "tool": "make_video", "args": {"script": "{result:1}"}}]}]
        goal = goals.start(Ctx("g-test"), "Create the faceless economics channel and do everything it needs.")
        self.assertEqual([n for n, _ in self.ran], ["generate_image", "make_video"])
        self.assertTrue(self.ran[1][1]["script"].endswith("episode1.json"))       # result of step 1 used
        self.assertEqual([s["status"] for s in goal["steps"]], ["done", "failed", "owner", "done"][:2] + ["done"])
        self.assertEqual(goal["status"], "partly done")
        note = Path(goal["note"]).read_text(encoding="utf-8")
        self.assertIn(f"orion_goal_id: {goal['id']}", note)
        self.assertIn("Economics channel", note)
        self.assertEqual(goals.find("economics")["id"], goal["id"])

    def test_waiting_on_him_is_said_and_a_build_hands_over_to_the_restart(self):
        self.plans = [{"title": "Shorts", "steps": [
            {"title": "Upload as private draft", "how": "build", "ability": "a tool that uploads"},
            {"title": "Publish it", "how": "owner"}]}]
        with patch.object(goals, "build", lambda ctx, g, s: "Source applied by Codex. Restart handoff begun."):
            goal = goals.start(Ctx("g-test2"), "Make shorts and put them up.")
        self.assertEqual(goal["status"], "building")
        self.assertEqual(goals.after_restart(), [goal["id"]])
        self.plans = [{"title": "Shorts", "steps": [{"title": "Short", "how": "tool", "tool": "make_video",
                                                     "args": {"script": "money", "shape": "short"}},
                                                    {"title": "Publish it", "how": "owner"}]}]
        goal = goals.resume(Ctx("g-test3"), goals.load(goal["id"]))
        self.assertEqual(goal["status"], "waiting on you")
        self.assertIn("make_video", [n for n, _ in self.ran])
        self.assertEqual(goals.after_restart(), [])

    def test_stopping_the_goal_keeps_it_for_later(self):
        self.plans = [{"title": "Stop me", "steps": [{"title": "A", "how": "tool", "tool": "flip_coin", "args": {}}]}]

        def stop(ctx, name, args):
            raise control.Cancelled("Cancellation requested.")
        with patch.object(goals, "run_tool", stop), self.assertRaises(control.Cancelled):
            goals.start(Ctx("g-test4"), "Flip coins forever.")
        g = goals.find("stop me")
        self.assertEqual((g["status"], g["steps"][0]["status"]), ("stopped", "todo"))


class Video(unittest.TestCase):
    SCRIPT = """## Episode 1 — The Box Got Smaller

**Thumbnail** — Two cereal boxes, one smaller, same price tag.

**0:00–0:25 · The switch**

*A cereal box on a grocery shelf.*

> The cereal you buy every week still costs five dollars. The old box held five hundred grams.

**0:25–1:05 · The receipt**

*Two clear containers side by side.*

> The box lost ten percent. That is an eleven percent price rise per gram.
"""

    def test_a_markdown_script_is_read_into_chapters_narration_and_pictures(self):
        title, thumb, scenes = video.parse_script(self.SCRIPT)
        self.assertEqual(title, "The Box Got Smaller")
        self.assertIn("cereal boxes", thumb)
        self.assertEqual([s["chapter"] for s in scenes], ["The switch", "The receipt"])
        self.assertTrue(scenes[0]["narration"].startswith("The cereal you buy"))
        self.assertIn("grocery shelf", scenes[0]["visual"])
        shots = video.shots_from(scenes)
        self.assertEqual([s.chapter for s in shots], ["The switch", "The receipt"])

    def test_pictures_are_never_asked_to_spell(self):
        # 29 Nov 2026: directions like these became pictures full of garbled prices fighting the captions.
        for direction in ("Pour both quantities into identical clear containers. Show $1.00 and $1.11 per 100 grams",
                          "Two nearly identical cereal boxes marked **500 g** and **450 g**, with a single **$5** "
                          "shelf tag beneath them.",
                          "Zoom in on the weight printed at the bottom."):
            prompt = video.without_lettering(direction)
            self.assertNotRegex(prompt, r"\d|\$|\bmarked\b|\btag\b|\bprinted\b", prompt)
        self.assertIn("cereal boxes", video.without_lettering("Two cereal boxes marked 500 g on a shelf."))

    def test_editing_notes_are_not_pictures_and_pictures_stay_on_the_subject(self):
        # 29 Nov 2026: a note in "visual" became a city skyline, and "two boxes side by side" a pasta box.
        anchor = video.subject_of("Two nearly identical generic cereal boxes marked 500 g and 450 g", "T")
        self.assertEqual(anchor, "generic cereal boxes")
        note = video.Shot("Words.", "Use the recorded narration to time captions. Keep the $5 price tag stationary.")
        noted = video.picture_prompt(note, 0, anchor)
        self.assertTrue(noted.startswith("wide establishing shot: generic cereal boxes,"), noted)
        self.assertIn("no lettering", noted)          # the subject added afterwards is drawn without print too
        boxes = video.picture_prompt(video.Shot("Words.", "Then show two boxes side by side."), 1, anchor)
        self.assertIn("generic cereal boxes", boxes)
        self.assertNotIn("Then show", boxes)

    def test_the_numbers_a_picture_wanted_are_typeset_on_screen(self):
        self.assertEqual(video.figures_in("Show $1.00 and $1.11 per 100 grams"),
                         ["$1.00 per 100 grams", "$1.11 per 100 grams"])
        self.assertEqual(video.figures_in("A quiet street at dawn."), [])
        line = video.figure_line(["$1.00 per 100 g", "500 g", "$1.11 per 100 g", "450 g"]).replace(" ", " ")
        self.assertEqual(line, "$1.00  →  $1.11 per 100 g   ·   500 g  →  450 g")
        data = {"title": "T", "scenes": [{"chapter": "A", "narration": "One. Two.", "visual": "a shelf",
                                          "figures": ["500 g → 450 g"]},
                                         {"chapter": "B", "narration": "Three.", "visual": "Show $5 and $5.56"}]}
        shots = video.shots_from(video.parse_script(json.dumps(data))[2])
        self.assertEqual([s.figures for s in shots], [["500 g → 450 g"], ["$5", "$5.56"]])
        _, _, scenes = video.parse_script("## T\n\n**A**\n\nFigures: 500 g → 450 g; $5\n\n> Words here.")
        self.assertEqual(scenes[0]["figures"], ["500 g → 450 g", "$5"])

    def test_json_scripts_and_chapters(self):
        data = {"title": "T", "scenes": [{"chapter": f"C{i}", "narration": "Words here.", "visual": "v"}
                                         for i in range(4)]}
        title, _, scenes = video.parse_script(json.dumps(data))
        self.assertEqual((title, len(scenes)), ("T", 4))
        shots = video.shots_from(scenes)
        for s in shots:
            s.seconds = 15.0
        marks = video.chapters(shots)
        self.assertEqual(marks[0], ("0:00", "C0"))
        self.assertEqual(len(marks), 4)

    def test_a_short_video_is_rendered_and_read_back(self):
        """Real Kokoro narration and real ffmpeg; pictures are cards so the GPU is not needed."""
        if not (config.ROOT / "data" / "models" / "kokoro-v1.0.onnx").exists():
            self.skipTest("Kokoro voice files are not on this PC")
        real = config.get
        with tempfile.TemporaryDirectory(dir=config.DATA) as tmp, \
                patch.object(video, "ROOT", Path(tmp)), \
                patch.object(video.config, "get", lambda k, d=None: False if k == "video.generate_pictures"
                             else real(k, d)):
            short = "## Short\n\n**Hook**\n\n> Prices did not rise. Boxes shrank.\n\n**Why**\n\n> It is quieter."
            made = video.produce(Ctx("v-test"), short, "Shrinkflation", "short")
            self.assertTrue(Path(made["video"]).is_file() and Path(made["thumbnail"]).is_file())
            self.assertGreater(made["seconds"], 3)
            self.assertAlmostEqual(made["seconds"], made["planned_seconds"], delta=1.0)


class Studio(unittest.TestCase):
    """The studio's script handling: whatever a writer sends, ORION can present it without breaking the render."""

    SCRIPT = {"title": "Why Your Cereal Box Shrank", "chapters": [
        {"title": "The switch", "beats": [
            {"say": "Your cereal still costs five dollars. But the box got smaller.", "pose": "Surprised!"},
            {"say": "Old box: five hundred grams. New box: four hundred and fifty.", "pose": "talk",
             "show": {"kind": "figure", "value": "450 g", "from": "500 g", "label": "same price"}},
            {"say": "Three checks.", "pose": "talk", "show": {"kind": "bullets", "title": "Check",
                                                             "items": ["Unit price", "Weight", "Servings"]}},
            {"say": "First, unit price.", "pose": "talk", "show": "next"},
            {"say": " ".join(["A very long beat that goes on."] * 12), "pose": "dance",
             "show": {"kind": "sparkles"}}]},
        {"title": "The money", "beats": [
            {"say": "Per hundred grams it rose.", "pose": "present",
             "show": {"kind": "bars", "items": [{"label": "Old", "value": "x"}]}}]}]}

    def test_any_script_is_made_renderable(self):
        from orion import studio
        t = studio.tidy(self.SCRIPT, "Everyday Econ Unpacked")
        beats = t["beats"]
        self.assertEqual(beats[0]["show"]["kind"], "intro")                    # the video opens on its title
        self.assertTrue(all(b["pose"] in studio.POSES for b in beats))         # "Surprised!" and "dance" mapped
        self.assertEqual(beats[0]["pose"], "surprised")
        self.assertEqual(beats[1]["pose"], "present")                          # an element appears: he presents it
        for i in range(2, len(beats)):                                         # never one pose three beats running
            self.assertFalse(beats[i]["pose"] == beats[i - 1]["pose"] == beats[i - 2]["pose"])
        self.assertTrue(all(len(b["say"].split()) <= 42 for b in beats))      # the long beat was split
        self.assertEqual(sum(1 for b in beats if b["say"].startswith("A very long")), 2)
        kinds = [b["show"]["kind"] if isinstance(b["show"], dict) else b["show"] for b in beats]
        self.assertNotIn("sparkles", kinds)                                    # an unknown element is dropped
        self.assertIn("statement", kinds)                                      # one bar is no chart: a statement
        self.assertEqual(t["thumbnail"]["words"][0], "WHY YOUR")

    def test_the_timeline_reveals_bullets_on_next_and_times_every_word(self):
        from orion import studio
        t = studio.tidy(self.SCRIPT, "C")
        for i, b in enumerate(t["beats"]):
            b["audio"], b["seconds"] = f"b{i:03d}.wav", 3.0
            b["words"] = [{"text": w, "at": 0.12 + 0.3 * k} for k, w in enumerate(b["say"].split())]
        p = studio.timeline(t, "job")
        self.assertEqual(p["total"], sum(b["dur"] for b in p["beats"]))
        self.assertEqual([c["title"] for c in p["chapters"]], ["The switch", "The money"])
        bullets = next(x for x in p["panels"] if x["el"]["kind"] == "bullets")
        self.assertEqual(len(bullets["reveal"]), 3)
        self.assertEqual(bullets["reveal"][1], 90 + 4)                         # item 2 on the "next" beat
        self.assertTrue(all(len(line["words"]) <= 7 for line in p["lines"]))
        self.assertTrue(all(b["audio"].startswith("jobs/job/") for b in p["beats"]))

    def test_numbers_are_never_cut_and_orion_keeps_moving(self):
        # 30 Nov 2026: "About $1.11 pe" and a bar "About $1.1"; and "present" on nearly every beat (5 poses in 55).
        from orion import studio
        self.assertEqual(studio._whole("About $1.11 per 100 g", 24), "About $1.11 per 100 g")
        self.assertEqual(studio._whole("About $1.11", 16), "About $1.11")
        beats = [{"say": f"Here is fact {k}.", "pose": "present",
                  "show": {"kind": "figure", "value": f"{k} g"}} for k in range(30)]
        studio.choose_poses(beats)
        poses = [b["pose"] for b in beats]
        self.assertGreaterEqual(len(set(poses)), 6)
        self.assertFalse(any(a in studio.PRESENTING and b in studio.PRESENTING for a, b in zip(poses, poses[1:])))
        self.assertFalse(any(len(set(poses[i:i + 3])) == 1 for i in range(len(poses) - 2)))
        asked = [{"say": "But is that really true?", "pose": "", "show": "same"}]
        studio.choose_poses(asked)
        self.assertEqual(asked[0]["pose"], "ask")

    def test_the_studios_own_script_file_is_rendered_as_it_is(self):
        from orion import studio
        tidied = studio.tidy(self.SCRIPT, "C")
        again = studio.tidy(json.loads(json.dumps(tidied)), "C")
        self.assertEqual([b["say"] for b in again["beats"]], [b["say"] for b in tidied["beats"]])
        self.assertEqual(studio.spoken_words(tidied), studio.spoken_words(again))

    def test_every_pose_has_its_picture(self):
        from orion import studio
        if (studio.STUDIO / "node_modules").is_dir():
            self.assertEqual(studio.available(), "")


if __name__ == "__main__":
    unittest.main(verbosity=1)
