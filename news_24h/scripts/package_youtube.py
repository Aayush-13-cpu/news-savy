#!/usr/bin/env python3
"""YouTube package for a rendered daily bulletin, written offline into production/ (nothing is uploaded).

package_youtube.py <dossier_dir>

youtube_title.txt, youtube_description.md (summary, chapters from the real beat timings, a source link per story,
the AI-voice disclosure, corrections and credits), thumbnail.png (1280x720, the lead story's picture) and REVIEW.md, the
editor's checklist to sign before uploading. Chapters follow render_bulletin.plan over the narration audio, so they
match the MP4 to the frame; without production/audio they fall back to the storyboard estimates and say so.
"""
import argparse
import json
import re
import subprocess
import sys
import wave
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent))
import render_bulletin as rb   # noqa: E402
from desk_open import edition   # noqa: E402

CHANNEL = "News Savy"
DISCLOSURE = "This bulletin is read by an artificial intelligence (AI) voice."
TITLE_MAX, MIN_CHAPTER = 100, 10        # YouTube's title limit; a chapter must last at least 10 s


def stamp(seconds):
    m, s = divmod(int(seconds), 60)
    return f"{m // 60}:{m % 60:02d}:{s:02d}" if m >= 60 else f"{m}:{s:02d}"


def chapters(board, starts, labels):
    """[(start_s, title)]: the open at 0:00, then each new story or segment; too-short ones merge into the previous."""
    by_story = any(b.get("story_id") for b in board)   # older boards carry no story_id: one chapter per segment
    marks, last = [], None
    for beat, t in zip(board, starts):
        if beat["segment"] == "open":
            key, title = "open", "Headlines"
        elif beat.get("role") == "recap":
            key, title = "recap", "Recap"
        elif beat["segment"] == "close":
            continue
        elif beat["visual_type"] == "SEGMENT_BUMPER" or not by_story:
            key, title = beat["segment"] + beat.get("lower_third_title_ne", ""), beat.get("lower_third_title_ne") or labels.get(beat["segment"], "")
        else:
            key, title = beat["story_id"], (f"{beat['rank']}. " if beat.get("rank") else "") + beat.get("lower_third_title_ne", "")
        if title and key != last:
            marks.append((t, title))
        last = key
    out = []
    for i, (t, title) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else float("inf")
        if out and end - t < MIN_CHAPTER:
            continue                                  # too short to be its own chapter: the previous one runs on
        out.append((0.0 if not out else t, title))
    return out


def timings(dossier, board):
    audio = dossier / "production/audio"
    if all((audio / f"{b['beat_id']}.wav").is_file() for b in board):
        lengths = []
        for b in board:
            with wave.open(str(audio / f"{b['beat_id']}.wav")) as w:
                lengths.append(w.getnframes() / w.getframerate())
        return [p["start"] for p in rb.plan(board, lengths)], True
    starts, t = [], 0.0
    for b in board:
        starts.append(t)
        t += b["estimated_duration_sec"]
    return starts, False


def lead_beat(board):
    return (next((b for b in board if b.get("role") == "lead"), None)
            or next((b for b in board if b["visual_type"] != "SEGMENT_BUMPER"), board[0]))


