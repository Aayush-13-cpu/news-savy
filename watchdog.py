"""Makes, publishes and uploads one edition a day, and brings back whatever failed. cron starts it every 30 minutes:

PATH=/folder/of/codex:/usr/local/bin:/usr/bin:/bin
*/30 * * * * cd "/path/to/news channel" && mkdir -p logs && flock -n -o .lock timeout 20h .venv/bin/python watchdog.py >> logs/watchdog.log 2>&1

python watchdog.py                 one round: every step of today's edition that is not done
python watchdog.py retry STEP      try a step again that was given up, such as youtube-long
python watchdog.py done STEP       you did it by hand, or it is online already

A step gets three tries, then a GitHub issue tells the owner. The steps are in output/edition-<date>.json.
"""
import argparse
import json
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import generate
import upload

# The viewers with the highest ad prices: the US first, then the UK, Canada and Australia. All times are New York time, also in summer.
# 14:00 there is 19:00 in London. The reasons are in README.md, "When".
ZONE = ZoneInfo("America/New_York")
START, WEEKEND_START = time(9, 30), time(5, 30)  # four and a half hours before the bulletin: two of work, the rest for corrections
LATE = timedelta(hours=6)  # an edition that has not begun by then is left out: old news, and all its times would have passed
SLOTS = {"youtube-long": time(14), "facebook-reel": time(18), "youtube-reel": time(19)}
WEEKEND = {"youtube-long": time(10)}
POSTS, POSTS_EVERY = time(12, 30), timedelta(hours=2)
TRIES = 3
OUTPUT = generate.OUTPUT


def begins(day: date) -> datetime:
    return datetime.combine(day, WEEKEND_START if day.weekday() > 4 else START, ZONE)


def edition_of(moment: datetime) -> date:
    """The edition that runs at this moment: today's, or yesterday's until today's begins."""
    return moment.date() if moment >= begins(moment.date()) else moment.date() - timedelta(days=1)


