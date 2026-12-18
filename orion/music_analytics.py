"""Read-only local snapshots imported from YouTube Studio content reports."""
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
import re

from . import music

MAX_BYTES = 2 * 1024 * 1024
METRICS = {
    "views": "views",
    "impressions": "impressions",
    "impressions click-through rate (%)": "ctr_percent",
    "watch time (hours)": "watch_hours",
    "subscribers": "net_subscribers",
    "average view duration": "average_view_duration",
}


def root():
    return music.ROOT / "analytics"


def numeric(text):
    text = text.strip().replace(",", "").rstrip("%")
    if not text or text in {"—", "-"}:
        return None
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"Unrecognized number in analytics export: {text[:30]}") from exc
    if not value.is_finite() or abs(value) > 10**16:
        raise ValueError("An analytics value is outside the supported numeric range.")
    return float(value)


def snapshot(raw, period):
    period = " ".join(period.split())
    if not period or len(period) > 100:
        raise ValueError("Name the reporting period exactly as selected in YouTube Studio.")
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError("Upload an English YouTube Studio content CSV up to 2 MB.")
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
    headers = {title.strip().casefold(): title for title in reader.fieldnames or []}
    title_header = headers.get("video title")
    if not title_header or "views" not in headers:
        raise ValueError("Export a content report with the Video title and Views columns.")
    identity_header = headers.get("content") or headers.get("video id")
    revenue_columns = [(name, title) for name, title in headers.items()
                       if re.fullmatch(r"estimated revenue \([a-z]{3}\)", name)]
    if len(revenue_columns) > 1:
        raise ValueError("Export a report with one revenue currency.")
    currency, revenue_column = (
        (revenue_columns[0][0][-4:-1].upper(), revenue_columns[0][1]) if revenue_columns else (None, None)
    )
    videos = []
    for row in reader:
        title = (row.get(title_header) or "").strip()
        if not title or title.casefold() == "total":
            continue
        if len(videos) >= 500:
            raise ValueError("One analytics import supports at most 500 video rows.")
        identity = row.get(identity_header, "") if identity_header else ""
        video = {"title": title[:150], "video_id": (identity or "")[:30]}
        for label, key in METRICS.items():
            column = headers.get(label)
            raw_value = (row.get(column) or "") if column else ""
            video[key] = (raw_value.strip()[:24] or None) if key == "average_view_duration" else numeric(raw_value)
        amount = numeric(row.get(revenue_column) or "") if revenue_column else None
        video["estimated_revenue"] = amount
        views = video["views"]
        video["estimated_rpm"] = round(amount * 1000 / views, 2) if amount is not None and views else None
        videos.append(video)
    if not videos:
        raise ValueError("The export contains no individual videos.")
    fingerprint = hashlib.sha256(raw + b"\0" + period.encode("utf-8")).hexdigest()
    result = {"source": "YouTube Studio content CSV", "period": period, "currency": currency,
              "imported_at": datetime.now(timezone.utc).isoformat(),
              "videos": sorted(videos, key=lambda row: row["views"] or 0, reverse=True)}
    with music.LOCK:
        root().mkdir(parents=True, exist_ok=True)
        path = root() / f"{fingerprint}.json"
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        temp.replace(path)
    return result


def latest():
    reports = list(root().glob("*.json"))
    if not reports:
        return None
    return json.loads(max(reports, key=lambda path: path.stat().st_mtime_ns).read_text(encoding="utf-8"))
