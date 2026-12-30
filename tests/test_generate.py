import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import generate


class Generate(unittest.TestCase):
    RELEASES = [{"tagName": "news-2026-12-30-3", "publishedAt": "2026-12-30T09:00:00Z"}, {"tagName": "bulletin-2026-12-30-pm", "publishedAt": "2026-12-30T08:00:00Z"},
                {"tagName": "bulletin-2026-12-30-am", "publishedAt": "2026-12-29T20:00:00Z"}]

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


if __name__ == "__main__":
    unittest.main()
