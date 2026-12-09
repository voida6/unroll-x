"""Offline tests: no network. Run with `python -m unittest discover tests`."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "skills", "unroll-x", "scripts"))
os.environ["UNROLLX_CACHE"] = tempfile.mkdtemp(prefix="unroll-x-test-")
import unroll_x as xr  # noqa: E402


def _no_network(url, **k):
    raise AssertionError(f"offline tests must not fetch {url}")


xr.http = _no_network  # every test is offline; a test that needs data mocks _fx / fx_conversation


def fx_status(i, author="alice", text=None, reply_to=None, reply_author=None, **extra):
    s = {"id": str(i), "text": text or f"post {i}", "author": {"screen_name": author, "name": author.title()},
         "created_at": "Mon Dec 07 10:00:00 +0000 2026", "likes": 5, "replies": 1}
    if reply_to:
        s["replying_to"] = {"screen_name": reply_author or author, "status": str(reply_to)}
    s.update(extra)
    return s


def fake_conversations(statuses, ancestors):
    """Build a fake fx_conversation(tid) over a dict of raw fx statuses.
    ancestors[tid] = list of ids fxtwitter would return as the upward thread."""
    def conv(tid, pages=0):
        st = statuses[tid]
        replies = [s for s in statuses.values() if (s.get("replying_to") or {}).get("status") == tid]
        # fxtwitter puts the whole flattened conversation in replies for the opener
        if not st.get("replying_to"):
            replies = [s for s in statuses.values() if s.get("replying_to")]
        return {"post": xr._fx_post(st), "thread": [xr._fx_post(statuses[a]) for a in ancestors.get(tid, [tid])],
                "replies": [xr._fx_post(r) for r in replies], "more": False, "source": "fxtwitter"}
    return conv


class Parsing(unittest.TestCase):
    def test_post_id(self):
        self.assertEqual(xr.post_id("https://x.com/a/status/123456789?s=20"), "123456789")
        self.assertEqual(xr.post_id("https://twitter.com/a/statuses/123456789"), "123456789")
        self.assertEqual(xr.post_id(" 1234567 "), "1234567")
        # links web search tends to return: mirrors and aggregators
        self.assertEqual(xr.post_id("https://www.xitter.cf/samuelxzhang/status/2126342689159344501#m"), "2126342689159344501")
        self.assertEqual(xr.post_id("https://threadreaderapp.com/thread/1968405908301709582.html"), "1968405908301709582")
        self.assertEqual(xr.post_id("https://x-sou.com/en/u/claudeai/1972758349944111445"), "1972758349944111445")
        with self.assertRaises(SystemExit):
            xr.post_id("https://x.com/a")

    def test_handle(self):
        self.assertEqual(xr.handle_of("@NASA"), "NASA")
        self.assertEqual(xr.handle_of("https://x.com/NASA/media"), "NASA")
        self.assertEqual(xr.handle_hint("https://x.com/NASA/status/1"), "NASA")
        self.assertEqual(xr.handle_hint("https://nitter.cf/NASA/status/1"), "NASA")
        self.assertIsNone(xr.handle_hint("https://x.com/i/web/status/1"))

    def test_syndication_token_matches_js(self):
        # JS ((id / 1e15) * Math.PI).toString(36) gives 542r652gxz; the endpoint accepts our longer
        # expansion of the same number (checked live 2026-12-09), so pin the shared prefix.
        self.assertTrue(xr._syn_token("2109361546505966046").startswith("542r652gx"))


class Normalise(unittest.TestCase):
    def test_fx_post_fields(self):
        s = fx_status(9, text="long " * 100, is_note_tweet=True, views=1000,
                      media={"all": [{"type": "photo", "url": "https://pbs.twimg.com/media/a.jpg?name=orig", "altText": "a cat"},
                                     {"type": "video", "url": "https://video.twimg.com/v.mp4", "thumbnail_url": "https://pbs.twimg.com/t.jpg", "duration": "30.5"}]},
                      quote=fx_status(3, author="bob", text="quoted"), community_note={"text": "context"},
                      poll={"choices": [{"label": "yes", "percentage": 60}]})
        p = xr._fx_post(s)
        self.assertTrue(p["long"])
        self.assertEqual(p["media"][0]["alt"], "a cat")
        self.assertEqual(p["media"][1]["thumb"], "https://pbs.twimg.com/t.jpg")
        self.assertEqual(p["media"][1]["duration_s"], 30)
        self.assertEqual(p["quote"]["author"], "bob")
        self.assertEqual(p["community_note"], "context")
        self.assertEqual(p["poll"][0]["pct"], 60)
        self.assertEqual(p["stats"]["views"], 1000)


class Threads(unittest.TestCase):
    def chain(self):
        st = {"1": fx_status(1)}
        for i in range(2, 9):
            st[str(i)] = fx_status(i, reply_to=i - 1)
        st["50"] = fx_status(50, author="carol", reply_to=3, text="nice")       # someone else's reply
        st["51"] = fx_status(51, reply_to=50, text="@carol thanks")             # author answering carol: not thread
        anc = {str(i): [str(j) for j in range(1, i + 1)] for i in range(1, 9)}
        return st, anc

    def test_chain_from_first(self):
        st, anc = self.chain()
        with mock.patch.object(xr, "fx_conversation", fake_conversations(st, anc)):
            ids = [p["id"] for p in xr.fx_thread("1")["posts"]]
        self.assertEqual(ids, [str(i) for i in range(1, 9)])

    def test_chain_from_middle(self):
        st, anc = self.chain()
        with mock.patch.object(xr, "fx_conversation", fake_conversations(st, anc)):
            ids = [p["id"] for p in xr.fx_thread("4")["posts"]]
        self.assertEqual(ids, [str(i) for i in range(1, 9)])

    def test_fan_out(self):
        st = {"1": fx_status(1)}
        for i in range(2, 7):
            st[str(i)] = fx_status(i, reply_to=1, text=f"{i - 1}/")
        st["60"] = fx_status(60, author="dave", reply_to=1)
        anc = {str(i): (["1", str(i)] if i > 1 else ["1"]) for i in range(1, 7)}
        with mock.patch.object(xr, "fx_conversation", fake_conversations(st, anc)):
            self.assertEqual([p["id"] for p in xr.fx_thread("1")["posts"]], ["1", "2", "3", "4", "5", "6"])
            self.assertEqual([p["id"] for p in xr.fx_thread("4")["posts"]], ["1", "2", "3", "4", "5", "6"])


class Fallback(unittest.TestCase):
    def test_post_falls_back_and_flags_truncation(self):
        def boom(*a, **k):
            raise xr.FetchError("down")
        syn = {"id": "7", "author": "alice", "text": "x" * 278, "url": "https://x.com/alice/status/7", "truncated": True}
        with mock.patch.object(xr, "_fx", boom), mock.patch.object(xr, "fx_conversation", boom), mock.patch.object(xr, "syndication_post", lambda t: dict(syn)), \
                mock.patch.object(xr, "mirror_conversation", boom):
            p = xr.get_post("7", None)
        self.assertEqual(p["source"], "x-embed")
        self.assertTrue(p["truncated"])
        self.assertIn("cut at ~280", xr.completeness("post", p, {"cache": "miss"})[0])

    def test_all_routes_fail_is_an_error_not_content(self):
        def boom(*a, **k):
            raise xr.FetchError("down")
        with mock.patch.object(xr, "_fx", boom), mock.patch.object(xr, "fx_conversation", boom), mock.patch.object(xr, "syndication_post", boom), \
                mock.patch.object(xr, "mirror_conversation", boom):
            out = io.StringIO()
            with redirect_stdout(out):
                code = xr.main(["post", "123456789", "--json", "--fresh"])
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(out.getvalue())["ok"])


class Output(unittest.TestCase):
    def test_self_reply_gets_thread_position(self):
        st = {"1": fx_status(1), "2": fx_status(2, reply_to=1), "3": fx_status(3, reply_to=2)}
        fx = lambda path, *a: {"status": st[path.rsplit("/", 1)[-1]], "code": 200}
        with mock.patch.object(xr, "_fx", fx),                 mock.patch.object(xr, "fx_conversation", fake_conversations(st, {"3": ["1", "2", "3"]})):
            p = xr.get_post("3", None)
        self.assertEqual(p["thread_position"], 3)
        self.assertIn("post 3 of a thread", xr.md_post(p))

    def test_markdown_status_line(self):
        st = {"100001": fx_status(100001, text="hello")}
        fx = lambda path, *a: {"status": st[path.rsplit("/", 1)[-1]], "code": 200}
        with mock.patch.object(xr, "_fx", fx), mock.patch.object(xr, "http", side_effect=AssertionError("network")):
            out = io.StringIO()
            with redirect_stdout(out):
                xr.main(["post", "100001", "--fresh"])
        self.assertIn("hello", out.getvalue())
        self.assertIn("COMPLETE", out.getvalue().splitlines()[-1])

    def test_brief_drops_links_and_cuts_long_quotes(self):
        p = {"id": "2", "author": "alice", "text": "two", "url": "https://x.com/alice/status/2",
             "media": [{"type": "photo", "url": "https://pbs.twimg.com/media/A.jpg", "alt": "a chart"}],
             "quote": {"author": "bob", "text": "q" * 600, "url": "https://x.com/bob/status/9"}}
        with mock.patch.object(xr, "BRIEF", True):
            out = xr.md_post(p, compact=True)
        self.assertIn("[photo - alt: a chart]", out)
        self.assertNotIn("pbs.twimg.com", out)
        self.assertNotIn("alice/status/2", out)
        self.assertIn("full: https://x.com/bob/status/9", out)
        self.assertLess(len(out), 400)
        full = xr.md_post(p, compact=True)
        self.assertIn("pbs.twimg.com", full)
        self.assertIn("q" * 600, full)

    def test_missing_post_skips_mirrors_when_fx_and_embed_agree(self):
        calls = []

        def nf(name):
            def f(*a, **k):
                calls.append(name)
                raise xr.FetchError("HTTP 404", 404)
            return f
        with mock.patch.object(xr, "_fx", nf("fx")), mock.patch.object(xr, "syndication_post", nf("embed")),                 mock.patch.object(xr, "mirror_conversation", nf("mirror")), mock.patch.object(xr.time, "sleep", lambda s: None):
            with self.assertRaises(xr.FetchError) as cm:
                xr.get_post("5", None)
        self.assertEqual(calls, ["fx", "embed", "fx"])
        self.assertEqual(cm.exception.status, 404)

    def test_all_routes_404_says_not_found(self):
        def boom(*a, **k):
            raise xr.FetchError("x HTTP 404", 404)
        with self.assertRaises(xr.FetchError) as cm:
            xr._chain(("a", boom), ("b", boom))
        self.assertIn("not found", str(cm.exception))
        self.assertEqual(cm.exception.status, 404)


class Articles(unittest.TestCase):
    def test_article_becomes_markdown_with_images(self):
        art = {"title": "Guide", "cover_media": {"media_info": {"original_img_url": "https://pbs.twimg.com/media/C.jpg"}},
               "media_entities": [{"media_id": "55", "media_info": {"original_img_url": "https://pbs.twimg.com/media/M.jpg"}}],
               "content": {"entityMap": [
                   {"key": "0", "value": {"type": "LINK", "data": {"url": "https://example.com"}}},
                   {"key": "1", "value": {"type": "MEDIA", "data": {"mediaItems": [{"mediaId": "55"}]}}},
                   {"key": "2", "value": {"type": "MARKDOWN", "data": {"markdown": "```py\nprint(1)\n```"}}},
                   {"key": "3", "value": {"type": "DIVIDER", "data": {}}}],
                   "blocks": [
                       {"type": "unstyled", "text": "Read the docs now", "entityRanges": [{"key": 0, "offset": 9, "length": 4}]},
                       {"type": "header-two", "text": "Steps", "entityRanges": []},
                       {"type": "ordered-list-item", "text": "one", "entityRanges": []},
                       {"type": "ordered-list-item", "text": "two", "entityRanges": []},
                       {"type": "atomic", "text": " ", "entityRanges": [{"key": 1, "offset": 0, "length": 1}]},
                       {"type": "atomic", "text": " ", "entityRanges": [{"key": 2, "offset": 0, "length": 1}]},
                       {"type": "atomic", "text": " ", "entityRanges": [{"key": 3, "offset": 0, "length": 1}]}]}}
        p = xr._fx_post(fx_status(9, text="", article=art))
        body = p["article"]["text"]
        self.assertEqual(p["article"]["title"], "Guide")
        self.assertIn("Read the [docs](https://example.com) now", body)
        self.assertIn("### Steps", body)
        self.assertIn("1. one\n2. two", body)
        self.assertIn("[image 2] https://pbs.twimg.com/media/M.jpg", body)
        self.assertIn("print(1)", body)
        self.assertIn("\n---", body)
        self.assertEqual([m["url"] for m in p["media"]], ["https://pbs.twimg.com/media/C.jpg", "https://pbs.twimg.com/media/M.jpg"])
        self.assertIn("[X Article] Guide", xr.md_post(p))


class VersionTest(unittest.TestCase):
    def test_plugin_manifest_matches_script(self):
        root = os.path.join(os.path.dirname(__file__), "..")
        with open(os.path.join(root, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["version"], xr.__version__)


class TimelineTest(unittest.TestCase):
    def _fake_fx(self, authors, calls):
        def fx(path, retry404=True):
            calls.append(path)
            if path.startswith("/2/profile/alice/statuses"):
                res = []
                for i, a in enumerate(authors):
                    st = fx_status(100 + i, author=a)
                    st["author"]["followers"] = 7
                    res.append(st)
                return {"code": 200, "results": res, "cursor": {}}
            if path == "/2/profile/alice":
                return {"code": 200, "user": {"screen_name": "alice", "name": "Alice", "followers": 9}}
            raise AssertionError(path)
        return fx

    def test_profile_comes_from_timeline_posts(self):
        calls = []
        with mock.patch.object(xr, "_fx", self._fake_fx(["bob", "Alice", "alice"], calls)):
            d = xr.fx_user("alice", 3, False)
        self.assertEqual(calls, ["/2/profile/alice/statuses"])  # one call, no separate profile fetch
        self.assertEqual(d["profile"]["followers"], 7)
        self.assertEqual(len(d["posts"]), 3)

    def test_reposts_only_falls_back_to_profile_call(self):
        calls = []
        with mock.patch.object(xr, "_fx", self._fake_fx(["bob", "carol"], calls)):
            d = xr.fx_user("alice", 2, False)
        self.assertEqual(calls, ["/2/profile/alice/statuses", "/2/profile/alice"])
        self.assertEqual(d["profile"]["followers"], 9)


if __name__ == "__main__":
    unittest.main()
