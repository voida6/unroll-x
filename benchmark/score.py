"""Score raw outputs. Usage: py -I -X utf8 score.py <bench_root>"""
import difflib
import glob
import json
import re
import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
raw = root / "raw"
truth = Path(__file__).resolve().parent / "truth"
TOOLS = ["ours", "jina", "runesleo", "xtf", "xpost", "daymade"]
CASES = [f"C{i}" for i in range(1, 12)]

runs = {}
for l in (root / "harness" / "runs.jsonl").read_text(encoding="utf-8").splitlines():
    r = json.loads(l)
    runs[(r["tool"], r["case"])] = r


def out(t, c):
    s = (raw / t / f"{c}.txt").read_text(encoding="utf-8", errors="replace")
    return s.split("\n\n=== STDERR ===")[0]


def stderr(t, c):
    s = (raw / t / f"{c}.txt").read_text(encoding="utf-8", errors="replace")
    return s.split("\n\n=== STDERR ===")[1] if "=== STDERR ===" in s else ""


def norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def mk(text):
    return norm(text)[:35]


res = {t: {} for t in TOOLS}


def put(t, c, passed, measure, note=""):
    r = runs.get((t, c), {})
    res[t][c] = {"pass": passed, "measure": measure,
                 "seconds": r.get("seconds"), "note": note}


NA_NITTER = "N/A: replies/timeline need a self-hosted Nitter (or browser driver); not run"
NOFEAT = "no such feature (not run)"

# ---------------- truth ----------------
t1 = json.loads((truth / "C1.json").read_text(encoding="utf-8"))["tweet"]["text"]
n1 = norm(t1)
thr = json.loads((truth / "C2.json").read_text(encoding="utf-8"))["thread"]
mk2 = [mk(s["text"]) for s in thr]  # 22 numbered + 1 follow-up
# C4 reference: opener + numbered posts, taken from our tool's output (consecutive 1/..9/ numbering is self-checking)
# frozen first run of unroll-x (opener + 1/..9/, hand-checked), so later format changes cannot move the reference
o4 = (truth / "C4-reference.txt").read_text(encoding="utf-8", errors="replace")
secs = re.split(r"^## \d+/\d+\n", o4, flags=re.M)[1:]
mk4 = []
for s in secs:
    body = s.split("\n", 1)[1]  # drop author line
    mk4.append(mk(body))
# mk4[0]=opener, mk4[1..8]= "1/".."8/", mk4[9]= "9/" (author's reply to a reply)


def c1_measure(text):
    nt = norm(text)
    sm = difflib.SequenceMatcher(None, n1, nt, autojunk=False)
    got = sum(b.size for b in sm.get_matching_blocks())
    frac = got / len(n1)
    tail = n1[-50:] in nt
    return frac, tail


def posts_found(text, marks):
    nt = norm(text)
    pos = [nt.find(m) for m in marks]
    found = [p for p in pos if p >= 0]
    inorder = found == sorted(found)
    return len([p for p in pos if p >= 0]), inorder, pos


for t in TOOLS:
    # ---- C1
    o = out(t, "C1")
    frac, tail = c1_measure(o)
    chars = round(frac * len(t1))
    ok = frac >= 0.98 and tail
    put(t, "C1", ok, f"{chars}/{len(t1)} body chars ({frac:.1%}), tail present: {'yes' if tail else 'no'}; output {len(o)} chars",
        "")
    res[t]["C1"]["output_chars"] = len(o)
    # ---- C2 / C3
    for c in ("C2", "C3"):
        o = out(t, c)
        n, inorder, pos = posts_found(o, mk2)
        n22 = len([p for p in pos[:22] if p >= 0])
        followup = pos[22] >= 0
        ok = n22 == 22 and inorder
        put(t, c, ok, f"{n22}/22 numbered posts{' + follow-up' if followup else ''}, in order: {'yes' if inorder else 'no'}; output {len(o)} chars", "")
        res[t][c]["output_chars"] = len(o)
    # ---- C4
    o = out(t, "C4")
    n, inorder, pos = posts_found(o, mk4)
    core = len([p for p in pos[:9] if p >= 0])
    extra = pos[9] >= 0 if len(pos) > 9 else False
    ok = core == 9 and inorder
    put(t, "C4", ok, f"{core}/9 (opener + 1/..8/){' + 9/ post' if extra else ''}, in order: {'yes' if inorder else 'no'}", "")

# ---- C5
o = out("ours", "C5")
ids = set(re.findall(r"^https://x\.com/[A-Za-z0-9_]+/status/(\d+) \(", o, flags=re.M))
ids.discard("2109361546505966046")
put("ours", "C5", len(ids) >= 100, f"{len(ids)} distinct replies (cap 100; --pages 3)", "output says 'PARTIAL: more replies exist (use --pages)'")
o = out("xpost", "C5")
ids = set(re.findall(r"^@\w+ \((\d+)\)", o, flags=re.M))
ids.discard("2109361546505966046")
put("xpost", "C5", False, f"{len(ids)} distinct replies (--count 100)",
    "one page only; prints '(more available: --cursor ...)' but the CLI has no --cursor flag (argparse: unrecognized arguments), so paging is impossible from the CLI")
