import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import generate


class Generate(unittest.TestCase):
    RELEASES = [{"tag_name": tag, "published_at": None, "assets": [{"updated_at": at}] if at else []} for tag, at in
                (("news-2026-12-30-3", "2026-12-30T09:00:00Z"), ("bulletin-2026-12-30-pm", "2026-12-30T08:00:00Z"), ("bulletin-2026-12-30-am", "2026-12-29T20:00:00Z"), ("bulletin-x", ""))]

    def test_each_kind_gets_its_own_new_release(self):
        self.assertEqual(generate.newest(self.RELEASES, "bulletin-", "2026-12-30T07:00:00Z"), "bulletin-2026-12-30-pm")
        self.assertEqual(generate.newest(self.RELEASES, "news-", "2026-12-30T07:00:00Z"), "news-2026-12-30-3")
        with self.assertRaises(RuntimeError):  # never an old video presented as today's
            generate.newest(self.RELEASES, "bulletin-", "2026-12-30T08:30:00Z")

    def test_one_failure_does_not_stop_the_other(self):
        done = []

        def make(kind, a):
            if kind == "long":
                raise RuntimeError("no runner")
            done.append(kind)
        with mock.patch.object(sys, "argv", ["generate.py"]), mock.patch.object(generate, "make", make):
            self.assertEqual(generate.main(), 1)
        self.assertEqual(done, ["short"])

    def test_the_package_is_published_whole_or_not_at_all(self):
        calls = []
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(generate, "OUTPUT", Path(tmp) / "output"), mock.patch.object(generate, "gh", lambda *a: calls.append(a) or "[]"):
            for tag, names in {"bulletin-1": ["v.mp4", "thumbnail.png", "youtube_title.txt", "youtube_description.md", "CODEX_REVIEW.md"],
                               "news-1": ["r.mp4", "description.md", "post-captions.txt", "CODEX_REVIEW.md", *(f"post-{i}.jpg" for i in range(1, 4))]}.items():
                (Path(tmp) / "output" / tag).mkdir(parents=True)
                for n in names:
                    (Path(tmp) / "output" / tag / n).write_text("x")
            with self.assertRaisesRegex(RuntimeError, r"post-\*.jpg"):
                generate.publish("bulletin-1", "news-1")
            self.assertEqual(calls, [])
            (Path(tmp) / "output/news-1/post-4.jpg").write_text("x")
            self.assertEqual(generate.publish("bulletin-1", "news-1"), "news-savy-1")
        names = {Path(a).name for a in calls[-1]}
        self.assertEqual(calls[-1][:3], ("release", "create", "news-savy-1"))
        self.assertLessEqual({"long-v.mp4", "reel-r.mp4", "post-4.jpg", "long-CODEX_REVIEW.md", "reel-CODEX_REVIEW.md"}, names)

    def test_the_open_model_writes_when_codex_cannot(self):
        builds = []
        with mock.patch.object(generate, "build", lambda kind, **i: builds.append(i) or {"since": ""}), mock.patch.object(generate, "made", lambda prefix, run: "bulletin-x"), \
                mock.patch.object(generate, "gh", side_effect=RuntimeError("limit")):
            self.assertEqual(generate.long("12", ""), "bulletin-x")
        self.assertEqual([b["desk"] for b in builds], ["codex", "gemma"])

    def test_the_checks_answer_codex_until_it_is_right(self):
        prompts, results = [], iter([1, 0, 0])   # build refuses once, then build and verify pass
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(generate.codex, "run", lambda prompt, *a, **k: prompts.append(prompt)), \
                mock.patch.object(generate.subprocess, "run", lambda *a, **k: mock.Mock(returncode=next(results), stdout="the number 9 is not in the sources", stderr="")):
            generate.write_long(Path(tmp))
        self.assertEqual(len(prompts), 2)
        self.assertIn("the number 9", prompts[1])

    def test_a_failed_job_runs_again_by_itself(self):
        states, calls = iter(["failure", "success"]), []

        def gh(*a):
            calls.append(a[:2])
            if a[1] == "list":
                return '[{"databaseId": 1, "createdAt": "9999", "url": "u"}]'
            return '{"status": "completed", "conclusion": "%s"}' % next(states) if a[1] == "view" else ""
        with mock.patch.object(generate, "gh", gh), mock.patch.object(generate.time, "sleep"):
            generate.build("short")
        self.assertIn(("run", "rerun"), calls)

    def test_a_video_without_posts_is_still_delivered(self):
        with mock.patch.object(generate, "build", side_effect=RuntimeError("posts")), mock.patch.object(generate, "gh", return_value="x.mp4"):
            generate.build_reel("news-1")
        with mock.patch.object(generate, "build", side_effect=RuntimeError("render")), mock.patch.object(generate, "gh", return_value=""), self.assertRaises(RuntimeError):
            generate.build_reel("news-1")


