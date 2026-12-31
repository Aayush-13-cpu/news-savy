import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import requests

import pack
import upload
import watchdog


def answer(status=200, headers=None, **body):
    r = requests.Response()
    r.status_code, r._content, r.url = status, json.dumps(body).encode(), "https://x.test/?access_token=hidden"
    r.headers.update(headers or {})
    return r


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.alerts = []
        for target, name, new in ((watchdog, "OUTPUT", self.tmp), (watchdog, "alert", lambda *a: self.alerts.append(a[1:])), (upload, "SECRETS", self.tmp / "secrets.json"), (upload.time, "sleep", lambda s: None)):
            self.enterContext(mock.patch.object(target, name, new))
        (self.tmp / "secrets.json").write_text(json.dumps({"facebook": {"page_id": "1", "page_token": "t"}, "youtube": {"client_id": "a", "client_secret": "b", "refresh_token": "c"}, "tiktok": {"client_key": "a", "client_secret": "b", "refresh_token": "old"}}))


class Steps(Base):
    def test_three_tries_then_one_alert_and_done_is_never_repeated(self):
        job = mock.Mock(side_effect=RuntimeError("down"))
        for _ in range(5):
            watchdog.Edition("d").step("long", job)  # a new round reads the file
        self.assertEqual((job.call_count, self.alerts), (3, [("long", False)]))
        good = mock.Mock(return_value="tag")
        self.assertEqual([watchdog.Edition("d").step("reel", good) for _ in range(2)], ["tag", "tag"])
        self.assertEqual(good.call_count, 1)

    def test_nothing_is_published_twice(self):
        ed, job = watchdog.Edition("d"), mock.Mock(side_effect=upload.Unsure("no answer"))
        for _ in range(3):
            ed.step("facebook-long", job, once=True)
        self.assertEqual((job.call_count, self.alerts), (1, [("facebook-long", True)]))
        ed.set("youtube-long", tries=1, busy=True)  # the computer went down in the middle
        job = mock.Mock()
        ed.step("youtube-long", job, once=True)
        job.assert_not_called()

    def test_a_reel_without_posts_is_rendered_again_not_written_again(self):
        calls, ed = [], watchdog.Edition("d")

        def deliver(kind, tag):
            (self.tmp / tag).mkdir(exist_ok=True)
            for n in ["r.mp4", "description.md", *(["post-captions.txt", *(f"post-{i}.jpg" for i in range(4))] if len(calls) > 1 else [])]:
                (self.tmp / tag / n).touch()
        g = watchdog.generate
        with mock.patch.object(g, "short", lambda story, redo: calls.append(redo) or "news-1"), mock.patch.object(g, "deliver", deliver), \
                mock.patch.object(g, "missing", lambda a, b: [] if (self.tmp / b / "post-3.jpg").exists() else [f"{b}/post-*.jpg"]):
            self.assertIsNone(ed.step("reel", lambda: watchdog.reel(ed)))
            self.assertEqual(ed.step("reel", lambda: watchdog.reel(ed)), "news-1")
        self.assertEqual(calls, ["", "news-1"])


class Verdicts(Base):
    def review(self, text):
        (self.tmp / "news-1").mkdir(exist_ok=True)
        for i in (1, 2, 3):
            (self.tmp / f"news-1/post-{i}.jpg").touch()
        (self.tmp / "news-1/CODEX_REVIEW.md").write_text(text)

    def test_only_what_the_last_look_allows(self):
        self.review("**UPLOAD: YES** fine\n- post-1.jpg: POST, good\n- `post-2.jpg` — DO NOT POST, wrong flag\n")
        self.assertTrue(watchdog.approved("short", "news-1"))
        self.assertEqual([p.name for p in watchdog.good_posts("news-1")], ["post-1.jpg"])  # 3 was not named
        self.review("UPLOAD: NO, black frames. Then UPLOAD: YES")
        with self.assertRaises(RuntimeError):
            watchdog.approved("short", "news-1")


