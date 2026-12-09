#!/usr/bin/env python3
"""unroll-x - read public X/Twitter posts, threads, replies and timelines with no login, no API key, no cookies.

Built for AI agents: compact markdown (or --json), full text of long posts, whole threads in order,
paged replies, image download so a vision model can see them, on-disk caching, polite rate limiting,
and automatic fallback across independent public routes. Python 3.10+ standard library only.

  unroll_x.py post <url|id>                      one post (full text, quote, media, stats)
  unroll_x.py thread <url|id>                    the author's whole thread around a post, in order
  unroll_x.py replies <url|id> [--pages 3]       post + replies (~35 per page)
  unroll_x.py user <@handle|url> [-n 20] [--media-only]
  unroll_x.py doctor                             check which routes work right now

Add --save-media DIR to any command to download images (and video thumbnails) next to the output.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

__version__ = "0.1.0"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

UA = f"unroll-x/{__version__} (+https://github.com/voida6/unroll-x; read-only, cached, rate-limited)"
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0 Safari/537.36"
FX = os.environ.get("UNROLLX_FX_API", "https://api.fxtwitter.com").rstrip("/")
MIRRORS = [m.strip().rstrip("/") for m in os.environ.get("UNROLLX_MIRRORS", "https://nitter.cf,https://xitter.cf").split(",") if m.strip()]
CACHE = os.environ.get("UNROLLX_CACHE") or os.path.join(
    os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "unroll-x")
TTL = {"post": 86400, "thread": 1800, "replies": 900, "user": 900}
GAP = {"api.fxtwitter.com": 1.0, "cdn.syndication.twimg.com": 1.0, "pbs.twimg.com": 0.2}
VERBOSE = False
BRIEF = False  # --brief: no media links, no per-post links inside a thread


def log(*a):
    if VERBOSE:
        print("[unroll-x]", *a, file=sys.stderr)


class FetchError(Exception):
    def __init__(self, msg, status=None):
        super().__init__(msg)
        self.status = status


# ------------------------------------------------------------------ http, throttle, cache

def _throttle(host):
    gap = GAP.get(host, 3.0 if any(host in m for m in MIRRORS) else 0)
    if not gap:
        return
    os.makedirs(os.path.join(CACHE, "throttle"), exist_ok=True)
    p = os.path.join(CACHE, "throttle", host)
    try:
        wait = os.path.getmtime(p) + gap - time.time()
    except OSError:
        wait = 0
    if wait > 0:
        time.sleep(wait)
    with open(p, "w") as f:
        f.write("")


def http(url, *, retries=1, timeout=25, browser=False):
    host = urllib.parse.urlparse(url).hostname or ""
    delay = 4
    for attempt in range(retries + 1):
        _throttle(host)
        req = urllib.request.Request(url, headers={"user-agent": BROWSER_UA if browser else UA, "accept-language": "en"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (429, 502, 503) and attempt < retries:
                ra = e.headers.get("retry-after")
                time.sleep(min(int(ra), 60) if ra and ra.isdigit() else delay)
                delay *= 3
                continue
            raise FetchError(f"{host} HTTP {e.code}", e.code) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if attempt < retries:
                time.sleep(delay)
                delay *= 3
                continue
            raise FetchError(f"{host} unreachable ({e})") from None
    raise FetchError(f"{host}: retries exhausted")


def cached(kind, key, fresh, fn):
    """(data, meta). Serves cache within TTL; on live failure serves a stale copy and says so."""
    p = os.path.join(CACHE, kind, hashlib.sha1(json.dumps(key).encode()).hexdigest()[:20] + ".json")

    def load():
        try:
            with open(p, encoding="utf-8") as f:
                rec = json.load(f)
            return rec, time.time() - rec["at"]
        except (OSError, ValueError, KeyError):
            return None, None
    if not fresh:
        rec, age = load()
        if rec and age <= TTL[kind]:
            return rec["data"], {"cache": "hit", "age_s": int(age)}
    try:
        data = fn()
    except FetchError as e:
        rec, age = load()
        if rec:
            return rec["data"], {"cache": "stale", "age_s": int(age), "error": str(e)}
        raise
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"at": time.time(), "data": data}, f, ensure_ascii=False)
    os.replace(p + ".tmp", p)
    return data, {"cache": "miss", "age_s": 0}


# ------------------------------------------------------------------ input parsing

def post_id(s):
    # x.com, twitter.com, fxtwitter/vxtwitter, Nitter mirrors: .../status/<id>. Web search often surfaces a post
    # through an aggregator instead (threadreaderapp.com/thread/<id>.html, x-sou.com/en/u/<user>/<id>), so accept
    # any link with a snowflake-length id as a path segment too.
    m = (re.search(r"status(?:es)?/(\d+)", s) or re.fullmatch(r"\s*(\d{5,25})\s*", s)
         or re.search(r"/(\d{15,25})(?:\.html?)?(?:[/?#]|\s*$)", s))
    if not m:
        raise SystemExit(f"unroll-x: no post id in {s!r} (expected an x.com/.../status/<id> link or an id)")
    return m.group(1)


def handle_of(s):
    m = re.search(r"(?:x|twitter)\.com/@?([A-Za-z0-9_]{1,15})", s)
    return (m.group(1) if m else s.strip().lstrip("@")).split("/")[0]


def handle_hint(s):
    m = re.search(r"/([A-Za-z0-9_]{1,15})/status(?:es)?/\d", s)
    return m.group(1) if m and m.group(1).lower() not in ("i", "web") else None


# ------------------------------------------------------------------ route 1: fxtwitter API

def _media(lst):
    out = []
    for m in lst or []:
        kind = m.get("type")
        item = {"type": "gif" if kind == "gif" else kind, "url": m.get("url")}
        if m.get("thumbnail_url"):
            item["thumb"] = m["thumbnail_url"]
        if m.get("altText"):
            item["alt"] = m["altText"]
        if m.get("duration"):
            item["duration_s"] = round(float(m["duration"]))
        out.append(item)
    return out


def _article(a):
    """X Article (long-form post) -> (title, markdown body, images). fxtwitter sends the body as Draft.js
    blocks; images arrive as MEDIA entities pointing into media_entities, the cover separately."""
    content = a.get("content") or {}
    em = content.get("entityMap") or {}
    ents = {str(e.get("key")): e.get("value") or {} for e in em} if isinstance(em, list) else {str(k): v for k, v in em.items()}
    img_by_id = {str(m.get("media_id")): (m.get("media_info") or {}).get("original_img_url")
                 for m in a.get("media_entities") or []}
    images = []
    cover = ((a.get("cover_media") or {}).get("media_info") or {}).get("original_img_url")
    if cover:
        images.append({"type": "photo", "url": cover, "alt": "article cover"})
    out, n = [], 0
    for b in content.get("blocks") or []:
        kind, text = b.get("type") or "unstyled", b.get("text") or ""
        ranges = [(r.get("offset", 0), r.get("length", 0), ents.get(str(r.get("key"))) or {}) for r in b.get("entityRanges") or []]
        if kind == "atomic":
            for _, _, e in ranges:
                t, data = e.get("type"), e.get("data") or {}
                if t == "MARKDOWN" and data.get("markdown"):
                    out.append(data["markdown"].strip())
                elif t == "DIVIDER":
                    out.append("---")
                elif t == "MEDIA":
                    for it in data.get("mediaItems") or []:
                        url = img_by_id.get(str(it.get("mediaId")))
                        if url:
                            images.append({"type": "photo", "url": url})
                            out.append(f"[image {len(images)}] {url}")
                elif t == "TWEET" and data.get("tweetId"):
                    out.append(f"[embedded post] https://x.com/i/status/{data['tweetId']}")
                elif data.get("url"):
                    out.append(data["url"])
            continue
        for off, ln, e in sorted(ranges, key=lambda r: -r[0]):  # links, right to left so offsets stay valid
            url = (e.get("data") or {}).get("url")
            if e.get("type") == "LINK" and url and ln:
                text = f"{text[:off]}[{text[off:off + ln]}]({url}){text[off + ln:]}"
        n = n + 1 if kind == "ordered-list-item" else 0
        prefix = {"header-one": "## ", "header-two": "### ", "header-three": "#### ", "blockquote": "> ",
                  "unordered-list-item": "- ", "ordered-list-item": f"{n}. ", "code-block": "    "}.get(kind, "")
        if text.strip():
            out.append(prefix + text.strip())
    body, prev = [], None
    for ln in out:  # list items stay together; everything else gets a blank line between
        if body and not (prev and ln[:2] in ("- ",) and prev[:2] == "- ") and not (re.match(r"\d+\. ", ln) and re.match(r"\d+\. ", prev or "")):
            body.append("")
        body.append(ln)
        prev = ln
    return a.get("title") or "", "\n".join(body), images


def _fx_post(s):
    a = s.get("author") or {}
    q, rt, rp = s.get("quote"), s.get("replying_to"), s.get("reposted_by")
    cn = s.get("community_note")
    poll = s.get("poll")
    t = {"id": s.get("id"), "url": f"https://x.com/{a.get('screen_name')}/status/{s.get('id')}",
         "author": a.get("screen_name"), "name": a.get("name"), "created_at": s.get("created_at"),
         "text": s.get("text") or "", "long": bool(s.get("is_note_tweet")),
         "replying_to": (rt.get("screen_name") if isinstance(rt, dict) else rt) or None,
         "reply_to_id": rt.get("status") if isinstance(rt, dict) else None,
         "reposted_by": rp.get("screen_name") if isinstance(rp, dict) else None,
         "stats": {k: s.get(k) for k in ("replies", "reposts", "quotes", "likes", "bookmarks", "views") if s.get(k) is not None},
         "media": _media((s.get("media") or {}).get("all")),
         "quote": _fx_post(q) if isinstance(q, dict) else None,
         "community_note": (cn.get("text") if isinstance(cn, dict) else cn) or None}
    if isinstance(s.get("article"), dict):
        title, body, imgs = _article(s["article"])
        t["article"] = {"title": title, "text": body}
        t["media"] = (t.get("media") or []) + imgs
        t["long"] = True
    if isinstance(poll, dict) and poll.get("choices"):
        t["poll"] = [{"label": c.get("label"), "pct": c.get("percentage")} for c in poll["choices"]]
    return {k: v for k, v in t.items() if v not in (None, [], {})}


def _fx(path, retry404=True):
    try:
        raw = http(FX + path)
    except FetchError as e:
        if e.status != 404 or not retry404:
            raise
        # fxtwitter returns spurious 404s for real accounts/posts under load (seen 2026-12-09); retry once
        log(f"fxtwitter 404 on {path}; retrying once")
        time.sleep(1.5)
        raw = http(FX + path)
    d = json.loads(raw or b"null") or {}
    if d.get("code") not in (200, None) or not (d.get("status") or d.get("results") is not None or d.get("user")):
        raise FetchError(f"fxtwitter: {d.get('message') or 'empty response'}", d.get("code"))
    return d


def fx_conversation(tid, pages=0):
    d = _fx(f"/2/conversation/{tid}")
    out = {"post": _fx_post(d["status"]), "thread": [_fx_post(t) for t in d.get("thread") or []],
           "replies": [_fx_post(r) for r in d.get("replies") or []]}
    cur = (d.get("cursor") or {}).get("bottom")
    for _ in range(max(0, pages - 1)):
        if not cur:
            break
        d = _fx(f"/2/conversation/{tid}?cursor={urllib.parse.quote(cur, safe='')}")
        new = [_fx_post(r) for r in d.get("replies") or []]
        if not new:
            break
        out["replies"] += new
        cur = (d.get("cursor") or {}).get("bottom")
    out["more"] = bool(cur)
    out["source"] = "fxtwitter"
    return out


def fx_user(handle, n, media_only):
    # sequential on purpose: concurrent fxtwitter calls return spurious 404s (measured 2026-12-09).
    # Each timeline post carries the full author profile, so the separate profile call (3-4 s) is only
    # made when no post in the pages is by the account itself (reposts only).
    posts, seen, authors = [], set(), []
    _fx_user_pages(handle, n, media_only, posts, seen, authors)
    prof = next((a for a in authors if (a.get("screen_name") or "").lower() == handle.lower()), None)
    if prof is None:
        try:
            prof = _fx(f"/2/profile/{handle}").get("user") or {}
        except FetchError as e:  # the posts are what matter; a missing profile header is not fatal
            log(f"profile failed: {e}")
            prof = {}
    profile = {"handle": prof.get("screen_name") or handle, "name": prof.get("name"), "bio": prof.get("description"),
               "followers": prof.get("followers"), "following": prof.get("following"), "posts": prof.get("statuses"),
               "joined": prof.get("joined"), "website": (prof.get("website") or {}).get("url") if isinstance(prof.get("website"), dict) else prof.get("website")}
    return {"profile": {k: v for k, v in profile.items() if v not in (None, "")}, "posts": posts[:n], "source": "fxtwitter"}


def _fx_user_pages(handle, n, media_only, posts, seen, authors=None):
    cur = None
    for _ in range(15):
        d = _fx(f"/2/profile/{handle}/{'media' if media_only else 'statuses'}" + (f"?cursor={urllib.parse.quote(cur, safe='')}" if cur else ""))
        if authors is not None:
            authors += [r["author"] for r in d.get("results") or [] if isinstance(r.get("author"), dict)]
        fresh = [p for p in (_fx_post(r) for r in d.get("results") or []) if p["id"] not in seen]
        if not fresh:
            break
        for p in fresh:
            seen.add(p["id"])
            if not media_only or p.get("media"):
                posts.append(p)
        cur = (d.get("cursor") or {}).get("bottom")
        if len(posts) >= n or not cur:
            break


# ------------------------------------------------------------------ route 2: X's own embed endpoint (single posts)

def _syn_token(tid):
    n = (int(tid) / 1e15) * math.pi
    digits, ip, fp, s = "0123456789abcdefghijklmnopqrstuvwxyz", int(n), n - int(n), ""
    while ip:
        s, ip = digits[ip % 36] + s, ip // 36
    frac = ""
    for _ in range(12):
        fp *= 36
        frac += digits[int(fp)]
        fp -= int(fp)
        if not fp:
            break
    return re.sub(r"(0+|\.)", "", (s or "0") + "." + frac)


def syndication_post(tid):
    d = json.loads(http(f"https://cdn.syndication.twimg.com/tweet-result?id={tid}&token={_syn_token(tid)}&lang=en") or b"null")
    if not d or d.get("__typename") == "TweetTombstone":
        raise FetchError("post unavailable (deleted, protected, or author suspended)", 404)
    u, q = d.get("user") or {}, d.get("quoted_tweet")
    t = {"id": tid, "url": f"https://x.com/{u.get('screen_name')}/status/{tid}", "author": u.get("screen_name"),
         "name": u.get("name"), "created_at": d.get("created_at"), "text": html.unescape(d.get("text") or ""),
         "stats": {k: v for k, v in (("replies", d.get("conversation_count")), ("likes", d.get("favorite_count"))) if v is not None},
         "media": [{"type": "photo" if m.get("type") == "photo" else m.get("type"), "url": m.get("media_url_https")}
                   for m in d.get("mediaDetails") or [] if m.get("media_url_https")],
         "quote": {"author": (q.get("user") or {}).get("screen_name"), "text": html.unescape(q.get("text") or "")} if q else None}
    if d.get("note_tweet"):
        t["truncated"] = True  # embed endpoint carries only the first ~280 chars of long posts
    return {k: v for k, v in t.items() if v not in (None, [], {})}


# ------------------------------------------------------------------ route 3: Nitter mirrors (optional, needs beautifulsoup4)

def _mirror(path):
    errs = []
    for m in MIRRORS:
        try:
            return m, http(m + path, browser=True).decode("utf-8", "replace")
        except FetchError as e:
            errs.append(str(e))
    raise FetchError("mirrors failed: " + "; ".join(errs) if errs else "no mirrors configured")


def _soup(page):
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        raise FetchError("mirror fallback needs beautifulsoup4 (pip install beautifulsoup4)") from None
    return BeautifulSoup(page, "html.parser")


def _num(t):
    t = (t or "").strip().replace(",", "")
    m = re.fullmatch(r"([\d.]+)([KM]?)", t)
    return int(float(m.group(1)) * {"": 1, "K": 1e3, "M": 1e6}[m.group(2)]) if m else None


def _mirror_item(it):
    a = it.select_one("a.tweet-link") or it.select_one(".tweet-date a")
    m = re.search(r"/([^/]+)/status/(\d+)", (a.get("href") if a else "") or "")
    if not m:
        return None
    content, date = it.select_one(".tweet-content"), it.select_one(".tweet-date a")
    stats = {}
    for st in it.select(".tweet-stat"):
        ic = st.select_one("span[class^=icon-]")
        if ic:
            stats[{"comment": "replies", "retweet": "reposts", "quote": "quotes", "heart": "likes", "views": "views"}
                  .get(ic["class"][0][5:], ic["class"][0][5:])] = _num(st.get_text())
    media = [{"type": "photo", "url": "https://pbs.twimg.com/" + urllib.parse.unquote(x.get("href", "")).split("/pic/", 1)[-1].lstrip("/")
              if "/pic/" in x.get("href", "") else x.get("href")} for x in it.select(".attachments a.still-image") if not x.find_parent(class_="quote")]
    rep = it.select_one(".replying-to")
    t = {"id": m.group(2), "url": f"https://x.com/{m.group(1)}/status/{m.group(2)}", "author": m.group(1),
         "name": (it.select_one(".fullname") or {}).get("title") if it.select_one(".fullname") else None,
         "created_at": date.get("title") if date else None, "text": content.get_text(" ", strip=True) if content else "",
         "replying_to": rep.get_text(" ", strip=True).replace("Replying to @", "").split()[0] if rep else None,
         "stats": {k: v for k, v in stats.items() if v}, "media": media}
    return {k: v for k, v in t.items() if v not in (None, [], {})}


def mirror_conversation(tid, hint, pages):
    path = f"/{hint or 'i'}/status/{tid}"
    src, page = _mirror(path)
    s = _soup(page)
    main = s.select_one(".main-tweet .timeline-item") or s.select_one(".main-tweet")
    if not main:
        raise FetchError("post not found on mirror", 404)
    post = _mirror_item(main)
    before = [x for x in map(_mirror_item, s.select(".before-tweet .timeline-item")) if x]
    after = [x for x in map(_mirror_item, s.select(".after-tweet .timeline-item")) if x]
    thread = [x for x in before + [post] + after if x["author"] == post["author"]]
    replies, seen, more = [], set(), []
    for n in range(max(0, pages)):
        for grp in s.select(".replies > .reply"):
            for x in map(_mirror_item, grp.select(".timeline-item")):
                if x and x["id"] not in seen:
                    seen.add(x["id"])
                    replies.append(x)
        more = [a.get("href") for a in s.select(".show-more a") if "cursor=" in (a.get("href") or "")]
        if not more or n + 1 >= pages:
            break
        cur = urllib.parse.parse_qs(urllib.parse.urlparse(more[-1].split("#")[0]).query)["cursor"][0]
        _, page = _mirror(path + "?cursor=" + urllib.parse.quote(cur, safe=""))
        s = _soup(page)
    return {"post": post, "thread": thread, "replies": replies, "more": bool(more), "source": src}


def mirror_user(handle, n, media_only):
    posts, profile, cur, src = [], None, None, None
    for _ in range(15 if media_only else max(1, math.ceil(n / 20))):
        src, page = _mirror(f"/{handle}{'/media' if media_only else ''}" + (f"?cursor={urllib.parse.quote(cur, safe='')}" if cur else ""))
        s = _soup(page)
        if profile is None:
            card = s.select_one(".profile-card")
            if not card:
                raise FetchError("profile not found on mirror", 404)
            profile = {"handle": handle, "name": (card.select_one(".profile-card-fullname") or s.new_tag("x")).get_text(strip=True),
                       "bio": (card.select_one(".profile-bio") or s.new_tag("x")).get_text(" ", strip=True)}
        for it in s.select(".timeline-item"):
            x = _mirror_item(it)
            if x and x["id"] not in {p["id"] for p in posts} and (x.get("media") or not media_only):
                posts.append(x)
        more = [a.get("href") for a in s.select(".show-more a") if "cursor=" in (a.get("href") or "")]
        if not more or len(posts) >= n:
            break
        cur = urllib.parse.parse_qs(urllib.parse.urlparse(more[-1]).query)["cursor"][0]
    return {"profile": profile, "posts": posts[:n], "source": src}


# ------------------------------------------------------------------ commands with fallback chains

def _chain(*attempts, _prior=()):
    errs = list(_prior)
    for name, fn in attempts:
        try:
            return fn()
        except FetchError as e:
            log(f"{name} failed: {e}")
            errs.append(f"{name}: {e}")
    if errs and all("404" in e for e in errs):
        raise FetchError("not found on any route - deleted, protected, suspended, or a wrong link/id", 404)
    raise FetchError(" | ".join(errs))


def get_post(tid, hint):
    def via_syndication():
        t = syndication_post(tid)
        if t.get("truncated"):  # recover the long text from a mirror if we can
            try:
                full = mirror_conversation(tid, hint or t.get("author"), 0)["post"]["text"]
                t["text"], t["long"] = full, True
                t.pop("truncated")
            except FetchError as e:
                log("mirror long-text recovery failed:", e)
        t["source"] = "x-embed"
        return t

    def via_fx(retry404=True):
        # /2/status is ~3x faster and far smaller than /2/conversation; only a self-reply (a post inside
        # someone's own thread) needs the conversation call, to say "post 3/7 of a thread"
        p = _fx_post(_fx(f"/2/status/{tid}", retry404)["status"])
        if p.get("replying_to") and (p.get("replying_to") or "").lower() == (p.get("author") or "").lower():
            try:
                ids = [x["id"] for x in fx_conversation(tid, 0)["thread"]]
                if len(ids) > 1 and tid in ids:  # fxtwitter returns only the posts above, so no total
                    p["thread_position"] = ids.index(tid) + 1
            except FetchError as e:
                log("thread position lookup failed:", e)
        p["source"] = "fxtwitter"
        return p

    # A missing post used to cost ~7 s (fx 404, sleep + retry, embed, mirrors). Now: fx once, then the fast embed
    # endpoint; only if both say 404 is fxtwitter retried (its 404s are sometimes spurious), and if that is a 404
    # too, two independent sources agree and the slow mirrors are skipped.
    errs = []
    try:
        return via_fx(retry404=False)
    except FetchError as e:
        log(f"fxtwitter failed: {e}")
        errs.append(f"fxtwitter: {e}")
        fx404 = e.status == 404
    try:
        return via_syndication()
    except FetchError as e:
        log(f"x-embed failed: {e}")
        errs.append(f"x-embed: {e}")
        embed404 = e.status == 404
    if fx404:
        try:
            time.sleep(0.5)
            return via_fx(retry404=False)
        except FetchError as e:
            log(f"fxtwitter retry failed: {e}")
            if e.status == 404 and embed404:
                raise FetchError("not found on any route - deleted, protected, suspended, or a wrong link/id", 404)
    return _chain(("mirror", lambda: dict(mirror_conversation(tid, hint, 0)["post"], source="mirror")),
                  _prior=errs)


def fx_thread(tid, max_fetches=40):
    """The author's whole thread around a post. fxtwitter only returns the post and its ancestors, so
    collect the rest from conversation replies: every post by the same author that replies to a post
    already in the thread (covers chains 1->2->3 and fan-outs where 1/..8/ all reply to the opener).
    Fetch the conversation of the newest thread post until it adds nothing new."""
    c = fx_conversation(tid, 0)
    up = c["thread"] or [c["post"]]
    author = (up[0].get("author") or "").lower()
    pool = {r["id"]: r for r in c["replies"]}
    root = min((p["id"] for p in up), key=int)
    if root != tid:  # read from the middle: the opener's replies hold fan-out siblings
        pool.update({r["id"]: r for r in fx_conversation(root, 0)["replies"]})
    ids, fetched, complete = {p["id"] for p in up}, {tid, root}, True
    for _ in range(max_fetches):
        grew = True
        while grew:
            add = [r for r in pool.values() if r["id"] not in ids and r.get("reply_to_id") in ids
                   and (r.get("author") or "").lower() == author]
            ids.update(r["id"] for r in add)
            grew = bool(add)
        newest = max(ids, key=int)
        if newest in fetched:
            break
        fetched.add(newest)
        pool.update({r["id"]: r for r in fx_conversation(newest, 0)["replies"]})
    else:
        complete = False
    known = {p["id"]: p for p in up}
    posts = sorted((known.get(i) or pool[i] for i in ids), key=lambda r: int(r["id"]))
    out = {"posts": posts, "source": "fxtwitter"}
    if not complete:
        out["note"] = f"stopped after {max_fetches} requests; the thread may continue"
    return out


def get_thread(tid, hint):
    def mirror():
        c = mirror_conversation(tid, hint, 0)
        return {"posts": c["thread"], "source": c["source"], "note": "mirror route shows at most one screen of continuation"}
    return _chain(("fxtwitter", lambda: fx_thread(tid)), ("mirror", mirror))


def get_replies(tid, hint, pages):
    return _chain(("fxtwitter", lambda: fx_conversation(tid, pages)), ("mirror", lambda: mirror_conversation(tid, hint, pages)))


def get_user(handle, n, media_only):
    return _chain(("fxtwitter", lambda: fx_user(handle, n, media_only)), ("mirror", lambda: mirror_user(handle, n, media_only)))


# ------------------------------------------------------------------ media download

def _walk_posts(d):
    roots = [p for k in ("posts", "thread", "replies") if isinstance(d.get(k), list) for p in d[k]]
    if isinstance(d.get("post"), dict):
        roots.append(d["post"])
    if "id" in d and "text" in d:
        roots.append(d)
    for p in roots:
        yield p
        if isinstance(p.get("quote"), dict):
            yield p["quote"]


def save_media(d, folder):
    os.makedirs(folder, exist_ok=True)
    done = set()
    for p in _walk_posts(d):
        if id(p) in done:
            continue
        done.add(id(p))
        for i, m in enumerate(p.get("media") or [], 1):
            src = m.get("url") if m.get("type") == "photo" else m.get("thumb")
            if not src or "twimg.com" not in src:
                continue
            src = re.sub(r"([?&])name=\w+", r"\1name=large", src) if "name=" in src else src + ("&" if "?" in src else "?") + "name=large"
            ext = (re.search(r"format=(\w+)", src) or re.search(r"\.(jpe?g|png|webp)", src) or [None, "jpg"])[1]
            path = os.path.abspath(os.path.join(folder, f"{p.get('author')}_{p['id']}_{i}{'_thumb' if m.get('type') != 'photo' else ''}.{ext}"))
            if not os.path.exists(path):
                try:
                    data = http(src, timeout=40)
                except FetchError as e:
                    log("image failed:", e)
                    continue
                with open(path, "wb") as f:
                    f.write(data)
            m["file"] = path.replace("\\", "/")
    return d


# ------------------------------------------------------------------ markdown output (compact, for LLM context)

def _n(v):
    return f"{v / 1e6:.1f}M" if v >= 1e6 else f"{v / 1e3:.1f}K" if v >= 1e4 else str(v)


def md_post(p, indent="", compact=False):
    """compact: a later post in one author's thread - no author line, self-reply flag or stats."""
    flags = []
    if p.get("reposted_by"):
        flags.append(f"reposted by @{p['reposted_by']}")
    if p.get("replying_to") and not compact:
        flags.append(f"reply to @{p['replying_to']}")
    if p.get("thread_position"):
        flags.append(f"post {p['thread_position']} of a thread - use `thread` for all")
    head = f"**@{p.get('author')}**" + (f" ({p['name']})" if p.get("name") else "") + (f" · {p['created_at']}" if p.get("created_at") else "")
    lines = ([] if compact else [head + (f" [{'; '.join(flags)}]" if flags else "")]) + [p.get("text") or ""]
    if p.get("article"):
        art = p["article"]
        lines += [f"[X Article] {art.get('title') or ''}".rstrip(), "", art.get("text") or "", "", "[end of article]"]
    if p.get("truncated"):
        lines.append("[TRUNCATED: long post; only the first ~280 chars were reachable]")
    for c in p.get("poll") or []:
        lines.append(f"- poll: {c['label']} - {c.get('pct')}%")
    for m in p.get("media") or []:
        desc = m["type"] + (f" {m['duration_s']}s" if m.get("duration_s") else "") + (f" - alt: {m['alt']}" if m.get("alt") else "")
        link = m.get("file") or ("" if BRIEF else m.get("url"))
        lines.append(f"[{desc}]" + (f" {link}" if link else ""))
    if p.get("quote"):
        q = p["quote"]
        qt = q.get("text") or ""
        if BRIEF and len(qt) > 280:
            qt = qt[:240].rstrip() + f" ... [quote cut by --brief; full: {q.get('url') or 'run without --brief'}]"
        lines.append(f"> quoting @{q.get('author')}: " + qt.replace("\n", "\n> "))
    if p.get("community_note"):
        lines.append(f"Community note: {p['community_note']}")
    st = "" if compact else " · ".join(f"{_n(v)} {k}" for k, v in (p.get("stats") or {}).items() if v)
    if not (BRIEF and compact):
        lines.append(p["url"] + (f" ({st})" if st else ""))
    return "\n".join(indent + ln.replace("\n", "\n" + indent) for ln in lines)