class Correct(unittest.TestCase):
    STORY = {"url": "u", "strap": "Fire in Havana port", "headline": "Fire", "clips": [{"url": "a"}, {"url": "b"}], "photo": {"url": "p"}, "countries": ["CU"], "beats": [{"text": "A fire burns in Havana.", "focus": "Havana", "red": ["fire"], "props": [{"on": "burns"}]}]}

    def refused(self, **new):
        old = {"stories": [self.STORY | {"url": str(i)} for i in range(5)]}
        stories = [dict(s) for s in old["stories"]]
        stories[0] |= new
        return generate.refused(old, {"stories": stories}, "The fire in Havana killed 3 people.")

    def test_a_correction_may_take_out_and_reword_but_not_invent(self):
        self.assertEqual(self.refused(clips=[{"url": "b"}], photo=None, strap="Havana port burns", beats=[{"text": "The fire killed 3 in Havana and still burns.", "focus": "Cuba", "red": ["fire"], "props": [{"on": "burns"}]}]), [])
        for wrong in ({"clips": [{"url": "new"}]}, {"photo": {"url": "new"}}, {"headline": "x"}, {"url": "another article"}, {"strap": "Fire kills 900 in Havana"}, {"countries": ["Cuba"]}, {"beats": [self.STORY["beats"][0] | {"focus": "Al Dalea"}]}, {"beats": [{"text": "It is over.", "focus": "Havana", "red": ["fire"], "props": []}]}):
            self.assertTrue(self.refused(**wrong), wrong)
        self.assertEqual(self.refused(avoid=["Havana harbor"]), [])  # a photo of the wrong place
        for wrong in ({"avoid": "Havana"}, {"note": "x"}):
            self.assertTrue(self.refused(**wrong), wrong)

    def test_a_cover_with_a_logo_is_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            made = Path(tmp) / "production"
            (made / "shots").mkdir(parents=True)
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=blue:s=640x360", "-frames:v", "1", str(made / "shots/a.jpg")], check=True)
            (made / "shots.json").write_text(json.dumps({"s1": [{"kind": "map"}, {"kind": "photo", "file": "a.jpg", "credit": "AFP"}]}))
            for picture, credit in (("../secret.jpg", "BBC"), ("a.jpg", "AFP")):  # only a picture of this video
                (made / "cover.json").write_text(json.dumps({"words": "Iran Responds", "credit": "BBC", "picture": picture}))
                generate.new_cover(Path(tmp))
                self.assertEqual((json.loads((made / "cover.json").read_text())["credit"], (made / "cover.jpg").exists()), (credit, credit == "AFP"))

    def test_two_rounds_at_most_and_none_after_a_yes(self):
        for verdicts, rounds in ((["UPLOAD: YES"], 0), (["UPLOAD: NO", "**UPLOAD: YES**"], 1), (["UPLOAD: NO"] * 4, 2)):
            with tempfile.TemporaryDirectory() as tmp, mock.patch.object(generate, "OUTPUT", Path(tmp)), mock.patch.object(generate, "revise_long") as revise:
                left = list(verdicts)
                look = lambda *a: (Path(tmp) / "t/CODEX_REVIEW.md").write_text(left.pop(0))
                (Path(tmp) / "t").mkdir()
                look()
                with mock.patch.object(generate, "deliver", look):
                    generate.approve("long", "t")
                self.assertEqual(revise.call_count, rounds)


