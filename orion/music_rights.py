"""Archive source records for dialogue research. Candidate records are quarantined."""
from datetime import datetime, timezone
import hashlib
from html import unescape
import json
import re
from urllib.parse import urlsplit

import httpx

from . import music

COLLECTION = "https://www.loc.gov/collections/national-screening-room/"
RIGHTS = COLLECTION + "about-this-collection/rights-and-access/"
CITIZEN = "https://citizen-dj.labs.loc.gov/loc-national-screening-room/use/"


def root():
    return music.ROOT / "dialogue"


def list_candidates():
    with music.LOCK:
        return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(root().glob("*/candidate.json"))]


def citizen_results(query):
    response = httpx.get(CITIZEN, timeout=18)
    response.raise_for_status()
    fields = re.split(r"<h4>(.*?)</h4>", response.text, flags=re.DOTALL)
    terms = [word.casefold() for word in re.findall(r"\w+", query) if len(word) > 2]
    ranked = []
    for title, section in zip(fields[1::2], fields[2::2]):
        title = unescape(title.strip())
        item = re.search(r'href="(https?://www\.loc\.gov/item/[^"]+)"', section)
        score = sum(term in title.casefold() for term in terms)
        if item and (score or not terms):
            ranked.append((score, {"title": title, "url": item[1], "archive": CITIZEN,
                                  "excerpt_starts": re.findall(r"Excerpt starting at ([0-9:]+)", section),
                                  "rights": "Citizen DJ identifies this selected subset as U.S. government material."
                                            " Verify the edition, other rights and intended territories."}))
    return [entry for _, entry in sorted(ranked, key=lambda match: -match[0])[:5]]


def discover(query):
    query = query.strip()
    if not 1 <= len(query) <= 150:
        raise ValueError("Enter 1–150 characters to search the National Screening Room.")
    response = httpx.get(COLLECTION, params={"fo": "json", "at": "results", "c": 5, "q": query}, timeout=18)
    if response.status_code in {403, 429, 503}:
        results = citizen_results(query)
    else:
        response.raise_for_status()
        results = response.json().get("results", [])
    found = []
    with music.LOCK:
        for record in results[:5]:
            source = record.get("url") or record.get("id") or ""
            parsed = urlsplit(source)
            if parsed.hostname != "www.loc.gov" or not parsed.path.startswith("/item/"):
                continue
            candidate_id = hashlib.sha256(parsed.path.encode()).hexdigest()[:24]
            directory = root() / candidate_id
            directory.mkdir(parents=True, exist_ok=True)
            data = directory / "candidate.json"
            if data.exists():
                found.append(json.loads(data.read_text(encoding="utf-8")))
                continue
            candidate = {"id": candidate_id, "title": record.get("title"), "date": record.get("date"),
                         "creators": record.get("contributor", []), "source": f"https://www.loc.gov{parsed.path}",
                         "retrieved_at": datetime.now(timezone.utc).isoformat(), "status": "Insufficient evidence",
                         "reviewer": "Orion archive search", "human_approval": False, "search": query,
                         "evidence_urls": [f"https://www.loc.gov{parsed.path}", RIGHTS, CITIZEN],
                         "archived_evidence": "catalogue.json", "edition": None, "license": None, "rights_holder": None,
                         "rights_statement": record.get("rights"), "territories": [], "attribution": None,
                         "timestamps": record.get("excerpt_starts"), "transcript": None,
                         "uncertainties": ["Exact recording and excerpt", "Dialogue and screenplay",
                                           "Recording, performance and background music rights",
                                           "Commercial adaptation and distribution territories"]}
            (directory / "catalogue.json").write_text(json.dumps(record, indent=2, ensure_ascii=False),
                                                      encoding="utf-8")
            temp = data.with_suffix(".tmp")
            temp.write_text(json.dumps(candidate, indent=2, ensure_ascii=False), encoding="utf-8")
            temp.replace(data)
            found.append(candidate)
    return found

STATUSES = ("Insufficient evidence", "Pending human review", "Rejected", "Expired permission", "Approved by owner")
REVIEW_FIELDS = ("edition", "excerpt", "license", "territories", "rights_notes", "attribution")


def candidate_dir(candidate_id):
    if not re.fullmatch(r"[a-f0-9]{24}", candidate_id):
        raise ValueError("Invalid catalogue candidate ID.")
    return root() / candidate_id


def archival_evidence(candidate_id):
    return json.loads((candidate_dir(candidate_id) / "catalogue.json").read_text(encoding="utf-8"))


def record_review(candidate_id, status, fields, evidence_urls, owner_attests=False):
    if status not in STATUSES:
        raise ValueError("Select a recognized review decision.")
    values = {key: fields.get(key, "").strip() for key in REVIEW_FIELDS}
    if any(len(value) > 2500 for value in values.values()) or len(evidence_urls) > 8:
        raise ValueError("Review notes or evidence links exceed the record limits.")
    for link in evidence_urls:
        parsed = urlsplit(link.strip())
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or len(link) > 450:
            raise ValueError("Evidence links must be public HTTPS reference URLs.")
    if status == "Approved by owner" and (
        not owner_attests or not evidence_urls or any(not values[key] for key in REVIEW_FIELDS[:-1])
    ):
        raise ValueError("Approval requires the exact edition and excerpt, license, territories, rights notes, "
                         "supporting evidence and the owner's confirmation.")
    with music.LOCK:
        path = candidate_dir(candidate_id) / "candidate.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        history = record.get("reviews", [])
        review = {"status": status, **values, "evidence_urls": evidence_urls, "owner_attests": owner_attests,
                  "recorded_at": datetime.now(timezone.utc).isoformat()}
        record.update(status=status, reviewer="Desktop owner", human_approval=status == "Approved by owner",
                      review=review, reviews=[*history[-39:], review])
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        temp.replace(path)
        return record