def md(cmd, d):
    if cmd == "post":
        return md_post(d)
    if cmd == "thread":
        n = len(d["posts"])
        out = [f"# Thread by @{d['posts'][0]['author']} - {n} post{'s' * (n != 1)}", ""]
        for i, p in enumerate(d["posts"], 1):
            t = (p.get("created_at") or "").split(" ")
            when = f" · {t[3]}" if i > 1 and len(t) > 3 else ""
            out += [f"## {i}/{n}{when}", md_post(p, compact=i > 1), ""]
        return "\n".join(out + ([f"_{d['note']}_"] if d.get("note") else []))
    if cmd == "replies":
        out = []
        if len(d.get("thread") or []) > 1:
            out += [f"_Part of a {len(d['thread'])}-post thread; `thread` shows it all._", ""]
        out += [md_post(d["post"]), "", f"## Replies ({len(d['replies'])} shown{'; more with --pages' if d.get('more') else ''})", ""]
        for r in d["replies"]:
            out += [md_post(r), ""]
        return "\n".join(out)
    if cmd == "user":
        p = d["profile"]
        out = [f"# @{p.get('handle')}" + (f" - {p['name']}" if p.get("name") else "")]
        if p.get("bio"):
            out.append(p["bio"])
        counts = " · ".join(f"{_n(p[k])} {k}" for k in ("followers", "following", "posts") if p.get(k))
        out += [counts, ""] if counts else [""]
        for x in d["posts"]:
            out += [md_post(x), ""]
        return "\n".join(out)
    return json.dumps(d, ensure_ascii=False, indent=1)