class Codex(unittest.TestCase):
    def setUp(self):
        import codex
        for p in (mock.patch.object(codex.shutil, "which", lambda name: self.installed), mock.patch.object(codex, "resting", False)):
            p.start()
            self.addCleanup(p.stop)
        self.installed = None  # no Claude, unless a test says so

    def test_claude_takes_the_small_questions_and_steps_in_at_the_limit(self):
        import codex
        self.installed, works, asked = "/bin/claude", True, []

        def fake(cmd, **k):
            asked.append(cmd[0])
            if cmd[0] == "claude":
                return subprocess.CompletedProcess(cmd, 0, json.dumps({"is_error": not works, "result": "from claude"}), "")
            if "gpt-ok" in k["input"]:
                Path(cmd[cmd.index("-o") + 1]).write_text("from codex")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return subprocess.CompletedProcess(cmd, 1, "", "You've hit your usage limit. Try again at Jan 6th, 2027 3:27 AM.")
        with mock.patch.object(codex.subprocess, "run", fake), mock.patch.object(codex.time, "sleep"):
            for prompt, more, answer, order in (("gpt-ok", {"effort": "low"}, "from claude", ["claude"]), ("gpt-ok", {"effort": "high"}, "from codex", ["codex"]),
                                                ("full", {"effort": "high"}, "from claude", ["codex", "claude"]),
                                                ("gpt-ok", {"effort": "low", "config": ["vidiq"]}, "from codex", ["codex"])):  # only codex has vidIQ
                asked.clear()
                self.assertEqual((codex.run(prompt, Path("."), **more), asked), (answer, order))
            works = False
            asked.clear()
            self.assertEqual([codex.run("gpt-ok", Path("."), effort="low") for _ in "ab"], ["from codex"] * 2)
            self.assertEqual(asked, ["claude", "codex", "codex"])  # a Claude that failed is not asked again

    def test_a_busy_model_is_replaced_at_once_for_small_questions_and_last_for_big_ones(self):
        import codex
        for effort, waits in ("low", []), ("high", [60, 180, 300]):
            slept, asked = [], []

            def fake(cmd, **k):
                asked.append(cmd[cmd.index("-m") + 1])
                if asked[-1] == codex.SPARE:
                    Path(cmd[cmd.index("-o") + 1]).write_text("ok")
                return subprocess.CompletedProcess(cmd, asked[-1] != codex.SPARE, "", "last status: 429 Too Many Requests")
            with mock.patch.object(codex.subprocess, "run", fake), mock.patch.object(codex.time, "sleep", slept.append):
                self.assertEqual(codex.run("x", Path("."), effort=effort), "ok")
            self.assertEqual(slept, waits)
            self.assertEqual(asked, [codex.MODEL] * max(1, len(waits)) + [codex.SPARE])

    def test_a_used_up_limit_is_waited_for_when_it_ends_in_hours(self):
        import codex
        from datetime import datetime
        said = "ERROR: You've hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), visit https://chatgpt.com/codex/settings/usage to purchase more credits or try again at {}."
        now = datetime(2026, 12, 31, 6, 55)
        self.assertEqual(codex.pause(said.format("8:05 AM"), now), 70 * 60 + 90)
        self.assertEqual(codex.pause(said.format("1:05 AM"), datetime(2026, 12, 31, 23, 5)), 2 * 3600 + 90)  # past midnight
        self.assertLess(codex.pause(said.format("6:55 AM"), datetime(2026, 12, 31, 6, 55, 4)), 600)  # over this very minute
        for other in (said.format("Jan 6th, 2027 3:27 AM"), said.format("6:00 PM"), "last status: 429 Too Many Requests"):
            self.assertEqual(codex.pause(other, now), 0)
        slept, asked = [], []

        def fake(cmd, **k):
            asked.append(cmd[cmd.index("-m") + 1])
            if len(asked) == 2:
                Path(cmd[cmd.index("-o") + 1]).write_text("ok")
            return subprocess.CompletedProcess(cmd, len(asked) == 1, "", said.format(f"{datetime.now():%I:%M %p}"))
        with mock.patch.object(codex.subprocess, "run", fake), mock.patch.object(codex.time, "sleep", slept.append):
            self.assertEqual(codex.run("x", Path(".")), "ok")
        self.assertEqual((len(slept), asked), (1, [codex.MODEL] * 2))


if __name__ == "__main__":
    unittest.main()
