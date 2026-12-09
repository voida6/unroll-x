"""Benchmark runner. Usage: py -I run_bench.py <bench_root> [tool ...] [case ...]  (e.g. ours C11)
Runs every (tool, case) once, ~1s apart, saves raw output + timing to <root>/raw and <root>/harness/runs.jsonl.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

root = Path(sys.argv[1]).resolve()
only = {a for a in sys.argv[2:] if not a.startswith("C")}
only_cases = {a for a in sys.argv[2:] if a.startswith("C")}
comp = root / "competitors"
raw = root / "raw"
OURS = str(Path(__file__).resolve().parent.parent / "skills" / "unroll-x" / "scripts" / "unroll_x.py")
VPY = str(comp / "x-reader-venv" / "v" / "Scripts" / "python.exe")
XTF = str(comp / "x-tweet-fetcher" / "scripts" / "fetch_tweet.py")
XPOST = str(comp / "x-post-reader" / "scripts" / "xpost.py")
RUN_DIR = root / "harness" / "run-cwd"
RUN_DIR.mkdir(parents=True, exist_ok=True)

U = {
    "C1": "https://x.com/karpathy/status/2109361546505966046",
    "C2": "https://x.com/ramez/status/2123944723492782408",
    "C3": "https://x.com/ramez/status/2123944755180757336",
    "C4": "https://x.com/AhmedHeaklAI/status/2124869402634129901",
    "C5": "https://x.com/karpathy/status/2109361546505966046",
    "C6": "https://x.com/NASA",
    "C7": "https://x.com/NASA",
    "C8": "https://x.com/karpathy/status/2125779541952246039",
    "C9": "https://x.com/rileybrown/status/2109427382926844165",
    "C10": "https://x.com/jack/status/1999999999999999999",
    "C11": "https://x.com/dabit3/status/2009131298250428923",
}
ids = {k: v.rsplit("/", 1)[-1] for k, v in U.items()}
users = {k: v.split("/")[3] for k, v in U.items()}
CASES = list(U)

DAY_PY = ("import json,sys; t=json.load(sys.stdin)['tweet']; print(t['created_at']); print(t['text'])")


def media_dir(tool):
    d = raw / tool / "C7-media"
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


def cmds(tool, c):
    u = U[c]
    if tool == "ours":
        base = [sys.executable, "-I", OURS]
        if c in ("C1", "C8", "C9", "C10", "C11"):
            return base + ["post", u, "--fresh"]
        if c in ("C2", "C3", "C4"):
            return base + ["thread", u, "--fresh"]
        if c == "C5":
            return base + ["replies", u, "--fresh", "--pages", "3"]
        if c == "C6":
            return base + ["user", "@NASA", "--fresh", "-n", "20"]
        if c == "C7":
            return base + ["user", "@NASA", "--fresh", "-n", "20", "--media-only", "--save-media", media_dir(tool)]
    if tool == "jina":
        return ["curl", "-sS", "-L", "-m", "90", "https://r.jina.ai/" + u]
    if tool == "runesleo":
        # README: x-reader <url> --json  (agent needs the full payload; default prints a 200-char preview)
        if c in ("C5", "C7"):
            return None  # no replies / media-download feature; profile URL handled in C6 only
        return [VPY, "-I", "-X", "utf8", "-m", "x_reader.cli", u, "--json"]
    if tool == "xtf":
        if c in ("C5", "C6", "C7"):
            return "NA"  # replies / timeline need a self-hosted Nitter (or browser driver)
        return [sys.executable, "-I", "-X", "utf8", XTF, "--url", u]
    if tool == "xpost":
        base = [sys.executable, "-I", XPOST]
        if c in ("C1", "C8", "C9", "C10", "C11"):
            return base + ["tweet", u]
        if c in ("C2", "C3", "C4"):
            return base + ["thread", u]
        if c == "C5":
            return base + ["replies", u, "--count", "100"]
        if c == "C6":
            return base + ["timeline", "NASA", "--count", "20"]
        if c == "C7":
            return base + ["media", "NASA", "--count", "20"]
    if tool == "daymade":
        if c in ("C5", "C6", "C7"):
            return None  # SKILL: replies is a count only; no timeline; images only for X Articles
        u2 = "https://api.fxtwitter.com/" + users[c] + "/status/" + ids[c]
        return ["curl", "-sS", "--max-time", "20", u2]  # piped to DAY_PY below
    return None


TOOLS = ["ours", "jina", "runesleo", "xtf", "xpost", "daymade"]
out = root / "harness" / "runs.jsonl"
env = dict(os.environ)
env["UNROLLX_CACHE"] = str(root / "cache")
env["INBOX_FILE"] = str(RUN_DIR / "inbox.json")
env["PYTHONIOENCODING"] = "utf-8"
env["PYTHONUTF8"] = "1"
for t in TOOLS:
    if only and t not in only:
        continue
    (raw / t).mkdir(parents=True, exist_ok=True)
    for c in CASES:
        if only_cases and c not in only_cases:
            continue
        cmd = cmds(t, c)
        rec = {"tool": t, "case": c}
        rp = raw / t / f"{c}.txt"
        if cmd == "NA" or cmd is None:
            rec.update(skipped=("N/A (needs self-hosted Nitter)" if cmd == "NA" else "no such feature"))
            rp.write_text("[not run: %s]\n" % rec["skipped"], encoding="utf-8")
        else:
            t0 = time.time()
            try:
                p = subprocess.run(cmd, capture_output=True, cwd=str(RUN_DIR), env=env, timeout=300)
                so, se, rc = p.stdout, p.stderr, p.returncode
                if t == "daymade" and rc == 0:
                    p2 = subprocess.run([sys.executable, "-I", "-X", "utf8", "-c", DAY_PY], input=so, capture_output=True, timeout=30)
                    so = p2.stdout if p2.returncode == 0 else so + b"\n[SKILL snippet failed]\n" + p2.stderr
                    rc = p2.returncode
            except subprocess.TimeoutExpired:
                so, se, rc = b"", b"TIMEOUT 300s", 124
            dt = time.time() - t0
            rec.update(seconds=round(dt, 2), rc=rc, cmd=" ".join(cmd), stdout_chars=len(so.decode("utf-8", "replace")))
            rp.write_bytes(so + (b"\n\n=== STDERR ===\n" + se[-3000:] if se else b""))
            time.sleep(1.2)
        with out.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(t, c, rec.get("seconds"), rec.get("rc"), rec.get("skipped", ""), flush=True)