def completeness(cmd, d, meta):
    """List what this result is missing, so an agent never presents a partial read as the whole thing."""
    gaps = []
    posts = list(_walk_posts(d))
    if any(p.get("truncated") for p in posts):
        gaps.append("a long post is cut at ~280 chars (full-text routes failed)")
    if d.get("note"):
        gaps.append(d["note"])
    if cmd == "replies" and d.get("more"):
        gaps.append("more replies exist (use --pages)")
    if cmd == "user" and meta.get("requested") and len(d.get("posts") or []) < meta["requested"]:
        gaps.append(f"only {len(d['posts'])} of {meta['requested']} posts found")
    if meta.get("cache") == "stale":
        gaps.append(f"live fetch failed; cached copy {meta['age_s'] // 60} min old")
    return gaps


# ------------------------------------------------------------------ CLI

def doctor():
    checks = [("fxtwitter (primary)", f"{FX}/2/status/20", False),
              ("x-embed (posts fallback)", f"https://cdn.syndication.twimg.com/tweet-result?id=20&token={_syn_token('20')}", False)]
    checks += [(f"mirror {m} (fallback)", m + "/jack", True) for m in MIRRORS]
    ok = 0
    for name, url, br in checks:
        t = time.time()
        try:
            http(url, retries=0, timeout=15, browser=br)
            print(f"ok    {name}  {int((time.time() - t) * 1000)} ms")
            ok += 1
        except FetchError as e:
            print(f"FAIL  {name}  {e}")
    try:
        import bs4  # noqa: F401
        print("ok    beautifulsoup4 (mirror fallback available)")
    except ImportError:
        print("note  beautifulsoup4 not installed: mirror fallback disabled (pip install beautifulsoup4)")
    print(f"cache {CACHE}")
    return 0 if ok else 1