class Round(Base):
    def test_a_whole_round(self):
        for tag, files in {"bulletin-1": {"v.mp4": "", "youtube_title.txt": "T", "youtube_description.md": "D", "thumbnail.png": "", "CODEX_REVIEW.md": "UPLOAD: YES"},
                           "news-1": {"r.mp4": "", "description.md": "**Title:** R #shorts\n\ntext", "CODEX_REVIEW.md": "UPLOAD: YES\npost-1.jpg: POST\npost-2.jpg: POST",
                                      "post-1.jpg": "", "post-2.jpg": "", "post-captions.txt": "===== post-1.jpg =====\n\none\n\n\n===== post-2.jpg =====\n\ntwo\n"}}.items():
            (self.tmp / tag).mkdir()
            for n, text in files.items():
                (self.tmp / tag / n).write_text(text)
        out, ed = [], watchdog.Edition("2026-01-05")  # long ago: every slot has passed
        ed.set("long", done="bulletin-1")
        with ExitStack() as s:
            for name in ("youtube", "facebook", "facebook_photo", "tiktok", "tiktok_posts"):
                s.enter_context(mock.patch.object(upload, name, lambda *a, n=name: out.append((n, *a[1:])) or "id"))
            publish = s.enter_context(mock.patch.object(watchdog.generate, "publish", return_value="p"))
            broken = s.enter_context(mock.patch.object(watchdog, "reel", side_effect=RuntimeError))
            watchdog.tick(ed)
            self.assertEqual(out, [])  # half a package: nothing goes out
            publish.assert_not_called()
            broken.side_effect, broken.return_value = None, "news-1"
            for _ in range(4):
                watchdog.tick(ed)
        self.assertEqual(len(out), 7)  # long video on YouTube only, reel on both, 2 photos, reel and slideshow on TikTok
        self.assertEqual([o[1] for o in out if o[0] == "facebook"], ["R #shorts"])
        self.assertIn(("youtube", "R #shorts", "text", None, [], None), out)
        self.assertEqual([o[1] for o in out if o[0] == "facebook_photo"], ["one", "two"])


class Times(Base):
    def test_slots_follow_new_york_in_summer_and_are_the_same_at_the_weekend(self):
        utc = lambda day, name: f"{watchdog.slot(day, name).astimezone(watchdog.ZoneInfo('UTC')):%H:%M}"
        self.assertEqual([utc("2026-01-05", "youtube-long"), utc("2026-07-06", "youtube-long"), utc("2026-01-04", "youtube-long"), utc("2026-01-04", "youtube-reel")], ["19:00", "18:00", "19:00", "00:00"])
        now = datetime.now(watchdog.ZONE)
        self.assertIsNone(watchdog.ahead(now + timedelta(minutes=5)))
        self.assertTrue(watchdog.ahead(now + timedelta(hours=1)))

    def test_posts_wait_for_their_time(self):
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 1, 5, 14, 40, tzinfo=tz)
        (self.tmp / "l").mkdir()
        (self.tmp / "r").mkdir()
        for i in (1, 2, 3):
            (self.tmp / f"r/post-{i}.jpg").touch()
        (self.tmp / "r/post-captions.txt").write_text("".join(f"===== post-{i}.jpg =====\n\n{i}\n" for i in (1, 2, 3)))
        (self.tmp / "r/CODEX_REVIEW.md").write_text("UPLOAD: NO\npost-1.jpg: POST\npost-2.jpg: POST\npost-3.jpg: POST")
        ed, out = watchdog.Edition("2026-01-05"), []
        for name, value in (("long", "l"), ("reel", "r"), ("package", "p"), ("approved-long", None)):
            ed.set(name, done=value, tries=3)
        with mock.patch.object(watchdog, "datetime", Clock), mock.patch.object(upload, "ready", lambda p: p == "facebook"), mock.patch.object(upload, "facebook_photo", lambda p, text: out.append(text) or "id"):
            for _ in range(4):
                watchdog.tick(ed)
        self.assertEqual(out, ["1", "2"])  # 12:30 and 14:30; the third waits for 16:30