class Edition:
    def __init__(self, day: str):
        self.day, self.file, self.lock = day, OUTPUT / f"edition-{day}.json", threading.Lock()
        self.steps = json.loads(self.file.read_text()) if self.file.exists() else {}

    def set(self, name: str, **new) -> None:
        with self.lock:  # both videos are made at the same time
            self.steps[name] = self.steps.get(name, {"tries": 0}) | new
            OUTPUT.mkdir(exist_ok=True)
            part = self.file.with_suffix(".part")
            part.write_text(json.dumps(self.steps, indent=2))
            part.replace(self.file)

    def done(self, name: str):
        return self.steps.get(name, {}).get("done")

    def open(self, name: str) -> bool:
        return not self.done(name) and self.steps.get(name, {}).get("tries", 0) < TRIES

    def step(self, name: str, job, once: bool = False):
        """The result of the step, from now or from an earlier round. once: a second try after a crash could publish it twice."""
        if not self.open(name):
            return self.done(name)
        crashed, tries = self.steps.get(name, {}).get("busy"), self.steps.get(name, {}).get("tries", 0) + 1
        self.set(name, tries=tries, busy=True)
        try:
            if once and crashed:
                raise upload.Unsure("the last round stopped in the middle of it")
            result = job()
            self.set(name, done=result or True, busy=False)
            print(f"{datetime.now():%F %T} {name}: done", flush=True)
        except Exception as e:  # whatever it is, the other steps go on
            unsure = isinstance(e, upload.Unsure)
            tries = TRIES if unsure else tries
            self.set(name, tries=tries, busy=False)
            print(f"{datetime.now():%F %T} {name}: FAILED, try {tries} of {TRIES}: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
            if tries == TRIES:
                alert(self.day, name, unsure)
        return self.done(name)


def slot(day: str, name: str) -> datetime:
    d = date.fromisoformat(day)
    return datetime.combine(d, WEEKEND.get(name, SLOTS[name]) if d.weekday() > 4 else SLOTS[name], ZONE)


def ahead(when: datetime) -> datetime | None:
    """The platforms want some minutes of notice. A slot that passed: publish now."""
    return when if when - datetime.now(ZONE) > timedelta(minutes=20) else None


def alert(day: str, name: str, unsure: bool) -> None:
    """GitHub mails the owner. The repository is public, so the reason stays in the log."""
    advice = f"It may be online already: look first. Then `python watchdog.py done {name}`, or `retry {name}` if it is not there." if unsure else f"After the repair: `python watchdog.py retry {name}`."
    try:
        generate.gh("issue", "create", "--title", f"Watchdog: {name} of {day} needs you", "--body", f"The reason is in `logs/watchdog.log` on the computer that runs it. {advice}")
    except Exception as e:
        print(f"the alert failed too: {e}", file=sys.stderr, flush=True)


def bulletin(ed: Edition) -> str:
    tag = ed.steps["long"].get("tag") or generate.long("24", "")
    ed.set("long", tag=tag)
    generate.deliver("long", tag)
    generate.approve("long", tag)
    return tag


def reel(ed: Edition) -> str:
    """A reel without all its posts is rendered again, not written again."""
    old = ed.steps["reel"].get("tag")
    tag = old or generate.short("", "")
    ed.set("reel", tag=tag)
    generate.deliver("short", tag)

    def lacks() -> list[str]:
        return [m for m in generate.missing("", tag) if m.startswith(tag)]
    if old and lacks():
        generate.short("", tag)
        generate.deliver("short", tag)
    if lacks():
        raise RuntimeError(f"the reel lacks {lacks()}")
    generate.approve("short", tag)
    return tag


def verdict(kind: str, tag: str) -> str:
    file = OUTPUT / tag / "CODEX_REVIEW.md"
    if not file.exists():
        generate.deliver(kind, tag)
    if not file.exists():
        raise RuntimeError("codex did not review it")
    return file.read_text()


def approved(kind: str, tag: str) -> bool:
    text = verdict(kind, tag).strip()
    if not generate.YES.match(text):
        raise RuntimeError(f"the last look says no. To upload it all the same, change the first line of output/{tag}/CODEX_REVIEW.md to UPLOAD: YES. {text[:200]}")
    return True


def good_posts(tag: str) -> list[Path]:
    """Only the posts that the last look names with POST."""
    lines = verdict("short", tag).splitlines()
    return [p for p in sorted((OUTPUT / tag).glob("post-*.jpg"))
            if (said := [x for x in lines if p.name in x]) and re.search(r"\bPOST\b", said[0]) and not any("DO NOT POST" in x for x in said)]


def tick(ed: Edition) -> None:
    with ThreadPoolExecutor(2) as pool:
        both = [pool.submit(ed.step, "long", lambda: bulletin(ed)), pool.submit(ed.step, "reel", lambda: reel(ed))]
    long_tag, reel_tag = (b.result() for b in both)
    if not (long_tag and reel_tag and ed.step("package", lambda: generate.publish(long_tag, reel_tag))):
        return  # nothing goes out before the package is complete
    long_dir, reel_dir = OUTPUT / long_tag, OUTPUT / reel_tag
    on = [p for p in ("youtube", "facebook", "tiktok") if upload.ready(p)]
    print(f"logins: {', '.join(on) or 'none, so no uploads'}", flush=True)
    if not on:
        return

    def send(name: str, folder: Path, thumbnail: Path | None = None) -> None:
        title, text, tags = upload.texts(folder)
        ed.step(name, lambda: getattr(upload, name.split("-")[0])(next(folder.glob("*.mp4")), title, text, thumbnail, tags, ahead(slot(ed.day, name))), once=True)
    if ed.step("approved-long", lambda: approved("long", long_tag)):
        if "youtube" in on:  # Facebook gets only the reel and the posts
            send("youtube-long", long_dir, long_dir / "thumbnail.png")
    if ed.step("approved-reel", lambda: approved("short", reel_tag)):
        for p in [p for p in on if p != "tiktok"]:
            send(f"{p}-reel", reel_dir)
        if "tiktok" in on:  # a draft: the owner chooses the minute
            ed.step("tiktok-reel", lambda: upload.tiktok(next(reel_dir.glob("*.mp4"))))
    if not (reel_dir / "CODEX_REVIEW.md").exists():
        return
    posts = good_posts(reel_tag)
    if "facebook" in on:  # one each round at most, also after a delay
        first = datetime.combine(date.fromisoformat(ed.day), POSTS, ZONE)
        for p in [p for i, p in enumerate(posts) if ed.open(f"facebook-{p.stem}") and datetime.now(ZONE) >= first + i * POSTS_EVERY][:1]:
            ed.step(f"facebook-{p.stem}", lambda: upload.facebook_photo(p, upload.captions(reel_dir)[p.name]), once=True)
    if "tiktok" in on and posts:
        ed.step("tiktok-posts", lambda: upload.tiktok_posts(posts))


def main() -> None:
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("what", nargs="?", choices=["retry", "done"])
    args.add_argument("step", nargs="?")
    a = args.parse_args()
    moment = datetime.now(ZONE)
    ed = Edition(f"{edition_of(moment):%F}")
    if a.what:
        if a.step not in ed.steps and a.what == "retry" or not a.step:
            args.error(f"steps of {ed.day}: {', '.join(ed.steps) or 'none'}")
        return ed.set(a.step, **({"tries": 0, "busy": False} if a.what == "retry" else {"done": True}))
    if not ed.steps and moment > begins(edition_of(moment)) + LATE:
        return print(f"too late to begin the edition of {ed.day}, the next one begins {begins(edition_of(moment) + timedelta(days=1)):%a %H:%M} New York time", flush=True)
    tick(ed)


if __name__ == "__main__":
    main()