def main(argv=None):
    global VERBOSE, BRIEF
    ap = argparse.ArgumentParser(prog="unroll-x", description="Read public X/Twitter with no login.")
    ap.add_argument("--version", action="version", version=__version__)
    c = argparse.ArgumentParser(add_help=False)
    c.add_argument("--json", action="store_true", help="JSON instead of markdown")
    c.add_argument("--fresh", action="store_true", help="skip the cache")
    c.add_argument("--save-media", metavar="DIR", help="download images and video thumbnails to DIR")
    c.add_argument("--brief", action="store_true", help="shorter output: no media links, no per-post links in threads")
    c.add_argument("-v", "--verbose", action="store_true", help="log routes and fallbacks to stderr")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, hlp in (("post", "one post"), ("thread", "the author's whole thread"), ("replies", "post + replies")):
        p = sub.add_parser(name, parents=[c], help=hlp)
        p.add_argument("target", help="x.com / twitter.com link or post id")
        if name == "replies":
            p.add_argument("--pages", type=int, default=1, help="reply pages (~35 each)")
    p = sub.add_parser("user", parents=[c], help="recent posts from a public account")
    p.add_argument("target", help="@handle or profile link")
    p.add_argument("-n", type=int, default=20, help="number of posts (default 20)")
    p.add_argument("--media-only", action="store_true", help="only posts with images or video")
    sub.add_parser("doctor", help="check which routes work")
    a = ap.parse_args(argv)
    VERBOSE = getattr(a, "verbose", False)
    BRIEF = getattr(a, "brief", False)
    if a.cmd == "doctor":
        return doctor()
    try:
        if a.cmd == "user":
            h = handle_of(a.target)
            data, meta = cached("user", [h.lower(), a.n, a.media_only], a.fresh, lambda: get_user(h, a.n, a.media_only))
        else:
            tid, hint = post_id(a.target), handle_hint(a.target)
            fn = {"post": lambda: get_post(tid, hint), "thread": lambda: get_thread(tid, hint),
                  "replies": lambda: get_replies(tid, hint, a.pages)}[a.cmd]
            data, meta = cached(a.cmd, [tid, getattr(a, "pages", 0)], a.fresh, fn)
        if a.save_media:
            data = save_media(json.loads(json.dumps(data)), a.save_media)
    except FetchError as e:
        msg = str(e)
        if a.json:
            print(json.dumps({"ok": False, "error": msg}))
        else:
            print(f"unroll-x: could not read it - {msg}", file=sys.stderr)
        return 1
    if a.cmd == "user":
        meta["requested"] = a.n
    gaps = completeness(a.cmd, data, meta)
    status = "PARTIAL" if gaps else "COMPLETE"
    if a.json:
        print(json.dumps({"ok": True, "status": status, "gaps": gaps, "meta": meta, "data": data}, ensure_ascii=False, indent=1))
    else:
        src = data.get("source") or (data.get("post") or {}).get("source")
        print(md(a.cmd, data).rstrip())
        print(f"\n---\n{status}" + (": " + "; ".join(gaps) if gaps else "") + f" · via {src}"
              + (" · cached" if meta["cache"] == "hit" else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
