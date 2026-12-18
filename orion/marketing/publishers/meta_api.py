"""Facebook Page and Instagram through Meta's official Graph API.

Brand profile:
    channels:
      facebook_page:
        publisher: facebook_api
        page_id: "1234567890"
        ai_label: true                        # Reels carry Facebook's "AI info" label
      instagram:
        publisher: instagram_api
        ig_user_id: "17841400000000000"       # the Instagram business account linked to the Page
Token: META_PAGE_TOKEN in .env (a long-lived Page access token; permissions pages_manage_posts,
pages_read_engagement, pages_show_list, plus instagram_basic and instagram_content_publish for Instagram).

Facebook: text/link posts, one picture, or a video (upright videos of 3-90 s go out as Reels).
Instagram: Reels only for now. Instagram's API takes pictures only from a public web address, and this app keeps its
media on this PC.

The token always travels in a header, never in a URL, so it cannot end up in data/agent.log.
"""
from __future__ import annotations

import time

from .api_common import check, client, media_of, secret, step
from .base import Publisher, PublishError, PublishResult, compose_text

DEFAULT_VERSION = "v27.0"


def _version(cfg: dict) -> str:
    return str(cfg.get("graph_version") or DEFAULT_VERSION)


def _dims(path) -> tuple[int, int, float]:
    """(width, height, seconds) of a video, or zeros when it cannot be read (then it goes out as a normal video)."""
    try:
        import imageio_ffmpeg
        frames = imageio_ffmpeg.read_frames(str(path))
        try:
            meta = next(frames)
        finally:
            frames.close()
        w, h = meta.get("size", (0, 0))
        return int(w), int(h), float(meta.get("duration") or 0)
    except Exception:  # noqa: BLE001
        return 0, 0, 0.0


def _upload(http, url: str, token: str, media, what: str) -> None:
    """Meta's upload host: the whole file in one request, as their guides show."""
    r = check(http.post(url, headers={"Authorization": f"OAuth {token}", "offset": "0",
                                      "file_size": str(media.stat().st_size)}, content=media.read_bytes()), what)
    if r.json().get("success") is False:
        raise PublishError(f"{what} was not accepted.")


class FacebookApiPublisher(Publisher):
    name = "facebook_api"
    poll_seconds = 5.0

    def publish(self, post: dict, channel_cfg: dict, dry_run: bool = False) -> PublishResult:
        page = str(channel_cfg.get("page_id") or "")
        if not page.isdigit():
            raise PublishError("Set channels.facebook_page.page_id (the Page's numeric id) in the brand profile.")
        token, version = secret("META_PAGE_TOKEN"), _version(channel_cfg)
        auth, base = {"Authorization": f"Bearer {token}"}, f"https://graph.facebook.com/{version}"
        media, is_video = media_of(post)
        text, note = compose_text(post), ""
        with client() as http:
            if dry_run:
                name = check(http.get(f"{base}/{page}", params={"fields": "name"}, headers=auth),
                             "Checking the Page token").json().get("name", "")
                kind = "video" if is_video else "picture" if media else "text"
                return PublishResult(ok=True, message=f"Dry run: token works for the Page '{name}'; the {kind} post is "
                                                      "ready. Nothing was sent.")
            if media and is_video:
                w, h, seconds = _dims(media)
                if w and h > w and 3 <= seconds <= 90:
                    video_id, note = self._reel(http, base, version, page, token, post, media, text,
                                                 ai_label=bool(channel_cfg.get("ai_label")))
                    url = f"https://www.facebook.com/reel/{video_id}"
                else:
                    step(post, "Facebook: uploading the video and publishing")
                    with media.open("rb") as f:
                        r = check(http.post(f"https://graph-video.facebook.com/{version}/{page}/videos", headers=auth,
                                            data={"description": text, "title": (post.get("topic") or "")[:100]},
                                            files={"source": (media.name, f, "video/mp4")}),
                                  "Publishing the video to Facebook")
                    url = f"https://www.facebook.com/{r.json().get('id', '')}"
            elif media:
                step(post, "Facebook: uploading the picture and publishing")
                with media.open("rb") as f:
                    r = check(http.post(f"{base}/{page}/photos", headers=auth, data={"caption": text},
                                        files={"source": (media.name, f)}), "Publishing the picture to Facebook")
                url = f"https://www.facebook.com/{r.json().get('post_id') or r.json().get('id', '')}"
            else:
                step(post, "Facebook: publishing the post")
                data = {"message": "\n\n".join(p for p in (post["text"].strip(), (post.get("hashtags") or "").strip()) if p)}
                if post.get("link"):
                    data["link"] = post["link"]
                r = check(http.post(f"{base}/{page}/feed", headers=auth, data=data), "Publishing to Facebook")
                url = f"https://www.facebook.com/{r.json().get('id', '')}"
        if url.rstrip("/").endswith(("facebook.com", "reel")):
            raise PublishError("Facebook accepted the post but returned no id; check the Page before retrying.")
        return PublishResult(ok=True, url=url, message="Posted to the Facebook Page." + note)

    def _reel(self, http, base, version, page, token, post, media, text, ai_label=False) -> tuple[str, str]:
        auth = {"Authorization": f"Bearer {token}"}
        step(post, "Facebook: starting the Reel upload")
        start = check(http.post(f"{base}/{page}/video_reels", headers=auth, data={"upload_phase": "start"}),
                      "Starting the Reel").json()
        video_id = str(start["video_id"])
        step(post, f"Facebook: uploading the Reel ({media.stat().st_size / 1_048_576:.1f} MB)")
        _upload(http, start.get("upload_url") or f"https://rupload.facebook.com/video-upload/{version}/{video_id}",
                token, media, "Uploading the Reel")
        step(post, "Facebook: publishing the Reel")
        check(http.post(f"{base}/{page}/video_reels", headers=auth,
                        data={"upload_phase": "finish", "video_id": video_id, "video_state": "PUBLISHED",
                              "description": text, **({"is_ai_generated": "true"} if ai_label else {})}),
              "Publishing the Reel")
        step(post, "Facebook: waiting for the Reel to be processed")
        for _ in range(60):
            status = check(http.get(f"{base}/{video_id}", params={"fields": "status"}, headers=auth),
                           "Checking the Reel").json().get("status") or {}
            processing = status.get("processing_phase") or {}
            if (status.get("publishing_phase") or {}).get("publish_status") == "published" or status.get("video_status") == "ready":
                return video_id, ""
            if status.get("video_status") in ("error", "upload_failed") or processing.get("status") == "error":
                raise PublishError(f"Facebook could not process the Reel: {processing.get('error') or status.get('video_status')}")
            time.sleep(self.poll_seconds)
        # Facebook took the publish request; failing here would invite a second copy on retry.
        return video_id, " Facebook accepted the Reel and was still processing it after 5 minutes; check the Page."


