# Benchmark: no-login X readers for agents

Run on 2026-12-09 (Melbourne, about 12:00; unroll-x column and C11 re-run about 13:00 after the `post` speed-up), one run per tool per case, about one request a second. Every tool was used the way its own README or SKILL.md says. All tools except Jina sit on the same free backend (fxtwitter), so this measures what each tool does with it, not different data.

Cells: verdict, measured value, wall-clock seconds, and `out` = characters printed (a proxy for token cost).

| Case | unroll-x | Jina r.jina.ai | runesleo/x-reader | ythx-101/x-tweet-fetcher | escape9th/x-post-reader | daymade twitter-reader |
|---|---|---|---|---|---|---|
| C1 long post (body chars of 3,301) | PASS 3301 chars, out 6541 0.6s | PASS 3301 chars, out 3507 0.5s | PASS 3301 chars, out 7190 4.2s | PASS 3301 chars, out 6831 0.9s | PASS 3301 chars, out 6520 0.6s | PASS 3301 chars, out 3333 0.5s |
| C2 22-post thread from first post | PASS 22/22+fu, out 12746 2.7s | FAIL 19/22+fu, out 7107 6.5s | FAIL 1/22, out 1135 4.1s | FAIL 1/22, out 782 0.7s | PASS 22/22+fu, out 7322 1.3s | FAIL 1/22, out 310 0.5s |
| C3 same thread from post 13 | PASS 22/22+fu, out 12746 3.0s | FAIL 19/22+fu, out of order, out 6791 4.8s | FAIL 1/22, out 1104 3.8s | FAIL 1/22, out 743 0.7s | PASS 22/22+fu, out 7322 2.1s | FAIL 1/22, out 280 0.7s |
| C4 fan-out thread (opener + 8) | PASS 9/9 +9/ 2.2s | FAIL 8/9 7.2s | FAIL 1/9 4.3s | FAIL 1/9 0.7s | FAIL 2/9 1.4s | FAIL 1/9 0.5s |
| C5 replies to C1 (distinct, cap 100) | PASS 105 replies 5.8s | FAIL 0 replies 0.4s | FAIL 0 replies | N/A (needs Nitter) | FAIL 35 replies 5.0s | FAIL 0 replies |
| C6 @NASA latest 20 | PASS 20/20 7.8s | FAIL 5/20 0.5s | FAIL 5/20 1.8s | N/A (needs Nitter) | FAIL 18/20 5.0s | FAIL 0/20 |
| C7 20 image posts as local files | PASS 28 files 12.9s | FAIL 0 files 0.5s | FAIL 0 files | N/A (needs Nitter) | FAIL 0 files 1.4s | FAIL 0 files |
| C8 video post | PASS video 0.6s | FAIL none 6.3s | FAIL none 3.7s | PASS video+thumb 0.8s | PASS video 0.6s | FAIL none 0.5s |
| C9 quote post | PASS text labelled 0.6s | PASS text unlabelled 4.0s | PASS text labelled 3.9s | PASS text labelled 0.8s | PASS text labelled 0.6s | FAIL no quote text 0.5s |
| C10 nonexistent post | PASS clean error 4.2s | FAIL 200 + login boilerplate 2.4s | FAIL login page as content 6.4s | PASS clean error (not_found) 2.1s | PASS clean error 10.1s | FAIL snippet crashes (TypeError) 2.0s |
| C11 X Article (84 text blocks, 21 code blocks) | PASS 84/84 + 21/21 code, out 27910 0.6s | FAIL 78/84, 21/21 code 4.1s | FAIL login page (0/84) 7.3s | PASS 84/84 + 21/21 code, out 28325 0.6s | FAIL 84/84, 0/21 code 0.8s | FAIL empty (0/84) 0.7s |

## Re-run 2026-12-10

Same harness, same cases, one sequential pass a day later (about 14:00 Melbourne, 7 minutes for all 66 runs). `results.json` in this folder is this run.

| Tool | 2026-12-09 | 2026-12-10 | What changed |
|---|---|---|---|
| unroll-x | 11/11 | 11/11 | Live data only: @NASA 20 posts had 8 reposts (was 10), C7 saved 30 image files (was 28). |
| x-post-reader | 6/11 | 6/11 | C6 timeline crashed on a fxtwitter 404 (0 posts, was 18); x-post-reader does not retry, so the timeline fails whenever fxtwitter gives one of its false 404s. Still a FAIL either way. |
| x-tweet-fetcher | 5/11 (3 N/A) | 5/11 (3 N/A) | No change. |
| Jina r.jina.ai | 2/11 | 3/11 | X's logged-out page now carries more of the conversation: C11 Article passes (84/84, was 78/84), threads 20/22 (was 19/22), fan-out 9/9 but out of order. Output tripled (22k characters for the C2 thread). |
| runesleo/x-reader | 2/11 | 2/11 | No change in verdicts; every case was 3-10x slower (C1 45 s, was 4.2 s). |
| daymade twitter-reader | 1/11 | 1/11 | No change. |

Timings for unroll-x in this pass, in seconds (2026-12-09 in brackets): C1 7.8 (0.6), C2 5.4 (2.7), C3 4.5 (3.0), C4 4.4 (2.2), C5 6.2 (5.8), C6 13.2 (7.8), C7 4.2 (12.9), C8 1.1 (0.6), C9 0.7 (0.6), C10 5.5 (4.2), C11 3.3 (0.6). Most of this pass was slower: fxtwitter was slow at the time (runesleo, on the same backend, slowed far more). Re-running C1 and C11 alone a few minutes later gave 0.66 s and 0.65 s, so the 7.8 s single post was the backend, not a change in unroll-x - but it is the number this pass measured. The single-call tools (x-tweet-fetcher, daymade, x-post-reader on single posts) stayed at 0.5-1 s, so on a slow-backend day unroll-x's extra calls cost more than theirs.