class Schedule(Base):
    def test_an_edition_runs_until_the_next_one_begins(self):
        at = lambda *a: watchdog.edition_of(datetime(*a, tzinfo=watchdog.ZONE)).isoformat()
        self.assertEqual(at(2026, 12, 31, 9, 29), "2026-12-30")
        self.assertEqual(at(2026, 12, 31, 9, 30), "2026-12-31")
        self.assertEqual(at(2027, 1, 2, 9, 29), "2027-01-01")  # Saturday, like every day
        self.assertEqual(watchdog.begins(watchdog.date(2027, 1, 3)) - watchdog.begins(watchdog.date(2027, 1, 2)), timedelta(hours=24))

    def test_a_server_that_starts_at_night_does_not_publish_the_past_day(self):
        class Night(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 12, 30, 23, 0, tzinfo=tz)
        with mock.patch.object(watchdog, "datetime", Night), mock.patch.object(watchdog, "tick") as tick, mock.patch.object(sys, "argv", ["watchdog.py"]):
            watchdog.main()
            tick.assert_not_called()
            watchdog.Edition("2026-12-30").set("long", tries=1)  # begun in time: it goes on
            watchdog.main()
            tick.assert_called_once()


class Package(Base):
    GOOD = {"vidiq_answered": True, "title": "Sudan food aid shrinks", "intro": "Food aid for 34 million people in Sudan shrinks.", "tags": ["sudan news"] * 60, "hashtags": ["#Sudan"],
            "evidence": [{"channel": "c", "video": "v", "views": 1, "lesson": "l"}], "why": "w"}

    def setUp(self):
        super().setUp()
        for n, text in {"youtube_title.txt": "Plain | News Savy", "youtube_description.md": "Chapters:\n0:00 Headlines", "script.txt": "Sudan's food aid shrinks for 34 million people."}.items():
            (self.tmp / n).write_text(text)

    def pack(self, *answers):
        with mock.patch.object(pack.codex, "run", side_effect=[json.dumps(self.GOOD | a) for a in answers]) as run:
            pack.pack("long", self.tmp)
        return run

    def test_invented_titles_are_sent_back(self):
        run = self.pack({"title": "Famine kills 900 in Sudan"}, {"tags": self.GOOD["tags"] + ["Scarborough Shoal patrols China says... "]})
        self.assertIn("900", run.call_args_list[1].args[0])
        title, text, tags = upload.texts(self.tmp)
        self.assertEqual(title, "Sudan food aid shrinks | News Savy")
        self.assertTrue(text.startswith("Food aid") and text.endswith("0:00 Headlines"))
        self.assertLess(sum(len(t) + 3 for t in tags), 500)
        self.assertNotIn("...", (self.tmp / "upload.json").read_text())
        self.assertEqual(self.pack().call_count, 0)  # after a restart it costs no credits again

    def test_no_numbers_from_vidiq_means_the_plain_title(self):
        with self.assertRaisesRegex(RuntimeError, "vidIQ"):
            self.pack({"vidiq_answered": False})
        self.assertEqual(upload.texts(self.tmp)[0], "Plain | News Savy")

    def test_vidiq_can_only_read(self):
        for bad in ("publish", "update", "upload", "generate", "connect", "reply", "draft"):
            self.assertFalse([t for t in pack.TOOLS if bad in t])


