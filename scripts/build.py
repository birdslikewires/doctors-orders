#!/usr/bin/env python3
"""Build site/reviews.json from the Kermode & Mayo's Take podcast feeds.

The public feed is always read. If PRIVATE_FEED_URL is set (the Extra Takes feed), its episodes are merged in, and if PLAYER_PASSPHRASE is also set the private audio URLs are encrypted so that only someone with the passphrase can play them from the published site.

Usage:
    python3 scripts/build.py                 # fetch feeds, write site/reviews.json
    python3 scripts/build.py --feed FILE     # use a saved public feed instead of fetching
    python3 scripts/build.py --no-vue        # skip Vue cinema lookups
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import email.utils
import hashlib
import hmac
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = ROOT / "site" / "reviews.json"

PUBLIC_FEED = "https://feeds.megaphone.fm/kermodeandmayo"
APPLE_ID = "1616559297"
USER_AGENT = "doctors-orders/1.0 (personal podcast index)"

# How far back to look films up on Vue's website, and how often to retry a miss.
VUE_WINDOW_DAYS = 120
VUE_RETRY_DAYS = 5

PBKDF2_ITERATIONS = 600_000
PBKDF2_SALT = b"doctors-orders/v1"

NS = {
    "itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd",
    "content": "http://purl.org/rss/1.0/modules/content/",
}


# --------------------------------------------------------------------------
# Text helpers
# --------------------------------------------------------------------------

def html_to_text(s: str) -> str:
    """Turn a feed description (plain text or HTML) into plain text with line breaks."""
    if not s:
        return ""
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)
    s = re.sub(r"(?i)</(p|div|li|h\d|tr)>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(html.unescape(s))
    s = s.replace("\xa0", " ").replace("​", "")
    s = re.sub(r"[ \t]+\n", "\n", s)
    return s


def norm(s: str) -> str:
    """Normalise a title for matching: lower case, no accents or punctuation."""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = s.lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def slugify(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = s.replace("&", "and")
    s = re.sub(r"['’]", "", s)
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def tidy(s: str) -> str:
    return " ".join((s or "").replace("\xa0", " ").split())


def parse_duration(s: str | None) -> int | None:
    if not s:
        return None
    s = s.strip()
    if s.isdigit():
        return int(s)
    parts = s.split(":")
    if all(p.isdigit() for p in parts):
        total = 0
        for p in parts:
            total = total * 60 + int(p)
        return total
    return None


# --------------------------------------------------------------------------
# Feed parsing
# --------------------------------------------------------------------------

SKIP_EPISODE = re.compile(
    r"shrink the (in)?box|now (and|&) ben|you might also like|^introducing|listen now|your next podcast",
    re.I,
)


def classify_show(title: str) -> str:
    t = title.lower()
    if re.search(r"\btake (two|2)\b", t):
        return "take2"
    if re.search(r"\btake ultra\b", t):
        return "ultra"
    return "take"


def parse_feed(xml_bytes: bytes, source: str) -> list[dict]:
    root = ET.fromstring(xml_bytes)
    episodes = []
    for item in root.iter("item"):
        title = tidy(item.findtext("title"))
        if not title:
            continue
        ep_type = (item.findtext("itunes:episodeType", namespaces=NS) or "full").strip().lower()
        if ep_type == "trailer" or SKIP_EPISODE.search(title):
            continue
        try:
            published = email.utils.parsedate_to_datetime(item.findtext("pubDate"))
        except (TypeError, ValueError):
            continue
        plain = item.findtext("description") or ""
        rich = item.findtext("content:encoded", namespaces=NS) or ""
        summary = item.findtext("itunes:summary", namespaces=NS) or ""
        # Prefer whichever version keeps the most text; timecodes sometimes only survive in one.
        candidates = [html_to_text(x) for x in (plain, rich, summary)]
        description = max(candidates, key=len)
        enclosure = item.find("enclosure")
        episodes.append({
            "source": source,
            "title": title,
            "published": published,
            "date": published.astimezone(dt.timezone.utc).date().isoformat(),
            "duration": parse_duration(item.findtext("itunes:duration", namespaces=NS)),
            "audio": enclosure.get("url") if enclosure is not None else None,
            "description": description,
            "show": classify_show(title) if source == "extra" else "take",
            "type": ep_type,
        })
    return episodes


# --------------------------------------------------------------------------
# Review extraction
# --------------------------------------------------------------------------

TIME = r"\d{1,2}(?::\d{2}){1,3}"
TIME_RX = re.compile(rf"(?<![\d:])(?P<t>{TIME})(?![\d:])(?!\s*[ap]\.?m\b)", re.I)

SKIP_LABEL = re.compile(
    r"""^(?:the\s+)?(?:
        intro(?:duction)? | show\s+starts? | audio\s+start | start(?:\s+of\s+.*)? | start |
        box\s*office.* | bo\s*10.* | download\s+chart.* | .*\binterviews?\b.* | .*laughter\s+lift.* |
        ads? | ad\s*break.* | adverts? | what[’']?s\s+on.* | .*\bcorrespondence\b.* | .*\bobit(?:uarie)?s?\b.* |
        they\s+lived\s+their\s+dash.* | (?:mark[’']?s\s+)?(?:best|worst|top|bottom)\b.*\b(?:of|films?|tv|\d+)\b.* |
        ooh\s+matreon.* | e-?mails? | listener\s.* | outro | end(?:\s+of\s+show)? | credits | news | .*\bquiz\b.* |
        film\s+of\s+the\s+week | trailer | take\s+(?:two|2|ultra)\b.* | part\s+\d+ | .*\bhighlights?\b.* |
        .*\bspecial\b.* | redactor.* | sign[\s-]?off | wrap[\s-]?up | goodbye | .*\bdiscussion\b.* |
        elevator\s+jokes? | last\s+week[’']?s\s+streamers | .*\bworld\s+cup\b.* | .*\bcup\s+final\b.* |
        summer\s+preview | remembering\s.* | .*\bdraw\b | ask\s+the\s+.* | reaction | .*\bgo\s+to\b.* |
        \d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b.* | .*@ |
        # Regular Extra Takes segments
        questions?\s+schmestions? | o(?:ne|en)\s+frame\s+back.* | five\s+questions?\s+film\s+club.* |
        (?:weekend\s+|christmas\s+)?watch\s*list.* | .*\bnot\s*list\b.* | pretentious,?\s+moi.* | plot\s+smash.* |
        physical\s+product.* | markstermind.* | news(?:\s+and\s+travel)? | backstage\s+extras |
        .*\bpredictions?\b.* | look\s+ahead\b.* | .*\bfeature | .*\bfilms\s+of\s+the\s+year\b.* | .*\bbest\s+and\s+worst\b.*
    )$""",
    re.I | re.X,
)

NAME_WORD = r"[A-Z][a-zà-ÿ’'\-]+(?:-[A-Z][a-zà-ÿ]+)?"
PERSON = re.compile(rf"^(?:(?:Sir|Dame|Dr)\s+)?{NAME_WORD}(?:\s+(?:de|van|von|du|da|di|le)?\s*{NAME_WORD}){{1,2}}$")
GUEST_VERBS = re.compile(r"\b(interview|chats?|talks?|speaks?|joins?|joined|tells|guests?|sits? down|catches up)\b", re.I)

TV_HINT = re.compile(r"\b(season\s*\d+|series\s*\d+|s\d{1,2})\b|\(tv\)", re.I)


def to_seconds(stamp: str, duration: int | None) -> int:
    parts = [int(p) for p in stamp.split(":")]
    if len(parts) == 4:  # HH:MM:SS:FF (frames)
        h, m, s, _ = parts
        return h * 3600 + m * 60 + s
    if len(parts) == 3:
        h, m, s = parts
        value = h * 3600 + m * 60 + s
        if duration and value > duration + 60:
            # Really MM:SS:FF, as in "20:10:01 Box Office top 10".
            value = h * 60 + m
        return value
    m, s = parts
    return m * 60 + s


REVIEW_WORD = r"\b(?:review(?:ed)?|revew|reivew|reiew|verdict)\b"

# "Take It Or Leave It: You Decide – Succession", "*SPOILER ALERT* Mark and Simon Spoil Everything: Se7en"
SEGMENT_PREFIX = re.compile(
    r"^(?:take\s+it\s+or\s+leave(?:\s+it)?\s*[:,–—-]?\s*(?:you\s+decide\b\s*[:,–—-]?\s*)?"
    r"|\*?\s*spoiler\s+alert\s*\*?[^:]*:\s*)",
    re.I,
)
# "Marie Antoinette reissue", "Amélie 25th anniversary rerelease", "Raging Bull (4k Restoration)"
REISSUE = re.compile(
    r"\s+[-–—(]?\s*(?:\d+(?:st|nd|rd|th)\s+anniversary\s*)?(?:re-?issue|re-?release|(?:4k\s+)?restoration)\s*\)?$"
    r"|\s+[-–—(]?\s*\d+(?:st|nd|rd|th)\s+anniversary\s*\)?$",
    re.I,
)


def clean_label(label: str) -> tuple[str, bool, bool]:
    """Strip separators and the word 'review'. Returns (name, said_review, reissue)."""
    s = tidy(label)
    s = re.sub(r"\(\s*clip\b.*$", "", s, flags=re.I)  # "(clip 05:37 – 06:10)"
    s = re.sub(r"[-–—+|(:]+\s*$", "", s).strip()
    said_review = bool(re.search(REVIEW_WORD, s, re.I))
    s = re.sub(rf"(?i)^(?:mark[’']?s\s+|bonus\s+)?{REVIEW_WORD}(?:\s+of)?\s*[:\-–—]?\s*", "", s)
    prefixed = SEGMENT_PREFIX.match(s)
    if prefixed:
        s = s[prefixed.end():]
        said_review = said_review or bool(s.strip())  # a named title after the prefix is a review
    reissue = False
    for _ in range(2):
        s = re.sub(r"(?i)\s*[-–—:,]?\s*\b(?:pt|part|p)\.?\s*\d+\s*$", "", s)  # "pt 2", "p1"
        s = re.sub(rf"(?i)\s*[-–—:]?\s*{REVIEW_WORD}\s*[.!:]?$", "", s)
        s = re.sub(r"(?i)\s+overview$", "", s)
        s = re.sub(r"(?i)\s*[-–—]\s*bonus$", "", s)  # "Girls Girls Girls – bonus"
        s, n = REISSUE.subn("", s)
        reissue = reissue or bool(n)
    s = re.sub(r"\s*\([^)]*,[^)]*\)\s*$", "", s)  # "(Alexander Payne, Universal)"
    s = s.strip(" \t'\"‘’“”.,;:-–—")
    return s, said_review, reissue


# Segment names that should never be listed, even when the line says "review".
SEGMENT_NAME = re.compile(r"^(?:.* )?(?:take ?it or leave ?it|questions? schmestions?|o(?:ne|en) frame back|five questions? film club)(?: .*)?$")


def is_extended_interview(name: str, description: str) -> bool:
    """Extra Takes lists longer guest chats as "MORE Paul Mescal" or "More Billy Crystal" (but not "More Than Ever")."""
    m = re.match(r"^(MORE|More)\s+(.+)$", name)
    if not m:
        return False
    parts = [p.strip() for p in re.split(r"\s+(?:and|&)\s+|,\s*", m.group(2)) if p.strip()]
    if not parts or not all(PERSON.match(p) for p in parts):
        return False
    return m.group(1) == "MORE" or looks_like_guest(m.group(2), description)


def looks_like_guest(name: str, description: str) -> bool:
    """Interviews are sometimes listed by the guests' names alone ("Mia Hansen-Løve")."""
    parts = [p.strip() for p in re.split(r"\s+(?:and|&)\s+|,\s*", name) if p.strip()]
    if not parts or not all(PERSON.match(p) for p in parts):
        return False
    for sentence in re.split(r"(?<=[.!?])\s+|\n", description):
        if any(p in sentence for p in parts) and GUEST_VERBS.search(sentence):
            return True
    return False


def timecoded_reviews(description: str, duration: int | None, strict: bool = False) -> list[dict]:
    """Read the 'Timecodes' block. With strict=True only lines that say 'review' count."""
    found, lines_with_times = [], 0
    prev = None
    for raw in description.splitlines():
        line = tidy(raw)
        line = re.sub(r"(?<=\d)[’'′](?=\d{2}\b)", ":", line)  # "47’17"
        if not line or len(line) > 140:
            continue
        m = TIME_RX.search(line)
        if not m:
            continue
        before, after = line[: m.start()], line[m.end():]
        time_first = not re.search(r"[A-Za-z]", before)
        label = TIME_RX.split(after)[0] if time_first else before
        if not re.search(r"[A-Za-z]", label):
            continue
        lines_with_times += 1
        t = to_seconds(m.group("t"), duration)
        if time_first and prev is not None and t < prev and t < 600 and prev > 1800 and duration and t + 3600 <= duration:
            t += 3600  # "00:31 Mission Impossible review" after 38:38 really means 1:00:31
        if time_first:
            prev = t
        name, said_review, reissue = clean_label(label)
        if not name or not re.search(r"[A-Za-z0-9]", name):
            continue
        if re.match(r"(?i)^(the\s+)?(box\s*office|interview|laughter\s+lift)", name) or is_extended_interview(name, description):
            continue
        if SEGMENT_NAME.match(norm(name)):
            continue
        if not said_review and (strict or SKIP_LABEL.match(name) or looks_like_guest(name, description)):
            continue
        found.append({"film": name, "t": t, "said_review": said_review, "reissue": reissue})
    if lines_with_times < 2:
        return []
    return found


def has_timecodes(description: str) -> bool:
    return sum(1 for line in description.splitlines() if TIME_RX.search(line) and re.search(r"[A-Za-z]", line)) >= 2


QUOTED = re.compile(r"(?:(?<=[\s(—–-])|^)[‘“\"'](?=[A-Z0-9])(?P<q>[^\n‘’“”\"]{1,70}?)[’”\"'](?=[\s,.;:!?)—–-]|$)")
QUOTE_STOP = re.compile(r"^(brat|take (two|2)|the take|wittertainment|the good doctors?|hello to jason isaacs)$", re.I)


def quoted_reviews(description: str) -> list[dict]:
    """Fallback for episodes without timecodes: films are usually 'quoted' in the blurb."""
    body = strip_boilerplate(description)
    found, seen = [], set()
    for m in QUOTED.finditer(body):
        q = tidy(m.group("q")).rstrip(",.;:")
        if len(q.split()) > 9 or q.endswith("?") or QUOTE_STOP.match(q):
            continue
        key = norm(q)
        if key and key not in seen:
            seen.add(key)
            found.append({"film": q, "t": None, "said_review": False})
    return found


BOILERPLATE = re.compile(
    r"patreon|vanguard|correspondence@|sony ?music|podcastadsales|adchoices|nordvpn|incogni|"
    r"\bcode take\b|tickets|https?://|www\.|sign up|subscribe|you can contact|follow us",
    re.I,
)


def strip_boilerplate(description: str) -> str:
    keep = []
    for para in re.split(r"\n\s*\n|\n", description):
        para = tidy(para)
        if para and not BOILERPLATE.search(para) and not re.match(rf"^\(?{TIME}", para):
            keep.append(para)
    return "\n".join(keep)


def blurb_for(film: str, description: str) -> str | None:
    body = strip_boilerplate(description)
    sentences = []
    for para in body.split("\n"):
        sentences += re.split(r"(?<=[.!?…])\s+(?=[A-Z‘“\"(])", para)
    pattern = re.escape(film).replace(r"\ ", r"\s+")
    for flags in (0, re.I):
        rx = re.compile(rf"(?<![\w]){pattern}(?![\w])", flags)
        for sentence in sentences:
            if rx.search(sentence) and len(sentence) > len(film) + 15:
                return shorten(sentence, 300)
    return None


def shorten(s: str, limit: int) -> str:
    s = tidy(s)
    if len(s) <= limit:
        return s
    cut = s[:limit].rsplit(" ", 1)[0].rstrip(",;:—–-")
    return cut + "…"


COMPILATION = re.compile(r"highlights|best of|so far|best and worst|best picture special|world cup", re.I)


def extract_reviews(ep: dict) -> list[dict]:
    # Compilation episodes list guests and clips by name, so only trust lines that say "review".
    strict = bool(COMPILATION.search(ep["title"]))
    reviews = timecoded_reviews(ep["description"], ep["duration"], strict=strict)
    if not reviews and not has_timecodes(ep["description"]) and ep["show"] == "take" and not strict:
        reviews = quoted_reviews(ep["description"])
    out, seen = [], set()
    for r in reviews:
        key = norm(r["film"])
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out


# --------------------------------------------------------------------------
# Overrides (hand corrections in data/overrides.json)
# --------------------------------------------------------------------------

def load_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default


def override_matches(rule: dict, ep: dict) -> bool:
    if rule.get("episode") and rule["episode"] != ep["date"]:
        return False
    if rule.get("show") and rule["show"] != ep["show"]:
        return False
    return True


def apply_overrides(ep: dict, reviews: list[dict], overrides: dict) -> list[dict]:
    renames = {norm(r["from"]): r for r in overrides.get("rename", [])}
    result = []
    for r in reviews:
        drop = any(
            override_matches(rule, ep) and norm(rule["film"]) == norm(r["film"])
            for rule in overrides.get("drop", [])
        )
        if drop:
            continue
        rule = renames.get(norm(r["film"]))
        if rule and override_matches(rule, ep):
            r = {**r, "film": rule["to"]}
            if "tv" in rule:
                r["tv"] = rule["tv"]
        result.append(r)
    for rule in overrides.get("add", []):
        if rule.get("episode") == ep["date"] and override_matches(rule, ep):
            if not any(norm(r["film"]) == norm(rule["film"]) for r in result):
                result.append({"film": rule["film"], "t": rule.get("t"), "said_review": True, "tv": rule.get("tv", False)})
    for rule in overrides.get("time", []):
        if override_matches(rule, ep):
            for r in result:
                if norm(r["film"]) == norm(rule["film"]):
                    r["t"] = rule["t"]
    tv = {norm(name) for name in overrides.get("tv", [])}
    for r in result:
        if norm(r["film"]) in tv:
            r["tv"] = True
    return result


# --------------------------------------------------------------------------
# Network
# --------------------------------------------------------------------------

def fetch(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def apple_links(episodes: list[dict], cache: dict) -> dict:
    """Map normalised episode titles to Apple Podcasts episode pages, via Apple's public lookup API."""
    try:
        raw = fetch(f"https://itunes.apple.com/lookup?id={APPLE_ID}&entity=podcastEpisode&limit=200&country=gb")
        for r in json.loads(raw).get("results", []):
            if r.get("kind") == "podcast-episode" and r.get("trackViewUrl"):
                url = r["trackViewUrl"].split("&uo=")[0]
                cache[norm(r.get("trackName", ""))] = url
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        print(f"warning: Apple lookup failed: {e}", file=sys.stderr)
    return cache


def vue_candidates(film: str) -> list[str]:
    base = slugify(film)
    out = [base]
    if base.startswith("the-"):
        out.append(base[4:])
    m = re.match(r"(.+?)-(?:part-)?(\d+)$", base)
    if m:
        out.append(f"{m.group(1)}-part-{m.group(2)}")
    return list(dict.fromkeys(x for x in out if x))


def vue_lookup(film: str, known_slugs: set[str], only: str | None = None) -> dict:
    tried = [only] if only else vue_candidates(film)
    # Vue sometimes adds a prefix or subtitle ("disneys-hexed", "ebenezer-a-christmas-carol").
    for slug in sorted(known_slugs) if not only else []:
        for base in tried[:1]:
            if slug != base and (slug.startswith(base + "-") or slug.endswith("-" + base)):
                tried.append(slug)
    for slug in tried:
        try:
            page = fetch(f"https://www.myvue.com/film/{slug}", timeout=30).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                continue
            raise
        release = None
        m = re.search(r'"releaseDate":\{"dateValue":(\d+)\}', page)
        if m:
            release = dt.datetime.fromtimestamp(int(m.group(1)) / 1000, dt.timezone.utc).date().isoformat()
        return {"slug": slug, "release": release}
    return {"slug": None, "release": None}


def vue_known_slugs() -> set[str]:
    slugs = set()
    for path in ("", "whats-on", "coming-soon"):
        try:
            page = fetch(f"https://www.myvue.com/{path}", timeout=30).decode("utf-8", "replace")
            slugs |= set(re.findall(r'"/film/([a-z0-9-]+)"', page))
        except (urllib.error.URLError, TimeoutError):
            pass
    return slugs


def add_vue(reviews: list[dict], episodes: dict, cache: dict, overrides: dict, today: dt.date) -> None:
    manual = {norm(k): v for k, v in overrides.get("vue", {}).items()}
    known = None
    blocked = False
    for r in reviews:
        key = norm(r["film"])
        if r.get("tv"):
            continue
        ep_date = dt.date.fromisoformat(episodes[r["ep"]]["date"])
        entry = cache.get(key)
        recent = (today - ep_date).days <= VUE_WINDOW_DAYS
        stale_miss = entry and not entry.get("slug") and (today - dt.date.fromisoformat(entry["checked"])).days >= VUE_RETRY_DAYS
        forced = manual.get(key)
        if forced and (entry or {}).get("slug") != forced:
            entry, recent = None, True
        if recent and (entry is None or stale_miss) and not blocked:
            if known is None and not forced:
                known = vue_known_slugs()
            try:
                found = vue_lookup(r["film"], known or set(), only=forced)
            except urllib.error.HTTPError as e:
                if e.code in (403, 429):
                    # Vue's Cloudflare turns away cloud servers such as GitHub's; scripts/vue_refresh.py fills the gaps.
                    print(f"note: Vue refused the lookup (HTTP {e.code}), so only cached Vue links are used this run", file=sys.stderr)
                    blocked = True
                else:
                    print(f"warning: Vue lookup failed for {r['film']}: {e}", file=sys.stderr)
                continue
            except (urllib.error.URLError, TimeoutError) as e:
                print(f"warning: Vue lookup failed for {r['film']}: {e}", file=sys.stderr)
                continue
            cache[key] = {**found, "checked": today.isoformat()}
            entry = cache[key]
            time.sleep(0.4)
        if entry and entry.get("slug"):
            r["vue"] = {"url": f"https://www.myvue.com/film/{entry['slug']}", "release": entry.get("release")}


# --------------------------------------------------------------------------
# Extra Takes (private feed)
# --------------------------------------------------------------------------

AD_FREE = re.compile(r"\(?\s*\bad[\s-]*free\b\s*\)?", re.I)


def jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def title_similarity(a: str, b: str) -> float:
    return jaccard(set(norm(AD_FREE.sub(" ", a)).split()), set(norm(AD_FREE.sub(" ", b)).split()))


def pair_twins(private_eps: list[dict], public_eps: list[dict], forced: list[dict] | None = None) -> dict[int, dict]:
    """Match each ad-free copy to its public episode. Returns {id(public episode): private episode}.

    Most weeks the private feed carries both an ad-free copy of the main show and a separate bonus
    episode published the same day, so pairs are chosen by best match across the whole feed rather
    than first come, first served. Titles usually match; failing that, the same films being reviewed
    gives it away.
    """
    films = {id(ep): {norm(r["film"]) for r in extract_reviews(ep)} for ep in private_eps + public_eps}
    candidates = []
    # Hand pairings from overrides.json, for weeks where the ad-free copy went out with the wrong notes.
    for rule in forced or []:
        for pep in private_eps:
            if rule["private_title"].lower() in pep["title"].lower():
                for ep in public_eps:
                    if ep["date"] == rule["episode"]:
                        candidates.append((2.0, 0, id(pep), id(ep), pep))
    for pep in private_eps:
        if pep["show"] != "take":
            continue
        for ep in public_eps:
            gap = abs((ep["published"] - pep["published"]).total_seconds()) / 86400
            if gap > 3.5:
                continue
            score = max(title_similarity(ep["title"], pep["title"]), jaccard(films[id(ep)], films[id(pep)]))
            if score >= 0.5:
                candidates.append((score, -gap, id(pep), id(ep), pep))
    twins, used = {}, set()
    for score, _, pid, eid, pep in sorted(candidates, key=lambda c: c[:2], reverse=True):
        if pid in used or eid in twins:
            continue
        twins[eid] = pep
        used.add(pid)
    return twins


class Sealer:
    """Encrypts private audio URLs with AES-GCM so the page can only play them with the passphrase."""

    def __init__(self, passphrase: str):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # only needed for Extra Takes

        self.key = hashlib.pbkdf2_hmac("sha256", passphrase.encode(), PBKDF2_SALT, PBKDF2_ITERATIONS, 32)
        self.aead = AESGCM(self.key)

    def seal(self, text: str) -> str:
        # A nonce derived from the plaintext keeps the output stable between runs (SIV-style).
        nonce = hmac.new(self.key, b"nonce:" + text.encode(), hashlib.sha256).digest()[:12]
        return base64.b64encode(nonce + self.aead.encrypt(nonce, text.encode(), None)).decode()

    def describe(self) -> dict:
        return {
            "kdf": "PBKDF2-SHA256",
            "salt": base64.b64encode(PBKDF2_SALT).decode(),
            "iterations": PBKDF2_ITERATIONS,
            "check": self.seal("doctors-orders"),
        }


# --------------------------------------------------------------------------
# Main build
# --------------------------------------------------------------------------

def episode_id(ep: dict, taken: set[str]) -> str:
    base = ep["date"] if ep["source"] == "main" else f"{ep['date']}-{ep['show']}"
    eid, n = base, 2
    while eid in taken:
        eid, n = f"{base}-{n}", n + 1
    taken.add(eid)
    return eid


def build(public_xml: bytes, private_xml: bytes | None, passphrase: str | None, use_network: bool, today: dt.date) -> dict:
    overrides = load_json(DATA / "overrides.json", {})
    apple_cache = load_json(DATA / "apple-cache.json", {})
    vue_cache = load_json(DATA / "vue-cache.json", {})

    public_eps = parse_feed(public_xml, "main")
    private_eps = parse_feed(private_xml, "extra") if private_xml else []
    sealer = Sealer(passphrase) if (private_eps and passphrase) else None

    if use_network:
        apple_cache = apple_links(public_eps, apple_cache)

    # Pair ad-free twins with their public episode; everything else in the private feed stands alone.
    twins = pair_twins(private_eps, public_eps, overrides.get("pair"))
    paired = {id(p) for p in twins.values()}
    extras = []
    for pep in private_eps:
        if id(pep) in paired:
            continue
        if pep["show"] == "take":
            pep["show"] = "bonus"  # the weekly Extra Takes episode
        extras.append(pep)

    taken: set[str] = set()
    episodes_out, reviews_out = {}, []
    for ep in public_eps + extras:
        eid = episode_id(ep, taken)
        twin = twins.get(id(ep))
        record = {
            "id": eid,
            "title": ep["title"],
            "date": ep["date"],
            "show": ep["show"],
            "source": ep["source"],
            "duration": ep["duration"],
            "audio": ep["audio"] if ep["source"] == "main" else None,
            "apple": apple_cache.get(norm(ep["title"])) if ep["source"] == "main" else None,
        }
        private_audio = twin["audio"] if twin else (ep["audio"] if ep["source"] == "extra" else None)
        if sealer and private_audio:
            record["enc"] = sealer.seal(private_audio)
            record["encDuration"] = twin["duration"] if twin else ep["duration"]

        reviews = apply_overrides(ep, extract_reviews(ep), overrides)
        twin_times = {}
        if twin:
            twin_times = {norm(r["film"]): r["t"] for r in timecoded_reviews(twin["description"], twin["duration"])}
        for r in reviews:
            item = {
                "film": r["film"],
                "ep": eid,
                "t": r["t"],
                "blurb": blurb_for(r["film"], ep["description"]),
            }
            tx = twin_times.get(norm(r["film"]))
            if tx is not None and tx != r["t"]:
                item["tx"] = tx
            if r.get("tv") or TV_HINT.search(r["film"]):
                item["tv"] = True
            if r.get("reissue"):
                item["reissue"] = True
            if r["t"] is None:
                item["approx"] = True
            reviews_out.append(item)
        episodes_out[eid] = record

    if use_network:
        add_vue(reviews_out, episodes_out, vue_cache, overrides, today)
    else:
        for r in reviews_out:
            entry = vue_cache.get(norm(r["film"]))
            if entry and entry.get("slug") and not r.get("tv"):
                r["vue"] = {"url": f"https://www.myvue.com/film/{entry['slug']}", "release": entry.get("release")}

    used = {r["ep"] for r in reviews_out}
    episodes_list = sorted((e for e in episodes_out.values() if e["id"] in used), key=lambda e: e["date"], reverse=True)
    order = {e["id"]: i for i, e in enumerate(episodes_list)}
    reviews_out.sort(key=lambda r: (order[r["ep"]], r["t"] if r["t"] is not None else 10**9))

    if use_network:
        (DATA / "apple-cache.json").write_text(json.dumps(apple_cache, indent=1, sort_keys=True) + "\n")
        (DATA / "vue-cache.json").write_text(json.dumps(vue_cache, indent=1, sort_keys=True) + "\n")

    return {
        "generated": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "extraTakes": bool(private_eps),
        "crypto": sealer.describe() if sealer else None,
        "episodes": episodes_list,
        "reviews": reviews_out,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--feed", help="read the public feed from a file instead of fetching it")
    parser.add_argument("--private-feed", help="read the Extra Takes feed from a file")
    parser.add_argument("--no-vue", action="store_true", help="skip Apple and Vue lookups (use caches only)")
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args()

    public_xml = Path(args.feed).read_bytes() if args.feed else fetch(PUBLIC_FEED)
    private_xml = None
    if args.private_feed:
        private_xml = Path(args.private_feed).read_bytes()
    elif os.environ.get("PRIVATE_FEED_URL"):
        try:
            private_xml = fetch(os.environ["PRIVATE_FEED_URL"])
        except (urllib.error.URLError, TimeoutError) as e:
            # Never print the URL itself: it is a secret.
            print(f"warning: could not fetch the Extra Takes feed ({type(e).__name__}); building without it", file=sys.stderr)

    data = build(public_xml, private_xml, os.environ.get("PLAYER_PASSPHRASE") or None, not args.no_vue, dt.date.today())
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    print(f"{len(data['reviews'])} reviews across {len(data['episodes'])} episodes"
          f"{' (with Extra Takes)' if data['extraTakes'] else ''} -> {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
