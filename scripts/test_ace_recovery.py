import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import Mock, patch

import psutil


from orion import music, music_production


class Finished(Exception):
    pass


with tempfile.TemporaryDirectory() as work, patch.object(music, "ROOT", Path(work)), patch.object(music, "start"):
    album = "f" * 24
    tracks = [music.enqueue(f"Track {i}", f"Original instrumental {i}", 300, album=album, sequence=i)
              for i in range(1, 13)]
    for row in tracks[:11]:
        (music.job_dir(row["id"]) / "original.flac").write_bytes(row["id"].encode())
        music.checkpoint(row["id"], state="complete", remote={"id": row["id"], "port": 7860})
    last = tracks[-1]["id"]
    legacy = music.enqueue("Historical", "Uncertain submission", 300)
    music.checkpoint(legacy["id"], state="interrupted", submitting=True)
    import os
    old = time.time() - 600
    os.utime(music.job_dir(legacy["id"]) / "track.json", (old, old))
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        identity = Path(work) / "ace-step-owner.json"
        started = psutil.Process(child.pid).create_time()
        identity.write_text(json.dumps({"pid": child.pid, "created": started - 100}))
        assert not music.recycle_owned_service()
        identity.write_text(json.dumps({"pid": child.pid, "created": started}))
        music.checkpoint(last, submitting=True)
        assert not music.recycle_owned_service()
        assert child.poll() is None
        music.checkpoint(last, submitting=False)
        assert music.recycle_owned_service()
        child.wait(timeout=10)
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=10)

    before = [(music.job_dir(row["id"]) / "track.json").read_bytes() for row in tracks[:11]]
    backend = {"port": 7860, "service": "ACE-Step"}
    calls = []

    def request(conn, method, url, **kwargs):
        calls.append(url)
        if url == "/release_task":
            return {"task_id": "final-track"}
        assert kwargs["json"]["task_id_list"] == ["final-track"]
        return [{"status": 1, "result": [{"file": "final.flac"}]}]

    with patch.object(music, "WAKE", Mock()), patch.object(music, "discover", return_value=backend), \
            patch.object(music, "recycle_owned_service", return_value=False), \
            patch.object(music, "resources", return_value={"ram_available_mib": 1000, "gpu_free_mib": None}):
        music.WAKE.wait.side_effect = Finished
        try:
            music.loop()
        except Finished:
            pass
        deferred = music.load(last)
        assert deferred["state"] == "queued" and deferred["retry_after"] > time.time()
        assert not deferred.get("remote") and not deferred.get("submitting")
    music.checkpoint(last, retry_after=0)
    with patch.object(music, "WAKE", Mock()), patch.object(music, "discover", side_effect=[backend]), \
            patch.object(music, "recycle_owned_service", return_value=True) as recycle, \
            patch.object(music, "resources", side_effect=[
                {"ram_available_mib": 1000, "gpu_free_mib": 8000},
                {"ram_available_mib": 5000, "gpu_free_mib": 8000}]), \
            patch.object(music, "connect", return_value=backend) as connect, patch.object(music, "client"), \
            patch.object(music, "request", side_effect=request), patch.object(music, "fetch", return_value="hash"), \
            patch.object(music, "analyse", return_value={"duration_seconds": 300, "flags": []}):
        music.WAKE.wait.side_effect = Finished
        try:
            music.loop()
        except Finished:
            pass
        recycle.assert_called_once()
        connect.assert_called_once()
    assert calls == ["/release_task", "/query_result"]
    assert music.load(last)["state"] == "complete"
    assert before == [(music.job_dir(row["id"]) / "track.json").read_bytes() for row in tracks[:11]]
    assert [(music.job_dir(row["id"]) / "original.flac").read_bytes() for row in tracks[:11]] == [
        row["id"].encode() for row in tracks[:11]]
    job = {"id": album, "state": "music", "seconds": 3600, "count": 12, "plan": tracks, "attempts": {}}
    music_production.advance(job)
    assert job["state"] == "artwork" and job["attempts"] == {}
print("Verified persisted ownership, in-flight protection, RAM deferral, and 12-track checkpoint continuation.")