The ranking held: unroll-x is still the only tool to pass every case, and Jina's gain comes from X serving more to logged-out readers, which can change again.

## Cases

| | What | Link |
|---|---|---|
| C1 | Long post (3,301 chars) | https://x.com/karpathy/status/2109361546505966046 |
| C2 | 22-post thread, from the first post | https://x.com/ramez/status/2123944723492782408 |
| C3 | Same thread, from post 13 | https://x.com/ramez/status/2123944755180757336 |
| C4 | Fan-out thread (1/..8/ all reply to the opener) | https://x.com/AhmedHeaklAI/status/2124869402634129901 |
| C5 | Replies to C1, up to 100 | as C1 |
| C6 | @NASA, latest 20 posts | https://x.com/NASA |
| C7 | @NASA, 20 image posts saved as files | https://x.com/NASA |
| C8 | Video post | https://x.com/karpathy/status/2125779541952246039 |
| C9 | Quote post | https://x.com/rileybrown/status/2109427382926844165 |
| C10 | Post that does not exist | https://x.com/jack/status/1999999999999999999 |
| C11 | X Article (long-form, code blocks, cover image) | https://x.com/dabit3/status/2009131298250428923 |

## Scoring

- C1: normalised (lowercase alphanumeric) match of the full text from fxtwitter, including the last 50 characters.
- C2, C3: the first 35 normalised characters of each of the 23 posts from fxtwitter's `/2/thread` must appear, in order.
- C4: fxtwitter's thread endpoint returns only 2 posts for a fan-out, so the reference is the opener plus the consecutively numbered 1/..8/ posts (and the author's 9/ reply) from a hand-checked run, kept in `truth/C4-reference.txt`.
- C5: distinct replies returned. C6: posts returned (reposts count, as the profile shows them). C7: valid JPEG/PNG files on disk.
- C10: pass means a clear error, not a login page or crash reported as a successful read.
- C11: reference is fxtwitter's Draft.js article (`truth/C11.json`). Pass needs at least 98% of the 84 text blocks (first 35 normalised characters each, in order) and all 21 code blocks. Markdown link targets are dropped and JSON output is decoded before matching, so formatting does not count against anyone.

## Where unroll-x loses

- **Missing posts are slower to report.** 4.2 s, against 2.1 s for x-tweet-fetcher: unroll-x checks X's embed endpoint and retries fxtwitter once (fxtwitter gives false 404s for real posts) before saying not found. It skips the Nitter mirrors when both agree; before that change it took 7.2 s.
- **Timelines are slow.** fxtwitter returns 18 items a page and ignores `count`, so 20 posts takes two pages. unroll-x took 8-27 s across runs (fxtwitter answers in 1-10 s a call depending on the hour); x-post-reader took 5 s but stopped at 18. After v0.1.0 the profile header comes from the timeline posts instead of a separate call, so 20 posts is two calls, not three: 7.5-9.2 s on 2026-12-09 (12.5-18.4 s for the old code in the same runs).
- **Output size.** By default a 23-post thread prints 12.7k characters against x-post-reader's 7.3k: unroll-x includes image links, the link to every post, and the full text of quoted posts (4.7k of it here). With `--brief` (added after this run) the same thread is 7.3k characters.
- **X Articles: a tie, not a win.** x-tweet-fetcher also returns the full Article (as one JSON text field plus image list). unroll-x's edge there is markdown structure (headings, lists, fenced code) and `--save-media` for the Article's images.
- **Single posts used to be slower** (1.3 s in the first run); `post` now makes one light call and matches the one-call tools at about 0.6 s.
- **Video.** x-tweet-fetcher returns every bitrate variant plus a thumbnail; unroll-x gives one video link (and the thumbnail with `--save-media`).

## Competitor problems seen (so the table is not misread)

- runesleo/x-reader and x-tweet-fetcher crash with `UnicodeEncodeError` when output is piped on Windows with the default cp1252 locale; the numbers above use `-X utf8`. runesleo returned X's login page as a successful read on C10.
- x-post-reader suggests `--cursor` for more replies, but the CLI has no such option, so replies stop at 35.
- daymade's no-key path (fxtwitter curl plus a one-liner, as its SKILL.md shows) prints text only and crashes on a missing post. Its other scripts need a Jina API key.
- Jina's anonymous reader returns a logged-out page: part of the conversation, out of order from a middle post, no replies, 5 timeline posts, and HTTP 200 for a missing post.

## Reproduce

```
# from this folder
git clone --depth 1 https://github.com/runesleo/x-reader competitors/x-reader
git clone --depth 1 https://github.com/ythx-101/x-tweet-fetcher competitors/x-tweet-fetcher
git clone --depth 1 https://github.com/escape9th/x-post-reader competitors/x-post-reader
python -m venv competitors/x-reader-venv/v && competitors/x-reader-venv/v/Scripts/python -m pip install ./competitors/x-reader
python -I run_bench.py .          # writes raw/<tool>/<case>.txt and harness/runs.jsonl
python -I -X utf8 score.py .      # writes results.json
```

The harness was written on Windows (`Scripts/python.exe` for the venv, `curl` on PATH); adjust the venv path on macOS or Linux. Live data moves, so reply and timeline counts will differ on another day.
