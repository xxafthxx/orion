"""Regression checks for the Music Studio's desktop boundary and persistent queue."""
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from orion import music, music_package, music_rights, security
from orion.server import app


def main():
    with tempfile.TemporaryDirectory() as tmp, patch.object(music, "ROOT", Path(tmp)), \
            patch.object(music, "start"), patch.object(music, "discover", return_value=None), \
            patch.object(music, "resources", return_value={}):
        host = security.expected_host()
        client = TestClient(app, base_url=f"http://{host}", client=("127.0.0.1", 50000))
        assert client.get("/music-studio").status_code == 401
        assert client.get("/api/music").status_code == 401
        client.cookies.set(security.COOKIE_NAME, security.session_value())
        assert client.get("/music-studio").status_code == 200
        body = {"title": "Night Shift", "captions": ["Muted trumpet trio", "Vibraphone quartet"], "minutes": 6}
        origin = {"Origin": f"http://{host}"}
        assert client.post("/api/music/albums", json=body, headers={"Origin": "http://example.org"}).status_code == 403
        result = client.post("/api/music/albums", json=body, headers=origin)
        assert result.status_code == 200, result.text
        tracks = result.json()
        assert [row["seconds"] for row in tracks] == [180, 180]
        assert [row["sequence"] for row in music_package.ready(tracks[0]["album"])] == [1, 2]
        track_id = tracks[0]["id"]
        for command, state in [("pause", "paused"), ("resume", "queued"), ("cancel", "cancelled")]:
            result = client.post(f"/api/music/{track_id}", json={"command": command}, headers=origin)
            assert result.json()["state"] == state
            assert music.load(track_id)["state"] == state
        assert client.post(f"/api/music/packages/{tracks[0]['album']}", json={}, headers=origin).status_code == 422
        assert client.get(f"/api/music/{track_id}/audio").status_code == 404
        assert client.get("/api/music/dialogue/candidates").json() == []
        chosen = tracks[0]["album"]
        for row in tracks:
            music.checkpoint(row["id"], state="complete")
        conflict = {"review_candidate": True, "artwork_id": "a" * 32, "artwork_prompt": "Rain-lit window"}
        assert client.post(f"/api/music/packages/{chosen}", json=conflict, headers=origin).status_code == 422
        invalid_cue = {"review_candidate": True, "cues": [{"seconds": -1, "text": "Good evening."}]}
        assert client.post(f"/api/music/packages/{chosen}", json=invalid_cue, headers=origin).status_code == 422

        candidate = "a" * 24
        archive = music_rights.candidate_dir(candidate)
        archive.mkdir(parents=True)
        (archive / "candidate.json").write_text(json.dumps({"id": candidate, "status": "Insufficient evidence"}))
        (archive / "catalogue.json").write_text(json.dumps({"title": "Synthetic record"}))
        assert client.get(f"/api/music/dialogue/evidence/{candidate}").json()["title"] == "Synthetic record"
        decision = client.post(f"/api/music/dialogue/review/{candidate}", json={"status": "Approved by owner"},
                               headers=origin)
        assert decision.status_code == 422

        # Voices page and scenes: presets, validation, genres, ambience cues (no model runs here).
        from orion import music_director, music_release_media
        presets = client.get("/api/music/voices/presets").json()
        assert {"The Gentleman", "The Lady", "The Dame"} <= {row["name"] for row in presets}
        assert client.post("/api/music/voices/designs", json={"character": "The Lady", "variants": 9},
                           headers=origin).status_code == 422
        assert len(client.get("/api/music/scenes").json()["genres"]) == 3
        assert client.post("/api/music/scenes", json={"brief": "A secret at midnight"}, headers=origin).status_code == 422
        assert music_director.genre_of("make a lo-fi jazz hop playlist") == "lofi"
        from orion import music_casting, music_scene
        assert music_scene.named_characters("a detective and a lady at the station") == ["The Detective", "The Lady"]
        assert music_scene.named_characters("Make a music-channel playlist") == []
        cast = [{"id": "the-lady-1", "character": "The Lady", "status": "approved", "backend": "qwen_reference",
                 "direction": "x"}]
        made = lambda name: {"id": "the-detective-1", "character": name, "status": "approved",
                             "backend": "qwen_reference", "direction": "x"}
        with patch.object(music_casting, "production_cast", return_value=cast),                 patch.object(music_casting, "design", side_effect=made) as design:
            actors = music_scene.scene_cast("the detective questions the lady")
        assert design.call_args.args == ("The Detective",)
        assert [row["character"] for row in actors] == ["The Detective", "The Lady"]
        assert music_director.genre_of("bossa nova evening") == "lounge"
        # A small band, not an orchestra (7 Dec 2026): code writes the caption; off-style words never get in.
        caption = music_director.caption_for("noir", "muted trumpet", "slow jazz ballad",
                                             "cinematic, smoky, lush strings, building intensity, weary")
        assert "smoky" in caption and "weary" in caption and not music_director.OFF_STYLE.search(caption)
        answer = type("A", (), {"message": type("M", (), {"content": json.dumps({"concept": "c", "tracks": [
            {"title": "One", "lead": "violin section", "feel": "epic film score", "mood": "dark", "bpm": 300,
             "key": "C minor"}]})})()})()
        with patch.object(music_director.llm, "chat", return_value=answer):
            _, planned = music_director.plan("x", 3, count=1, genre="noir")
        assert planned[0]["lead"] in music_director.GENRES["noir"]["leads"] and planned[0]["bpm"] == 112
        assert planned[0]["feel"] in music_director.GENRES["noir"]["feels"] and "[Outro - fade out]" in planned[0]["lyrics"]
        assert not music_director.OFF_STYLE.search(planned[0]["caption"]) and planned[0]["time_signature"] == "4"
        assert music_release_media.Cue(0, "", "scene", ambience="rain", length=20).ambience == "rain"
        for bad in ({"ambience": "jungle", "length": 5}, {"ambience": "rain", "length": 900}):
            try:
                music_release_media.Cue(0, "", "scene", **bad)
                raise AssertionError("an invalid ambience was accepted")
            except ValueError:
                pass

        # Short forms (7 Dec 2026): a thought, a quick exchange, or a quote taken word for word from music_quotes.
        from orion import music_quotes
        assert music_scene.form_of("one person alone at the bar") == "thought"
        assert music_scene.form_of("a line from Wilde") == "quote"
        assert music_scene.form_of("x", ["thought", "thought"]) != "thought"
        ids = {"a": {"character": "The Lady"}, "b": {"character": "The Gentleman"}}
        quote = music_scene._lines({"quote": "woman-garden", "voices": ["a", "b"], "emotions": ["dry"]}, "quote", ids)
        assert [line["text"] for line in quote] == music_quotes.get("woman-garden")["lines"]
        assert music_quotes.credit("woman-garden") == "Oscar Wilde, A Woman of No Importance (1893)"
        assert all(year < 1931 for *_, year, _mood in music_quotes.QUOTES)
        rejected = [({"quote": "casablanca"}, "quote"),
                    ({"lines": [{"voice": "a", "text": "word " * 31}]}, "thought"),
                    ({"lines": [{"voice": "a", "text": "One."}, {"voice": "b", "text": "Two."}]}, "thought"),
                    ({"lines": [{"voice": "a", "text": "Alone here."}]}, "exchange"),
                    ({"lines": [{"voice": "a", "text": "word " * 13}, {"voice": "b", "text": "No."}]}, "exchange")]
        for scene, form in rejected:
            try:
                music_scene._lines(scene, form, ids)
                raise AssertionError(f"a wrong {form} was accepted: {scene}")
            except ValueError:
                pass
        assert music_scene._lines({"lines": [{"voice": "a", "text": "The 12:05 never stops here."}]}, "thought",
                                  ids)[0]["text"] == "The twelve-oh-five never stops here."
        assert client.post("/api/music/scenes", json={"brief": "Anything", "form": "opera"},
                           headers=origin).status_code == 422
        assert client.post("/api/music/scenes/abcdefabcdef/take", json={"engine": "nope"},
                           headers=origin).status_code in {404, 422}
        assert client.get("/api/music/scenes/abcdefabcdef/secrets.wav").status_code == 404
        with tempfile.TemporaryDirectory() as scratch, patch.object(music_scene, "root", return_value=Path(scratch)):
            music_scene.save({"id": "abcdefabcdef", "title": "T", "lines": [], "created": 0})
            assert client.post("/api/music/scenes/abcdefabcdef/take", json={"engine": "design"},
                               headers=origin).status_code == 422      # not recorded yet
            (Path(scratch) / "abcdefabcdef" / "take-design.wav").write_bytes(b"RIFF")
            chosen = client.post("/api/music/scenes/abcdefabcdef/take", json={"engine": "design"}, headers=origin)
            assert chosen.status_code == 200 and chosen.json()["engine"] == "design"
            assert music_scene.preferred_engine() == "design"
            assert client.get("/api/music/scenes").json()["scenes"][0]["takes"] == ["design"]

        # Library (7 Dec 2026): waveforms, releases, Trash with restore and delete forever, cancel and resume.
        import numpy as np
        import soundfile
        from orion import music_library, music_production
        made = music.enqueue("Wave Test", "Brushed drums", 30, album="ab" * 12, sequence=1)
        soundfile.write(str(music.job_dir(made["id"]) / "original.flac"),
                        np.sin(np.linspace(0, 2000, 48000 * 3)).astype("float32") * .5, 48000)
        music.checkpoint(made["id"], state="complete", analysis={"duration_seconds": 3.0})
        wave = client.get(f"/api/music/{made['id']}/peaks").json()
        assert round(wave["duration"]) == 3 and max(wave["peaks"]) == 1.0 and len(wave["peaks"]) >= 700
        listed = {row["id"]: row for row in client.get("/api/music/library").json()["releases"]}
        assert listed["ab" * 12]["tracks"][0]["title"] == "Wave Test"
        music.checkpoint(made["id"], state="generating")
        refused = client.post("/api/music/library/delete", json={"kind": "release", "id": "ab" * 12}, headers=origin)
        assert refused.status_code == 422, refused.text            # being made: cancel first
        music.checkpoint(made["id"], state="complete")
        entry = client.post("/api/music/library/delete", json={"kind": "release", "id": "ab" * 12},
                            headers=origin).json()
        assert not music.job_dir(made["id"]).exists() and "ab" * 12 not in {
            row["id"] for row in client.get("/api/music/library").json()["releases"]}
        assert [row["id"] for row in client.get("/api/music/trash").json()] == [entry["id"]]
        assert client.post(f"/api/music/trash/{entry['id']}/restore", headers=origin).status_code == 200
        assert (music.job_dir(made["id"]) / "original.flac").is_file() and not client.get("/api/music/trash").json()
        entry = client.post("/api/music/library/delete", json={"kind": "track", "id": made["id"]},
                            headers=origin).json()
        assert client.post(f"/api/music/trash/{entry['id']}/purge", headers=origin).status_code == 200
        assert not music.job_dir(made["id"]).exists() and not (music.ROOT / "trash" / entry["id"]).exists()
        assert client.post("/api/music/library/delete", json={"kind": "voice", "id": "first-voice"},
                           headers=origin).status_code in {404, 422}
        assert client.post("/api/music/trash/../restore", headers=origin).status_code in {404, 422}
        job = {"id": "cd" * 12, "state": "music", "attempts": {}, "created": 1, "plan": [1], "brief": "x"}
        music_production.put(job)
        with patch.object(music_production, "start"):
            cancelled = client.post(f"/api/music/productions/{'cd' * 12}/cancel", headers=origin).json()
            assert cancelled["state"] == "blocked" and cancelled["resume_stage"] == "music"
            music_production.put({**cancelled, "state": "music"})     # a stage still running cannot undo it
            assert json.loads(music_production.file("cd" * 12).read_text())["state"] == "blocked"
            assert client.post(f"/api/music/library/delete", json={"kind": "release", "id": "cd" * 12},
                               headers=origin).status_code == 200      # stopped playlists can be deleted
            restored = client.post(f"/api/music/trash/{client.get('/api/music/trash').json()[0]['id']}/restore",
                                   headers=origin)
            assert restored.status_code == 200
            assert client.post(f"/api/music/productions/{'cd' * 12}/resume", headers=origin).json()["state"] == "music"
            assert client.post("/api/music/library/delete", json={"kind": "release", "id": "cd" * 12},
                               headers=origin).status_code == 422      # running again: cancel first

        report = b"Video title,Views,Estimated revenue (USD)\nTotal,1000,7.50\nEdition A,1000,7.50\n"
        imported = client.post("/api/music/analytics/import?period=First%20week", content=report, headers=origin)
        assert imported.status_code == 200
        assert client.get("/api/music/analytics/latest").json() == imported.json()
        assert len(imported.json()["videos"]) == 1
        assert imported.json()["videos"][0]["estimated_rpm"] == 7.5

    # ACE-Step short of memory unloads the language model first (7 Dec 2026), and only when it is short.
    class Started(Exception):
        pass
    short, room = {"ram_available_mib": 20000, "gpu_free_mib": 1500}, {"ram_available_mib": 20000, "gpu_free_mib": 11000}
    for readings, unloaded, expected in (([short, room], 1, Started), ([short, short], 1, RuntimeError),
                                         ([room, room], 0, Started)):
        with patch.object(music, "discover", return_value=None), patch.object(music, "resources", side_effect=readings), \
                patch.object(music, "unload_ollama", return_value=1) as unload, \
                patch.object(music, "connect", side_effect=Started), patch.object(music, "load", return_value={}), \
                patch.object(music, "job_dir", return_value=Path("Z:/no-such-folder")):
            try:
                music.generate({"id": "abc", "params": {}})
            except expected:
                pass
            assert unload.call_count == unloaded, (readings, unload.call_count)

    # music.model changed while ORION's own engine runs the other model: it is recycled, then started again (14 Dec).
    running = {"port": 7860, "service": "ACE-Step Gradio API", "default_model": "acestep-v15-turbo"}
    for wanted, recycles in (("acestep-v15-xl-turbo", 1), ("acestep-v15-turbo", 0)):
        with patch.object(music, "discover", return_value=running), patch.object(music, "model", return_value=wanted), \
                patch.object(music, "recycle_owned_service", return_value=True) as recycle, \
                patch.object(music, "resources", return_value=room), \
                patch.object(music, "connect", side_effect=Started), patch.object(music, "client", side_effect=Started), \
                patch.object(music, "load", return_value={}), patch.object(music, "job_dir", return_value=Path("Z:/no")):
            try:
                music.generate({"id": "abc", "params": {}})
            except Started:
                pass
            assert recycle.call_count == recycles, (wanted, recycle.call_count)

    # ORION listens to each channel track and remakes one that drifts off the band (7 Dec 2026, "sound quality").
    from orion import music_listen
    on, off, good, bad = len(music_listen.ON_STYLE["noir"]), len(music_listen.OFF_STYLE), 2, 3
    jazz = [9.0] * on + [0.0] * off + [9.0] * good + [0.0] * bad
    rock = [0.0] * on + [0.0, 0.0, 0.0, 9.0, 0.0, 0.0] + [0.0] * good + [9.0] * bad
    clean = music_listen.score([jazz, jazz], "noir")
    assert clean["style"] > .99 and clean["quality"] > .99 and music_listen.passes(clean)
    patchy = music_listen.score([jazz, jazz, rock], "noir")          # one bad window is enough to fail
    assert patchy["style_worst"] < .01 and "rock band" in patchy["sounds_like"] and not music_listen.passes(patchy)
    # No treble floor by default (14 Dec 2026): the owner's approved album sits at -46 to -55 dB of 8-16 kHz.
    assert music_listen.passes({**clean, "treble_db": -50.0}) and "rock band" in music_listen.reason(patchy)
    floor = {"music.listen.gate": {"style": .6, "style_worst": .3, "quality": .5, "treble_db": -32}}
    with patch.object(music_listen.config, "get", lambda key, default=None: floor.get(key, default)):
        assert not music_listen.passes({**clean, "treble_db": -36.0})
        assert "dull" in music_listen.reason({**clean, "treble_db": -36.0})
        assert music_listen.passes({**clean, "treble_db": -24.0})
    with tempfile.TemporaryDirectory() as tmp, patch.object(music, "ROOT", Path(tmp)), patch.object(music, "start"):
        job = music.enqueue("Heard", "jazz", 30, genre="noir")
        folder = music.job_dir(job["id"])
        verdicts = iter([patchy, patchy, {**patchy, "style": .9}])   # never passes: the best attempt is kept
        def fake_listen(paths, genre):
            assert genre == "noir"
            return {str(paths[0]): next(verdicts)}
        with patch.object(music_listen, "listen", side_effect=fake_listen), \
                patch.object(music, "analyse", return_value={}):
            for attempt in (1, 2):
                (folder / "original.flac").write_bytes(b"take %d" % attempt)
                music.checkpoint(job["id"], remote={"port": 7860, "id": f"task-{attempt}"})   # the finished task
                seed = music.load(job["id"])["params"]["seed"]
                assert music.listen_gate(job["id"]) is True
                assert not (folder / "original.flac").exists() and (folder / f"rejected-{attempt}.flac").is_file()
                assert music.load(job["id"])["params"]["seed"] != seed and music.load(job["id"])["result"] is None
                assert music.load(job["id"])["remote"] is None   # else the remake fetches the same take again
            (folder / "original.flac").write_bytes(b"take 3")
            assert music.listen_gate(job["id"]) is False                 # out of remakes
            kept = music.load(job["id"])
            assert len(kept["attempts_heard"]) == 3 and kept["listen_note"].startswith("Best of 3")
            assert (folder / "original.flac").read_bytes() == b"take 3"   # the highest style score stays
        second = music.enqueue("Heard again", "jazz", 30, genre="noir")
        folder = music.job_dir(second["id"])
        verdicts = iter([{**patchy, "style": .9}, patchy, patchy])     # the first attempt was the best
        with patch.object(music_listen, "listen", side_effect=fake_listen),                 patch.object(music, "analyse", return_value={}):
            for attempt in (1, 2, 3):
                (folder / "original.flac").write_bytes(b"take %d" % attempt)
                music.listen_gate(second["id"])
            assert (folder / "original.flac").read_bytes() == b"take 1" and (folder / "rejected-3.flac").is_file()
        with patch.object(music_listen, "listen", return_value={}) as untouched:
            plain = music.enqueue("Plain", "a caption the owner typed", 30)
            assert music.listen_gate(plain["id"]) is False and not untouched.called   # no genre: not a channel track
    print("Music Studio boundary, album queue, controls, review gate, voices and scenes passed.")


if __name__ == "__main__":
    main()
