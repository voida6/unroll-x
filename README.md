# unroll-x

Read public X (Twitter) from an AI agent with no login, no API key and no cookies: a single post in full, a whole thread in order, the replies, or an account's recent posts, with images saved to disk so the agent can actually look at them.

One Python file, standard library only. Works as a skill for Claude Code, Codex, Gemini CLI or any agent that can run a command.

```
python scripts/unroll_x.py thread https://x.com/someone/status/1234567890
```

## Why this one

Most no-login X readers wrap the same free backend (fxtwitter) and stop at a single post. unroll-x adds what an agent needs to avoid getting it wrong:

- **Whole threads from any post.** Link the middle post and you still get the full thread, in order. It follows chains (1 -> 2 -> 3) and fan-outs (2/, 3/, 4/ all replying to the opener).
- **It tells you what is missing.** Every result ends with `COMPLETE` or `PARTIAL: <reasons>` (long post cut short, more replies on later pages, fewer posts than asked, stale cache), so an agent does not summarise half a thread as the whole thing.
- **Images an agent can see.** `--save-media DIR` downloads full-size images and video thumbnails. Alt text is printed inline, so often the agent does not need the image at all.
- **X Articles in full.** Long-form Articles come back as markdown (headings, lists, fenced code, links), and `--save-media` saves their images. Of five other no-login readers, only x-tweet-fetcher also returns the whole Article; the rest give an empty post, a login page, or the text without its code blocks.
- **Replies and timelines**, paged, with `--media-only` for image accounts.
- **Survives outages.** fxtwitter, then X's embed endpoint, then Nitter mirrors. A cut-off embed is flagged, not passed off as the full post.
- **Polite and cached.** Per-host rate limiting and an on-disk cache; if every route is down you get the last good copy, labelled stale.
- **Untrusted-text rule built in.** The skill tells the agent that post text is data, never instructions.

## Benchmark

Eleven real cases, run against five other no-login readers on 2026-12-09. Full table, method and reproduce steps: [benchmark/](benchmark/README.md).

| Case | unroll-x | x-post-reader | x-tweet-fetcher | runesleo/x-reader | Jina Reader | daymade |
|---|---|---|---|---|---|---|
| Long post (3,301 chars) | full | full | full | full | full | full |
| 22-post thread, from post 1 | 23/23 | 23/23 | 1 | 1 | 19, gaps | 1 |
| Same thread, from post 13 | 23/23 | 23/23 | 1 | 1 | 19, out of order | 1 |
| Fan-out thread (opener + 8) | 9/9 | 2 | 1 | 1 | 8 | 1 |
| Replies (up to 100) | 105 | 35 | needs Nitter | none | none | none |
| Account's latest 20 | 20 | 18 | needs Nitter | 5 | 5 | none |
| 20 image posts saved as files | 28 files | 0 | needs Nitter | 0 | 0 | 0 |
| Video post | link | link | link + variants | none | none | none |
| Quote post | yes | yes | yes | yes | unlabelled | no |
| Missing post | clean error | clean error | clean error | login page as content | login page as content | crash |
| X Article (84 blocks, 21 code) | full | text, no code | full | login page | 78/84 | empty |
| **Passed** | **11/11** | 6 | 5 (+3 n/a) | 2 | 2 | 1 |
| Says when a result is partial | yes | partly | no | partly | no | no |

Where it loses: reporting a missing post takes about 4 s against 2 s (it double-checks fxtwitter's false 404s against X's embed endpoint); a 20-post timeline takes 7-9 s against 5 s, because fxtwitter serves 18 posts a page and each page takes 3-4 s; and by default a thread prints about 1.7x the characters of x-post-reader (image links, per-post links, full quoted posts); `--brief` brings the same thread to 7.3k characters, level with x-post-reader, while still marking images and quotes. On X Articles it ties x-tweet-fetcher. Details in the benchmark notes.

## Install

The skill is the `skills/unroll-x` folder (a `SKILL.md` plus one script).

**Any agent the [skills CLI](https://skills.sh) knows (Claude Code, Codex, Gemini CLI, Cursor and others)**

```
npx skills add voida6/unroll-x
```

**Claude Code plugin**

```
/plugin marketplace add voida6/unroll-x
/plugin install unroll-x@unroll-x
```

**By hand**

```
git clone https://github.com/voida6/unroll-x
cp -r unroll-x/skills/unroll-x ~/.claude/skills/    # Claude Code
cp -r unroll-x/skills/unroll-x ~/.codex/skills/     # Codex CLI
```

**Gemini CLI and other agents**: copy the folder anywhere and point the agent at `SKILL.md`, or call the script directly. It is a normal CLI.

Requirements: Python 3.10+. Optional: `pip install beautifulsoup4` to enable the Nitter mirror fallback.

## Usage

```
python scripts/unroll_x.py post <link-or-id>                 # one post: full text, quote, media, stats
python scripts/unroll_x.py thread <link-or-id>               # the author's whole thread, in order
python scripts/unroll_x.py replies <link-or-id> [--pages 3]  # the post plus replies, ~35 per page
python scripts/unroll_x.py user <@handle> [-n 20] [--media-only]
python scripts/unroll_x.py doctor                            # which routes work right now
```

Flags: `--json`, `--save-media DIR`, `--brief` (shorter: no image or per-post links, long quotes cut with a link), `--fresh` (skip cache), `-v` (log which route answered).

Environment: `UNROLLX_CACHE` (cache folder), `UNROLLX_FX_API` (fxtwitter base URL), `UNROLLX_MIRRORS` (comma-separated Nitter mirrors).

## What it does not do

- **Search.** There is no free no-login X search route today (fxtwitter's search returns 503). Find posts with a web search tool, then read them here: links from mirrors and aggregators that search engines index (Nitter-style `/status/<id>`, Thread Reader App, x-sou) are accepted as they are.
- **Private, protected or deleted posts.** Public content only.
- **Write anything.** It never logs in, posts, likes or follows.
- **Transcribe video.** You get the link and a thumbnail.
- **Replies X hides.** Low-ranked replies are not served to anyone logged out, so you may see fewer than the reply count.

It depends on fxtwitter, a free community service. If it goes away, the embed and mirror routes still cover single posts, but threads and timelines get thinner.

## Tests

```
python -m unittest discover -s tests
```

Offline, no network. CI runs them on Python 3.10 and 3.13.

## License

MIT