o = out("jina", "C5")
convo = o.split("## Conversation", 1)[-1]
bul = [b for b in re.findall(r"^\*   ", convo, flags=re.M)]
put("jina", "C5", False, f"{max(len(bul) - 1, 0)} replies (Conversation section empty; guest page shows none)", "no replies in the guest-rendered post page")
put("runesleo", "C5", False, "0 replies", "no replies feature (single URL reader)")
put("xtf", "C5", None, "n/a", NA_NITTER)
put("daymade", "C5", False, "0 replies", "SKILL: 'replies is a count, not the reply thread'")

# ---- C6
o = out("ours", "C6")
ids = set(re.findall(r"^https://x\.com/[A-Za-z0-9_]+/status/(\d+) \(", o, flags=re.M))
rp = len(re.findall(r"\[reposted", o))
put("ours", "C6", len(ids) >= 20, f"{len(ids)} posts (of 20 requested; {rp} are reposts)", "first call took ~20 s")
o = out("xpost", "C6")
ids = set(re.findall(r"^@\w+ \((\d+)\)", o, flags=re.M))
put("xpost", "C6", False, f"{len(ids)} posts (of 20 requested)", "returned 18 for --count 20; newest 2130430880464470440 same as ours")
o = out("jina", "C6")
ids = set(re.findall(r"https://x\.com/NASA/status/(\d+)", o))
put("jina", "C6", False, f"{len(ids)} posts (guest profile page, includes an old pinned post)", "profile boilerplate + login links; no 20-post timeline")
o = out("runesleo", "C6")
d = json.loads(o)
ids = set(re.findall(r"https://x\.com/NASA/status/(\d+)", d["content"]))
put("runesleo", "C6", False, f"{len(ids)} posts (via Jina fallback, fetch_method jina)", "profile URL falls to Jina tier; no timeline feature")
put("xtf", "C6", None, "n/a", NA_NITTER)
put("daymade", "C6", False, "0 posts", NOFEAT + "; SKILL has no timeline")

# ---- C7
files = [f for f in glob.glob(str(raw / "ours" / "C7-media" / "*")) if Path(f).is_file()]
good = 0
for f in files:
    b = open(f, "rb").read(12)
    if b[:3] == b"\xff\xd8\xff" or b[:8] == b"\x89PNG\r\n\x1a\n":
        good += 1
o = out("ours", "C7")
nposts = len(set(re.findall(r"^https://x\.com/[A-Za-z0-9_]+/status/(\d+) \(", o, flags=re.M)))
put("ours", "C7", good >= 20, f"{good} local image files (valid JPEG/PNG) from {nposts} posts", "includes video thumbnails (_thumb) and multi-photo posts")
o = out("xpost", "C7")
ids = set(re.findall(r"^@\w+ \((\d+)\)", o, flags=re.M))
put("xpost", "C7", False, f"0 local files ({len(ids)} media posts listed)", "URL-only: `media` command prints post text; no image URLs even printed in the listing" if "pbs.twimg.com" not in o else "URL-only")
put("jina", "C7", False, "0 local files", "URL-only (image URLs in markdown)")
put("runesleo", "C7", False, "0 local files", NOFEAT)
put("xtf", "C7", None, "n/a", NA_NITTER)
put("daymade", "C7", False, "0 local files", "images only downloaded for X Articles via fetch_article.py (needs twitter-cli + Jina); not applicable to posts")

# ---- C8
VID = re.compile(r"video\.twimg\.com|\.mp4|\.m3u8")
THUMB = re.compile(r"amplify_video_thumb|ext_tw_video_thumb|_thumb|video_thumb")
for t in TOOLS:
    o = out(t, "C8")
    v = bool(VID.search(o))
    th = bool(THUMB.search(o))
    ok = v or th
    note = ""
    if t == "runesleo":
        note = "media_status says 'present' but no URL returned in content or media_url (null)"
    if t == "jina":
        note = "no video, no thumbnail in the guest-rendered page"
    if t == "daymade":
        note = "text-only snippet per SKILL; the API response has media but the documented command prints only text"
    put(t, "C8", ok, f"video URL: {'yes' if v else 'no'}, thumbnail: {'yes' if th else 'no'}", note)

# ---- C9
Q = "visual reading of Karpathy"
for t in TOOLS:
    o = out(t, "C9")
    has = Q.lower() in o.lower()
    labelled = bool(re.search(r"quot", o, flags=re.I))
    note = ""
    if t == "jina":
        note = "text appears only as an unlabelled item in the Conversation list"
    if t == "daymade":
        note = "documented snippet prints only tweet.text; quoted post not shown"
    if t == "runesleo":
        note = "appended as '[Quoted post by @rileybrown]'; quote_status 'media_unread'"
    put(t, "C9", has, f"quoted text returned: {'yes' if has else 'no'}{', labelled as quote' if (has and labelled) else (', unlabelled' if has else '')}", note)

