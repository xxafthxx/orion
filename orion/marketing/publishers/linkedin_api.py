"""LinkedIn through the official Posts API (text, one picture, or one video).

Brand profile:
    channels:
      linkedin:
        publisher: linkedin_api
        author: "urn:li:organization:12345678"     # a Company Page, or "urn:li:person:AbC123" for your own profile
        api_version: "202611"                       # optional; LinkedIn retires versions after about a year
Token: LINKEDIN_ACCESS_TOKEN in .env (scope w_organization_social for a page, w_member_social for a profile).
"""
from __future__ import annotations

import re
import time
from urllib.parse import quote

from .api_common import check, client, media_of, secret, step
from .base import Publisher, PublishError, PublishResult, compose_text

API = "https://api.linkedin.com/rest"
DEFAULT_VERSION = "202611"
CHUNK_PAUSE = 0.0
# LinkedIn's "little text format": these must be escaped or the post is rejected or mangled.
_RESERVED = re.compile(r"([\\|{}@\[\]()<>*_~])")
_BARE_HASH = re.compile(r"#(?![A-Za-z0-9_])")


def commentary(text: str) -> str:
    """Escape reserved characters; a '#' that starts a hashtag stays, any other '#' is escaped."""
    return _BARE_HASH.sub(r"\\#", _RESERVED.sub(r"\\\1", text))


class LinkedInApiPublisher(Publisher):
    name = "linkedin_api"
    poll_seconds = 5.0

    def publish(self, post: dict, channel_cfg: dict, dry_run: bool = False) -> PublishResult:
        author = str(channel_cfg.get("author") or "")
        if not re.fullmatch(r"urn:li:(organization|person):[\w-]+", author):
            raise PublishError("Set channels.linkedin.author in the brand profile to urn:li:organization:<id> "
                               "(Company Page) or urn:li:person:<id> (your profile).")
        headers = {"Authorization": f"Bearer {secret('LINKEDIN_ACCESS_TOKEN')}", "X-Restli-Protocol-Version": "2.0.0",
                   "Linkedin-Version": str(channel_cfg.get("api_version") or DEFAULT_VERSION)}
        text = commentary(compose_text(post))
        media, is_video = media_of(post)
        if dry_run:
            kind = "video" if is_video else "picture" if media else "text only"
            return PublishResult(ok=True, message=f"Dry run: LinkedIn post ready as {author} ({kind}, {len(text)} "
                                                  "characters). Nothing was sent.")
        with client() as http:
            body = {"author": author, "commentary": text, "visibility": "PUBLIC",
                    "distribution": {"feedDistribution": "MAIN_FEED", "targetEntities": [],
                                     "thirdPartyDistributionChannels": []},
                    "lifecycleState": "PUBLISHED", "isReshareDisabledByAuthor": False}
            if media and is_video:
                body["content"] = {"media": {"title": (post.get("topic") or "Video")[:100],
                                             "id": self._video(http, headers, post, author, media)}}
            elif media:
                body["content"] = {"media": {"altText": (post.get("topic") or "")[:120],
                                             "id": self._image(http, headers, post, author, media)}}
            step(post, "LinkedIn: publishing the post")
            r = check(http.post(f"{API}/posts", headers=headers, json=body), "Publishing to LinkedIn")
            urn = r.headers.get("x-restli-id", "")
        if not urn:
            raise PublishError("LinkedIn accepted the post but returned no id; check the page before retrying.")
        return PublishResult(ok=True, url=f"https://www.linkedin.com/feed/update/{urn}/", message="Posted to LinkedIn.")

    def _image(self, http, headers, post, author, media) -> str:
        step(post, "LinkedIn: uploading the picture")
        r = check(http.post(f"{API}/images?action=initializeUpload", headers=headers,
                            json={"initializeUploadRequest": {"owner": author}}), "Starting the picture upload")
        value = r.json()["value"]
        check(http.put(value["uploadUrl"], headers={"Authorization": headers["Authorization"]},
                       content=media.read_bytes()), "Uploading the picture")
        return value["image"]

    def _video(self, http, headers, post, author, media) -> str:
        size = media.stat().st_size
        step(post, f"LinkedIn: uploading the video ({size / 1_048_576:.1f} MB)")
        r = check(http.post(f"{API}/videos?action=initializeUpload", headers=headers,
                            json={"initializeUploadRequest": {"owner": author, "fileSizeBytes": size,
                                                              "uploadCaptions": False, "uploadThumbnail": False}}),
                  "Starting the video upload")
        value = r.json()["value"]
        parts = []
        with media.open("rb") as f:
            for part in value["uploadInstructions"]:
                f.seek(part["firstByte"])
                chunk = f.read(part["lastByte"] - part["firstByte"] + 1)
                up = check(http.put(part["uploadUrl"], headers={"Content-Type": "application/octet-stream"},
                                    content=chunk), "Uploading the video")
                parts.append(up.headers.get("etag", ""))
        check(http.post(f"{API}/videos?action=finalizeUpload", headers=headers,
                        json={"finalizeUploadRequest": {"video": value["video"], "uploadToken": value.get("uploadToken", ""),
                                                        "uploadedPartIds": parts}}), "Finishing the video upload")
        step(post, "LinkedIn: waiting for the video to be processed")
        for _ in range(60):                                    # up to about 5 minutes
            got = http.get(f"{API}/videos/{quote(value['video'], safe='')}", headers=headers)
            if got.status_code in (401, 403):                  # a write-only token cannot read status: post anyway
                break
            status = check(got, "Checking the video").json().get("status")
            if status == "AVAILABLE":
                break
            if status == "PROCESSING_FAILED":
                raise PublishError("LinkedIn could not process the video (wrong format or length?).")
            time.sleep(self.poll_seconds)
        else:
            raise PublishError("LinkedIn is still processing the video after 5 minutes; try the post again later.")
        return value["video"]
