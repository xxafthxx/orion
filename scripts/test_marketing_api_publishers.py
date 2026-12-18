"""Official-API publishers against faked LinkedIn and Meta servers: the calls they make, in order, and their failures."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from orion.marketing.publishers import PublishError, api_common, get_publisher, linkedin_api, meta_api

TOKEN = "secret-token-value"
POST = {"id": 5, "text": "Check your (mobile) buttons.", "hashtags": "#ux #web_design", "topic": "Tap targets",
        "link": "https://dimov.co.uk/siteaudit/?utm_source=x", "image_path": ""}


class Fake:
    """Records every request and answers from a list of (method, url part, response) rules."""

    def __init__(self, rules):
        self.rules, self.calls = rules, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        for method, part, response in self.rules:
            if request.method == method and part in str(request.url):
                return response(request) if callable(response) else response
        return httpx.Response(404, json={"message": f"unexpected {request.method} {request.url}"})

    def seen(self):
        return [f"{r.method} {r.url.host}{r.url.path}" + (f"?{r.url.query.decode()}" if r.url.query else "") for r in self.calls]


class ApiPublisherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.steps = []
        self.env = patch.dict(os.environ, {"LINKEDIN_ACCESS_TOKEN": TOKEN, "META_PAGE_TOKEN": TOKEN})
        self.log = patch.object(api_common.db, "log", side_effect=lambda post_id, level, text: self.steps.append(text))
        self.env.start()
        self.log.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.log.stop)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(setattr, api_common, "TRANSPORT", None)

    def media(self, name: str, size: int = 10) -> str:
        f = Path(self.tmp.name) / name
        f.write_bytes(b"x" * size)
        return str(f)

    def run_with(self, publisher: str, cfg: dict, rules, post=None, **kw):
        fake = Fake(rules)
        api_common.TRANSPORT = httpx.MockTransport(fake)
        pub = get_publisher(publisher)
        pub.poll_seconds = 0
        return pub.publish(post or POST, cfg, **kw), fake

    def assert_token_stays_in_headers(self, fake):
        for r in fake.calls:
            self.assertNotIn(TOKEN, str(r.url), "a token in a URL would be written to the log file")

    # ---- LinkedIn -------------------------------------------------------------------------------------------------
    LI = {"author": "urn:li:organization:123"}

    def test_linkedin_text_post(self):
        res, fake = self.run_with("linkedin_api", self.LI, [
            ("POST", "/rest/posts", httpx.Response(201, headers={"x-restli-id": "urn:li:share:999"}))])
        self.assertEqual(res.url, "https://www.linkedin.com/feed/update/urn:li:share:999/")
        r = fake.calls[0]
        self.assertEqual((r.headers["authorization"], r.headers["linkedin-version"], r.headers["x-restli-protocol-version"]),
                         (f"Bearer {TOKEN}", "202611", "2.0.0"))
        body = json.loads(r.content)
        self.assertEqual((body["author"], body["visibility"], body["lifecycleState"]), ("urn:li:organization:123", "PUBLIC", "PUBLISHED"))
        self.assertEqual(body["commentary"], "Check your \\(mobile\\) buttons.\n\nhttps://dimov.co.uk/siteaudit/?utm\\_source=x"
                                             "\n\n#ux #web\\_design")
        self.assertNotIn("content", body)
        self.assertEqual(self.steps, ["LinkedIn: publishing the post"])

    def test_linkedin_picture_and_video(self):
        init = httpx.Response(200, json={"value": {"uploadUrl": "https://up.example/img", "image": "urn:li:image:A1"}})
        res, fake = self.run_with("linkedin_api", self.LI, [
            ("POST", "/rest/images?action=initializeUpload", init), ("PUT", "up.example/img", httpx.Response(201)),
            ("POST", "/rest/posts", httpx.Response(201, headers={"x-restli-id": "urn:li:ugcPost:7"}))],
            post={**POST, "image_path": self.media("card.png")})
        self.assertEqual(json.loads(fake.calls[-1].content)["content"], {"media": {"altText": "Tap targets", "id": "urn:li:image:A1"}})
        self.assertEqual(fake.calls[1].content, b"x" * 10)

        vinit = httpx.Response(200, json={"value": {"video": "urn:li:video:V9", "uploadToken": "tok", "uploadInstructions": [
            {"uploadUrl": "https://up.example/p1", "firstByte": 0, "lastByte": 5},
            {"uploadUrl": "https://up.example/p2", "firstByte": 6, "lastByte": 9}]}})
        res, fake = self.run_with("linkedin_api", {**self.LI, "api_version": "202701"}, [
            ("POST", "/rest/videos?action=initializeUpload", vinit),
            ("PUT", "up.example/p1", httpx.Response(200, headers={"etag": "e1"})),
            ("PUT", "up.example/p2", httpx.Response(200, headers={"etag": "e2"})),
            ("POST", "/rest/videos?action=finalizeUpload", httpx.Response(200)),
            ("GET", "/rest/videos/urn%3Ali%3Avideo%3AV9", httpx.Response(200, json={"status": "AVAILABLE"})),
            ("POST", "/rest/posts", httpx.Response(201, headers={"x-restli-id": "urn:li:ugcPost:8"}))],
            post={**POST, "image_path": self.media("reel.mp4")})
        self.assertEqual([len(c.content) for c in fake.calls[1:3]], [6, 4])
        self.assertEqual(json.loads(fake.calls[3].content)["finalizeUploadRequest"],
                         {"video": "urn:li:video:V9", "uploadToken": "tok", "uploadedPartIds": ["e1", "e2"]})
        self.assertEqual(json.loads(fake.calls[-1].content)["content"]["media"]["id"], "urn:li:video:V9")
        self.assertEqual(fake.calls[0].headers["linkedin-version"], "202701")
        self.assertEqual(res.url, "https://www.linkedin.com/feed/update/urn:li:ugcPost:8/")

    def test_linkedin_failures(self):
        with self.assertRaisesRegex(PublishError, "author"):
            self.run_with("linkedin_api", {"author": ""}, [])
        with self.assertRaises(PublishError) as ctx:
            self.run_with("linkedin_api", self.LI, [("POST", "/rest/posts", httpx.Response(
                403, json={"message": "Not enough permissions", "serviceErrorCode": 100, "status": 403}))])
        self.assertIn("Not enough permissions", str(ctx.exception))
        self.assertIn("permission", str(ctx.exception))
        self.assertNotIn(TOKEN, str(ctx.exception))
        with self.assertRaisesRegex(PublishError, "media file is missing"):
            self.run_with("linkedin_api", self.LI, [], post={**POST, "image_path": str(Path(self.tmp.name) / "gone.png")})
        with patch.dict(os.environ, {"LINKEDIN_ACCESS_TOKEN": ""}), patch.object(api_common, "ROOT", Path(self.tmp.name)):
            with self.assertRaisesRegex(PublishError, "LINKEDIN_ACCESS_TOKEN is not set"):
                self.run_with("linkedin_api", self.LI, [])
        res, fake = self.run_with("linkedin_api", self.LI, [], dry_run=True)
        self.assertEqual(fake.calls, [], "a dry run sends nothing")
        self.assertIn("Nothing was sent", res.message)

    def test_token_from_env_file(self):
        (Path(self.tmp.name) / ".env").write_text("# note\nOTHER=1\nMY_TOKEN = 'abc'\n", encoding="utf-8")
        with patch.object(api_common, "ROOT", Path(self.tmp.name)):
            self.assertEqual(api_common.secret("MY_TOKEN"), "abc")

    # ---- Facebook -------------------------------------------------------------------------------------------------
    FB = {"page_id": "4242"}

    def test_facebook_text_picture_and_dry_run(self):
        res, fake = self.run_with("facebook_api", self.FB, [("POST", "/v27.0/4242/feed", httpx.Response(200, json={"id": "4242_77"}))])
        self.assertEqual(res.url, "https://www.facebook.com/4242_77")
        sent = dict(httpx.QueryParams(fake.calls[0].content.decode()))
        self.assertEqual(sent, {"message": "Check your (mobile) buttons.\n\n#ux #web_design", "link": POST["link"]})
        self.assertEqual(fake.calls[0].headers["authorization"], f"Bearer {TOKEN}")
        self.assert_token_stays_in_headers(fake)

        res, fake = self.run_with("facebook_api", {**self.FB, "graph_version": "v28.0"}, [
            ("POST", "/v28.0/4242/photos", httpx.Response(200, json={"id": "1", "post_id": "4242_78"}))],
            post={**POST, "image_path": self.media("card.png")})
        self.assertEqual(res.url, "https://www.facebook.com/4242_78")
        self.assertIn(b'name="source"; filename="card.png"', fake.calls[0].content)
        self.assertIn(b'name="caption"', fake.calls[0].content)

        res, fake = self.run_with("facebook_api", self.FB, [("GET", "/v27.0/4242", httpx.Response(200, json={"name": "Dimov Site Audit"}))], dry_run=True)
        self.assertIn("Dimov Site Audit", res.message)
        self.assertEqual([c.method for c in fake.calls], ["GET"])
        self.assert_token_stays_in_headers(fake)
        with self.assertRaisesRegex(PublishError, "page_id"):
            self.run_with("facebook_api", {}, [])

    def test_facebook_reel(self):
        polls = iter([{"status": {"video_status": "processing"}}, {"status": {"publishing_phase": {"publish_status": "published"}}}])

        def reels(request):
            sent = dict(httpx.QueryParams(request.content.decode()))
            return httpx.Response(200, json={"video_id": "900", "upload_url": "https://rupload.facebook.com/video-upload/v27.0/900"}
                                  if sent["upload_phase"] == "start" else {"success": True})
        with patch.object(meta_api, "_dims", return_value=(1080, 1920, 10.0)):
            res, fake = self.run_with("facebook_api", self.FB, [
                ("POST", "/4242/video_reels", reels),
                ("POST", "rupload.facebook.com/video-upload/v27.0/900", httpx.Response(200, json={"success": True})),
                ("GET", "/v27.0/900", lambda r: httpx.Response(200, json=next(polls)))],
                post={**POST, "image_path": self.media("reel.mp4", 64)})
        self.assertEqual(res.url, "https://www.facebook.com/reel/900")
        up = fake.calls[1]
        self.assertEqual((up.headers["authorization"], up.headers["offset"], up.headers["file_size"], len(up.content)),
                         (f"OAuth {TOKEN}", "0", "64", 64))
        finish = dict(httpx.QueryParams(fake.calls[2].content.decode()))
        self.assertEqual((finish["upload_phase"], finish["video_id"], finish["video_state"]), ("finish", "900", "PUBLISHED"))
        self.assertNotIn("is_ai_generated", finish, "no AI label unless the channel asks for it")
        self.assertIn("#ux", finish["description"])
        self.assertEqual(len(fake.calls), 5)
        self.assert_token_stays_in_headers(fake)
        self.assertEqual(self.steps[0], "Facebook: starting the Reel upload")
        polls2 = iter([{"status": {"video_status": "ready"}}])
        with patch.object(meta_api, "_dims", return_value=(1080, 1920, 10.0)):
            _, fake = self.run_with("facebook_api", {**self.FB, "ai_label": True}, [
                ("POST", "/4242/video_reels", reels),
                ("POST", "rupload.facebook.com/video-upload/v27.0/900", httpx.Response(200, json={"success": True})),
                ("GET", "/v27.0/900", lambda r: httpx.Response(200, json=next(polls2)))],
                post={**POST, "image_path": self.media("reel.mp4", 64)})
        self.assertEqual(dict(httpx.QueryParams(fake.calls[2].content.decode()))["is_ai_generated"], "true")
        self.assertEqual(len(self.steps), 8)

    def test_facebook_landscape_video_and_error(self):
        with patch.object(meta_api, "_dims", return_value=(1920, 1080, 30.0)):
            res, fake = self.run_with("facebook_api", self.FB, [
                ("POST", "graph-video.facebook.com/v27.0/4242/videos", httpx.Response(200, json={"id": "555"}))],
                post={**POST, "image_path": self.media("wide.mp4")})
        self.assertEqual(res.url, "https://www.facebook.com/555")
        with self.assertRaises(PublishError) as ctx:
            self.run_with("facebook_api", self.FB, [("POST", "/4242/feed", httpx.Response(400, json={"error": {
                "message": "Error validating access token: Session has expired", "code": 190}}))])
        self.assertIn("Session has expired", str(ctx.exception))
        self.assertIn("expired", str(ctx.exception))
        self.assertNotIn(TOKEN, str(ctx.exception))

    # ---- Instagram ------------------------------------------------------------------------------------------------
    def test_instagram_reel_and_picture_refusal(self):
        with self.assertRaisesRegex(PublishError, "must be Reels"):
            self.run_with("instagram_api", {"ig_user_id": "1784"}, [], post={**POST, "image_path": self.media("card.png")})
        codes = iter(["IN_PROGRESS", "FINISHED"])
        res, fake = self.run_with("instagram_api", {"ig_user_id": "1784"}, [
            ("POST", "/v27.0/1784/media_publish", httpx.Response(200, json={"id": "MEDIA1"})),
            ("POST", "/v27.0/1784/media", httpx.Response(200, json={"id": "BOX1", "uri": "https://rupload.facebook.com/ig-api-upload/v27.0/BOX1"})),
            ("POST", "rupload.facebook.com/ig-api-upload/v27.0/BOX1", httpx.Response(200, json={"success": True})),
            ("GET", "/v27.0/BOX1", lambda r: httpx.Response(200, json={"status_code": next(codes)})),
            ("GET", "/v27.0/MEDIA1", httpx.Response(200, json={"permalink": "https://www.instagram.com/reel/abc/"}))],
            post={**POST, "image_path": self.media("reel.mp4", 32)})
        self.assertEqual(res.url, "https://www.instagram.com/reel/abc/")
        box = dict(httpx.QueryParams(fake.calls[0].content.decode()))
        self.assertEqual((box["media_type"], box["upload_type"]), ("REELS", "resumable"))
        self.assertNotIn("dimov.co.uk", box["caption"], "links are not clickable in captions")
        self.assertEqual(dict(httpx.QueryParams(fake.calls[4].content.decode())), {"creation_id": "BOX1"})
        self.assert_token_stays_in_headers(fake)
        with self.assertRaisesRegex(PublishError, "ERROR"):
            self.run_with("instagram_api", {"ig_user_id": "1784"}, [
                ("POST", "/v27.0/1784/media", httpx.Response(200, json={"id": "BOX2"})),
                ("POST", "rupload.facebook.com/ig-api-upload/v27.0/BOX2", httpx.Response(200, json={"success": True})),
                ("GET", "/v27.0/BOX2", httpx.Response(200, json={"status_code": "ERROR"}))],
                post={**POST, "image_path": self.media("reel.mp4", 32)})


if __name__ == "__main__":
    unittest.main()