# ---- C10 (judged on rc + content)
c10 = {
    "ours": (True, "clean error, exit 1: 'could not read it - not found on any route - deleted, protected, suspended, or a wrong link/id'", ""),
    "jina": (False, "rc 0, 1,910 chars of login-wall boilerplate; only signal is page Title 'Post Not Found - X | 404 Error'",
             "no machine-readable error; an agent must notice the title"),
    "runesleo": (False, "rc 0, returned 779 chars of the X login page ('Continue with Google ...') as if content (fetch_method x_article_jina)",
                 "garbage returned as a successful read; no error"),
    "xtf": (True, "clean error, exit 1: JSON {error_code: 'not_found'}", ""),
    "xpost": (True, "clean error, exit 1: 'all tweet sources failed' with 404s listed", "message is noisy (vxtwitter JSON-decode error) but unambiguous"),
    "daymade": (False, "documented snippet crashes: TypeError 'NoneType' not subscriptable (traceback); the 404 JSON from curl is swallowed by the pipe",
                "raw curl returns {code:404,NOT_FOUND}; the failure is in the SKILL's own python one-liner"),
}
for t, (p, m, n) in c10.items():
    put(t, "C10", p, m, n)

def _strings(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from _strings(v)
    elif isinstance(x, list):
        for v in x:
            yield from _strings(v)


# ---- C11 X Article: every text block (paragraphs, headings, list items), every code block, and the cover image
art = json.loads((truth / "C11.json").read_text(encoding="utf-8"))["status"]["article"]
mk11 = [mk(b["text"]) for b in art["content"]["blocks"] if b["type"] != "atomic" and len(norm(b["text"])) >= 8]
code11 = []
for e in art["content"]["entityMap"]:
    v = e.get("value", e)
    if v.get("type") == "MARKDOWN":
        body = v["data"]["markdown"].strip().strip("`")
        body = body.split("\n", 1)[1] if "\n" in body else body  # drop ```lang line
        code11.append(mk(body))
cover = art["cover_media"]["media_info"]["original_img_url"].rsplit("/", 1)[-1].split(".")[0]
for t in TOOLS:
    o = out(t, "C11")
    try:  # JSON printers: score the decoded strings, not escaped "\n" sequences
        o = "\n".join(_strings(json.loads(o)))
    except ValueError:
        pass
    o = re.sub(r"\]\([^)\s]*\)", "]", o)  # drop markdown link targets so linked words match
    no, at, n, inorder = norm(o), 0, 0, True
    for m in mk11:  # sequential: each block must appear after the previous one found
        i = no.find(m, at)
        if i < 0:
            inorder = inorder and m not in no
            continue
        n, at = n + 1, i + len(m)
    nc = sum(1 for m in code11 if m and m in norm(o))
    cv = cover in out(t, "C11")
    ok = n >= 0.98 * len(mk11) and inorder and nc == len(code11)
    put(t, "C11", ok, f"{n}/{len(mk11)} text blocks{' in order' if inorder else ' OUT OF ORDER'}, {nc}/{len(code11)} code blocks, cover image link: {'yes' if cv else 'no'}; output {len(out(t, 'C11'))} chars", "")
    res[t]["C11"]["output_chars"] = len(out(t, "C11"))
res["daymade"]["C11"]["note"] = "documented snippet prints tweet.text, which is empty for an Article; the SKILL describes tweet.article.content.blocks in prose but gives no command"

# ---- fill: single-post tools on thread cases get notes
for t in ("runesleo", "xtf", "daymade"):
    for c in ("C2", "C3", "C4"):
        res[t][c]["note"] = "single-post reader: returns only the URL's own post; no thread unroll"
res["runesleo"]["C2"]["note"] += "; sets extra.thread_marker=true (signals more posts exist)"
res["runesleo"]["C3"]["note"] += "; sets extra.thread_marker=true"
res["runesleo"]["C4"]["note"] += "; sets extra.thread_marker=true"
res["xpost"]["C4"]["note"] = "fxtwitter /2/thread returns only 2 posts for a fan-out (opener + 1/); xpost does not read the conversation for thread"
for c in ("C2", "C3"):
    res["jina"][c]["note"] = "guest page lists a few conversation posts only"
    res["xpost"][c]["note"] = "uses /2/thread"
res["jina"]["C4"]["note"] = "guest page shows opener + a few conversation items"

# signals of partial/truncation
signals = {
    "ours": "yes: footer 'COMPLETE' / 'PARTIAL: more replies exist (use --pages)'",
    "jina": "no (HTTP 200 + boilerplate; truncation invisible)",
    "runesleo": "partial: extra.thread_marker / quote_status / media_status flags, no count of missing posts",
    "xtf": "no (JSON has no is_partial for posts; error_code only on failure)",
    "xpost": "partial: prints '(more available: --cursor ...)' for replies/timeline, but the flag does not exist",
    "daymade": "no",
}

json.dump({"date": __import__("datetime").date.today().isoformat(), "tools": res, "partial_signals": signals}, open(root / "results.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print(json.dumps({t: {c: (res[t][c]["pass"], res[t][c]["measure"]) for c in CASES} for t in TOOLS}, ensure_ascii=False, indent=1))