def thumbnail(dossier, board, beat, day_ne, path):
    ref = beat.get("asset_ref") if beat["visual_type"] == "IMAGE_PAN" else rb.card_photos(dossier, board).get(beat.get("story_id"))
    src = rb.assets(dossier).get(ref or "")
    shots = dossier / "production/shots.json"
    row = json.loads(shots.read_text(encoding="utf-8")).get(beat.get("story_id"), []) if shots.is_file() else []
    if shot := next((s for kind in ("photo", "clip") for s in row if s["kind"] == kind and not s["credit"].startswith("File")), None):
        src = shots.parent / "shots" / shot["file"]
        if shot["kind"] == "clip":   # one moment of the footage
            frame = path.with_name("thumbnail_frame.jpg")
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{shot['seconds'] / 2:.2f}", "-i", str(src), "-frames:v", "1", "-q:v", "2", str(frame)], check=True)
            src = frame
    cover, words = dossier / "production/cover.jpg", ""       # chosen by ChatGPT in shorts/pipeline/footage.py
    if cover.is_file():
        src, words = cover, json.loads(cover.with_suffix(".json").read_text(encoding="utf-8"))["words"]
    img = None
    if src and src.is_file():
        try:
            img = ImageOps.fit(Image.open(src).convert("RGB"), (1280, 720))
        except OSError:
            img = None
    img = (img or Image.new("RGB", (1280, 720), rb.NAVY)).convert("RGBA")
    shade = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
    d = ImageDraw.Draw(shade)
    for y in range(300, 720):                          # dark bottom gradient so the headline reads on any photo
        d.line([(0, y), (1280, y)], fill=(*rb.NAVY, int(235 * (y - 300) / 420)))
    img = Image.alpha_composite(img, shade)
    d = ImageDraw.Draw(img)
    words, size = words or beat.get("lower_third_title_ne", ""), 132      # as large as two lines allow: most people see it on a phone
    while size > 78 and (len(rb.wrap(words, rb.font(size, True), 1140, 9)) > 2 or any(rb.font(size, True).getlength(w) > 1140 for w in words.split())):
        size -= 6
    f, step = rb.font(size, True), int(size * 1.2)
    lines = rb.wrap(words, f, 1140, 2)
    y = 690 - step * len(lines)
    d.rectangle([48, y + 8, 64, 690], fill=rb.RED)
    for line in lines:
        d.text((92, y), line, font=f, fill=rb.WHITE)
        y += step
    mark, tag = rb.wordmark(34), rb.font(30, True)            # one small line in the corner, away from the faces
    img.alpha_composite(mark, (30, 26))
    d = ImageDraw.Draw(img)
    x = 30 + mark.width
    d.rectangle([x, 26, x + 32 + int(tag.getlength(day_ne)), 26 + mark.height - 1], fill=rb.RED)
    d.text((x + 16, 26 + mark.height // 2), day_ne, font=tag, fill=rb.WHITE, anchor="lm")
    img.convert("RGB").save(path)


def package(dossier):
    board = json.loads((dossier / "production/storyboard.json").read_text(encoding="utf-8"))
    facts = dossier / "facts/breaking_24h_segmented.json"
    data = json.loads(facts.read_text(encoding="utf-8")) if facts.is_file() else {"buckets": []}
    stories = {s["story_id"]: s for b in data["buckets"] for s in b["stories"]}
    labels = {k: v["label_en"] for k, v in json.loads(rb.SCHEMA.read_text(encoding="utf-8"))["segments"].items()}
    day = re.search(r"\d{4}-\d{2}-\d{2}", dossier.name).group(0)
    name = edition(dossier.name)[0]
    day_ne = f"{date.fromisoformat(day):%d %b %Y}" + (f" ({name})" if name else "")
    out = dossier / "production"
    lead = lead_beat(board)

    headline = lead.get("lower_third_title_ne", "")
    room = TITLE_MAX - len(f" | {CHANNEL} | {day_ne}")
    title = f"{headline if len(headline) <= room else headline[:room - 1].rstrip() + '…'} | {CHANNEL} | {day_ne}"
    (out / "youtube_title.txt").write_text(title + "\n", encoding="utf-8")

    starts, exact = timings(dossier, board)
    marks = chapters(board, starts, labels)
    recap = next((b for b in board if b.get("role") == "recap"), None)
    summary = rb.SENTENCE.split(recap["narration_text_ne"].strip())[1:] if recap else []
    if not summary:
        summary = list(dict.fromkeys(b["lower_third_title_ne"] for b in board if b.get("story_id")))[:3]
    lines = [f"{CHANNEL} — {rb.TAGLINE.format(rb.window(dossier))}, {day_ne}.", "", *summary, "",
             "How we rank: by how many people a story affects, how serious and lasting it is, and how far it reaches beyond one country. No nation comes first.", "", "Chapters:",
             *[f"{stamp(t)} {name}" for t, name in marks]]
    if not exact:
        lines.append("(chapter times estimated: narration audio not found; regenerate after the render)")
    lines += ["", "Sources:"]
    script = out / "written.json"
    script = json.loads(script.read_text(encoding="utf-8"))["stories"] if script.is_file() else {}
    for sid in dict.fromkeys(b["story_id"] for b in board if b.get("story_id")):
        if sid in stories:
            s, beat = stories[sid], next(b for b in board if b.get("story_id") == sid)
            lines.append(f"{beat.get('rank', '•')}. {beat['lower_third_title_ne']} — {beat.get('lower_third_source_ne', '').removeprefix('Source:').strip() or s['outlet']}: {s['url']}")
            lines += [f"   {stories[i]['outlet']}: {stories[i]['url']}" for i in script.get(sid, {}).get("also", []) if i in stories]
    lines += ["", DISCLOSURE, "Stories are based on reports by the outlets listed; photos and videos belong to the sources credited on screen.",
              "Spotted a mistake? Tell us in the comments; corrections are published in the next bulletin."]
    (out / "youtube_description.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    thumbnail(dossier, board, lead, day_ne, out / "thumbnail.png")

    clips = [f"{b['beat_id']} `{b['asset_ref']}` — {b['lower_third_title_ne']}" for b in board if b["visual_type"] == "BROLL_CLIP"]
    chosen = dossier / "production/shots.json"
    clips += [f"{s['title']} ({s['credit']}) — {stories.get(sid, {}).get('headline', sid)}" for sid, row in (json.loads(chosen.read_text(encoding="utf-8")) if chosen.is_file() else {}).items()
              for s in row if s["kind"] == "clip" and not s.get("start")]
    review = [f"# Review before upload — {day}", "", "Tick every box; do not upload with an open box.", "",
              f"- [ ] Watch the whole video ({len(board)} beats): narration matches the pictures and lower thirds.",
              "- [ ] Every clip shows the same event as its story (ChatGPT looked at each one before):",
              *([f"  - [ ] {c}" for c in clips] or ["  - (no clips today)"]),
              "- [ ] No dead, injured or grieving people shown; nothing graphic in the first 15 seconds.",
              "- [ ] Spot-check 3 numbers against the source articles (links in youtube_description.md).",
              "- [ ] Allegations are said as allegations; every story names its source.",
              "- [ ] Thumbnail (thumbnail.png) and title (youtube_title.txt) promise nothing the video does not show.",
              "- [ ] YouTube Studio: paste title and description, upload the thumbnail; Altered or synthetic content = **Yes** (AI voice);",
              "      category News & Politics; not made for kids.", "", "Signed: ____________  Date: ________"]
    (out / "REVIEW.md").write_text("\n".join(review) + "\n", encoding="utf-8")
    return title, marks


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dossier_dir", type=Path)
    args = parser.parse_args()
    title, marks = package(args.dossier_dir.resolve())
    print(f"YouTube package: {title} ({len(marks)} chapters)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