class InstagramApiPublisher(Publisher):
    name = "instagram_api"
    poll_seconds = 10.0

    def publish(self, post: dict, channel_cfg: dict, dry_run: bool = False) -> PublishResult:
        ig = str(channel_cfg.get("ig_user_id") or "")
        if not ig.isdigit():
            raise PublishError("Set channels.instagram.ig_user_id (the Instagram business account id) in the brand profile.")
        token, version = secret("META_PAGE_TOKEN"), _version(channel_cfg)
        auth, base = {"Authorization": f"Bearer {token}"}, f"https://graph.facebook.com/{version}"
        media, is_video = media_of(post)
        if not media or not is_video:
            raise PublishError("Instagram posts from this app must be Reels: Instagram's API only takes pictures from "
                               "a public web address. Give this post a video, or post the picture by hand.")
        caption = "\n\n".join(p for p in (post["text"].strip(), (post.get("hashtags") or "").strip()) if p)
        with client() as http:
            if dry_run:
                name = check(http.get(f"{base}/{ig}", params={"fields": "username"}, headers=auth),
                             "Checking the Instagram token").json().get("username", "")
                return PublishResult(ok=True, message=f"Dry run: token works for @{name}; the Reel is ready. Nothing was sent.")
            step(post, "Instagram: preparing the Reel")
            box = check(http.post(f"{base}/{ig}/media", headers=auth,
                                  data={"media_type": "REELS", "upload_type": "resumable", "caption": caption}),
                        "Preparing the Reel").json()
            step(post, f"Instagram: uploading the Reel ({media.stat().st_size / 1_048_576:.1f} MB)")
            _upload(http, box.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{version}/{box['id']}",
                    token, media, "Uploading the Reel")
            step(post, "Instagram: waiting for the Reel to be processed")
            for _ in range(30):                                # Meta suggests polling for about 5 minutes
                code = check(http.get(f"{base}/{box['id']}", params={"fields": "status_code"}, headers=auth),
                             "Checking the Reel").json().get("status_code")
                if code == "FINISHED":
                    break
                if code in ("ERROR", "EXPIRED"):
                    raise PublishError(f"Instagram could not process the Reel ({code}).")
                time.sleep(self.poll_seconds)
            else:
                raise PublishError("Instagram is still processing the Reel after 5 minutes; try the post again later.")
            step(post, "Instagram: publishing the Reel")
            media_id = check(http.post(f"{base}/{ig}/media_publish", headers=auth, data={"creation_id": box["id"]}),
                             "Publishing the Reel").json().get("id", "")
            link = ""
            if media_id:
                got = http.get(f"{base}/{media_id}", params={"fields": "permalink"}, headers=auth)
                link = got.json().get("permalink", "") if got.status_code < 400 else ""
        if not media_id:
            raise PublishError("Instagram accepted the Reel but returned no id; check the account before retrying.")
        return PublishResult(ok=True, url=link, message="Posted the Reel to Instagram.")