class Uploads(Base):
    def test_youtube_goes_on_after_a_dropped_line(self):
        video, puts = self.tmp / "v.mp4", []
        video.write_bytes(b"0123456789")
        replies = iter([requests.ConnectionError(), answer(308, {"Range": "bytes=0-3"}), answer(201, id="abc")])

        def put(url, data=None, headers=None, timeout=0):
            puts.append((headers["Content-Range"], data.read() if data else None))
            if isinstance(r := next(replies), Exception):
                raise r
            return r
        with mock.patch.object(upload, "access", return_value="t"), mock.patch.object(upload.requests, "post", return_value=answer(headers={"Location": "s"})), mock.patch.object(upload.requests, "put", put):
            self.assertEqual(upload.youtube(video, "t", "d"), "abc")
        self.assertEqual(puts, [("bytes 0-9/10", b"0123456789"), ("bytes */10", None), ("bytes 4-9/10", b"456789")])

    def test_facebook_sends_the_pieces_it_asks_for(self):
        video, sent = self.tmp / "v.mp4", []
        video.write_bytes(b"0123456789")
        replies = iter([answer(video_id="7", upload_session_id="s", start_offset="0", end_offset="6"), answer(start_offset="6", end_offset="10"), answer(start_offset="10", end_offset="10"), answer(success=True)])

        def post(url, data=None, files=None, timeout=0):
            sent.append((data["upload_phase"], (files or {}).get("video_file_chunk")))
            return next(replies)
        with mock.patch.object(upload.requests, "post", post):
            self.assertEqual(upload.facebook(video, "t", "d"), "7")
        self.assertEqual(sent, [("start", None), ("transfer", b"012345"), ("transfer", b"6789"), ("finish", None)])

    def test_the_platforms_get_the_time_to_publish(self):
        video, at, sent = self.tmp / "v.mp4", datetime(2027, 1, 4, 9, tzinfo=watchdog.ZONE), []
        video.write_bytes(b"0123456789")
        replies = iter([answer(video_id="7", upload_session_id="s", start_offset="10", end_offset="10"), answer(success=True), answer(headers={"Location": "s"})])
        with mock.patch.object(upload.requests, "post", lambda url, **k: sent.append(k) or next(replies)), mock.patch.object(upload.requests, "put", return_value=answer(201, id="abc")), mock.patch.object(upload, "access", return_value="t"):
            upload.facebook(video, "t", "d", at=at)
            upload.youtube(video, "t", "d", at=at)
        self.assertEqual((sent[1]["data"]["published"], sent[1]["data"]["scheduled_publish_time"]), ("false", int(at.timestamp())))
        self.assertEqual((sent[2]["json"]["status"]["privacyStatus"], sent[2]["json"]["status"]["publishAt"]), ("private", "2027-01-04T14:00:00Z"))

    def test_tiktok_pieces_and_the_new_token_is_kept(self):
        video, ranges = self.tmp / "v.mp4", []
        video.write_bytes(b"x" * 25)
        posts = iter([answer(access_token="a", refresh_token="new"), answer(data={"publish_id": "p", "upload_url": "u"})])
        with mock.patch.object(upload, "CHUNK", 10), mock.patch.object(upload.requests, "post", lambda *a, **k: next(posts)), \
                mock.patch.object(upload.requests, "put", lambda url, data, headers, timeout: ranges.append((headers["Content-Range"], len(data))) or answer(201)):
            self.assertEqual(upload.tiktok(video), "p")
        self.assertEqual(ranges, [("bytes 0-9/25", 10), ("bytes 10-24/25", 15)])
        self.assertEqual(upload.load()["tiktok"]["refresh_token"], "new")

    def test_errors_hold_no_token(self):
        with self.assertRaises(RuntimeError) as e:
            upload.ok(answer(400, error="bad"))
        self.assertNotIn("hidden", str(e.exception))

    def test_the_slideshow_is_a_real_video(self):
        pictures = [self.tmp / f"post-{i}.jpg" for i in (1, 3)]
        for p in pictures:
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=1080x1350", "-frames:v", "1", str(p)], check=True)
        upload.slideshow(pictures, self.tmp / "s.mp4")
        got = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=width,height:format=duration", "-of", "csv=p=0", str(self.tmp / "s.mp4")], capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(got[0], "1080,1920")
        self.assertAlmostEqual(float(got[1]), 8, delta=0.2)


if __name__ == "__main__":
    unittest.main()
