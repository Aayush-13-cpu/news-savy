"""The pictures that run under the long bulletin: clips of each event, the newsroom's photo, the article itself, a map and free photos of the place.

WRITER=codex python -m pipeline.footage <dossier>      after ChatGPT wrote production/written.json
Writes production/shots.json (story id -> shots in playing order) and the files in production/shots/. ChatGPT looks at every clip and photo first,
with the same rules as for the reel: the right event, filmed for real, no blood, bodies, wounded or grieving people.
"""
import json
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import requests

from . import clips as loader
from .clips import FPS, SITES, fetch_media, posts
from .common import countries, locate
from .media import open_photo, photos
from .write import ask, event_photo, obj, pick, text

DEEP = 5                      # like desk_open.py: these stories have up to three beats, the others one
CLIPS, PLACES = (6, 2), (3, 1)  # for a story in depth, for a short one
PIECE = 5.5                   # seconds that one shot needs; a clip twice as long gives two

FIND = """These are the stories of today's world news bulletin:
{stories}

For each story, in this order, give what finds videos of it:
search: 3 short search phrases, 2 to 4 words each, that people who post a video of this very event would write. Names of places and people, no general words.
places: {most} places in the story to show in a photo, the exact city, building, port or landmark first. Each with its city or country in the name."""


def order(clips: list[dict], stills: list[dict]) -> list[dict]:
    """Footage first and most, with a still after the first clip and then after every second one. Second halves of clips come late."""
    moving = [c | {"start": 0.0} for c in clips] + [c | {"start": round(c["seconds"] - PIECE, 2)} for c in clips if c["seconds"] >= 2 * PIECE]
    still, out = list(stills), []
    for i, c in enumerate(moving):
        out.append(c)
        if i % 2 == 0 and still:
            out.append(still.pop(0))
    return out + still


def excerpt(said: str, most: int = 165) -> str:
    """The first words of an article for its card, without the page's own labels and never broken off inside a word."""
    said = re.sub(r"^\W*(Published|Updated)\b\W*", "", " ".join(said.split()))
    return said if len(said) <= most else said[:most].rsplit(" ", 1)[0].rstrip(",;:- ") + "…"


def save(post: dict, folder: Path, name: str) -> dict | None:
    """The part of a clip that ChatGPT looked at, in full size and without its sound."""
    m = next((m for m in post["media"] if m["kind"] == "video"), post["media"][0])
    raw, video = folder / f"{name}.raw", m["kind"] == "video"
    file = folder / f"{name}.{'mp4' if video else 'jpg'}"
    try:
        fetch_media(m["url"], raw)
        start = 0.0
        if video:
            length = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(raw)], check=True, capture_output=True, text=True).stdout)
            start = max(0.0, min(length * 0.15, 4, length - 12))  # as in clips.cut
        how = ["-t", f"{post['seconds']:.2f}", "-an", "-vf", "scale=-2:'min(1080,ih)',fps=25,format=yuv420p", "-c:v", "libx264", "-preset", "fast", "-crf", "20"] if video else ["-frames:v", "1", "-q:v", "2"]
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.2f}", "-i", str(raw), *how, str(file)], check=True, timeout=300)
        day = datetime.fromisoformat(post["time"]).strftime("%d %b")
        shot = {"file": file.name, "credit": f"{post['name']} on {SITES[post['site']]}, {day}", "page": post["url"], "title": post["title"]}
        return shot | ({"kind": "clip", "seconds": post["seconds"]} if video else {"kind": "photo"})
    except (requests.RequestException, OSError, ValueError, subprocess.SubprocessError) as e:
        print(f"clip failed {post['url']}: {str(e)[:120]}")
        return None
    finally:
        raw.unlink(missing_ok=True)


def main(dossier: Path) -> None:
    written = json.loads((dossier / "production/written.json").read_text())
    facts = {s["story_id"]: s for b in json.loads((dossier / "facts/breaking_24h_segmented.json").read_text())["buckets"] for s in b["stories"]}
    images = json.loads((dossier / "images/manifest.json").read_text()).get("images", []) if (dossier / "images/manifest.json").exists() else []
    folder = dossier / "production/shots"
    folder.mkdir(parents=True, exist_ok=True)
    ids, found, used, used_photos = written["order"], posts(), set(), set()
    print(len(found), "posts with a video or photo")
    listed = "\n".join(f"{i}. {written['stories'][s]['headline_ne']}. {written['stories'][s]['beat1'][:300]}" for i, s in enumerate(ids, 1))
    row = obj(search={"type": "array", "minItems": 3, "maxItems": 3, "items": text(50)}, places={"type": "array", "minItems": 1, "maxItems": PLACES[0], "items": text(60)})
    find = ask(FIND.format(stories=listed, most=PLACES[0]), obj(stories={"type": "array", "minItems": len(ids), "maxItems": len(ids), "items": row}), 2000)["stories"]

    def one(n: int) -> list[dict]:
        sid, w, short = ids[n], written["stories"][ids[n]], n >= DEEP
        fact, told = facts[sid], [w[b] for b in ("beat1", "beat2", "beat3") if w.get(b)]
        iso = next((i for i in (w.get("nation"), *((p or {}).get("iso") for p in map(locate, find[n]["places"]))) if i in countries()), None)
        story = {"headline": w["headline_ne"], "strap": "", "search": find[n]["search"], "countries": [iso or "US"], "beats": [{"text": t, "focus": find[n]["places"][0]} for t in told]}
        clips, stills = [], []
        try:
            chosen = pick(story, found, used, CLIPS[short])
        except (RuntimeError, ValueError) as e:  # one story without clips must not cost the others theirs
            print(f"no clips for {sid}: {str(e)[-120:]}")
            chosen = []
        for i, p in enumerate(chosen):
            if shot := save(p, folder, f"{sid}_{i}"):
                (clips if shot["kind"] == "clip" else stills).append(shot)
        try:
            lead = [{"image": r["source_url"], "url": r.get("article_url", fact["url"]), "source": fact["outlet"]} for r in images if r.get("story_id") == sid]
            if p := event_photo({"items": lead}, story):
                open_photo(p["url"]).save(folder / f"{sid}_photo.jpg", quality=95)
                stills.insert(0, {"kind": "photo", "file": f"{sid}_photo.jpg", "credit": p["source"], "page": p["page"]})
        except (requests.RequestException, OSError, ValueError) as e:
            print(f"article photo failed for {sid}: {str(e)[:80]}")
        stills.append({"kind": "map"})
        stills.append({"kind": "article", "outlet": fact["outlet"], "headline": fact["headline"], "published": fact["published_npt"][:10], "excerpt": excerpt(fact.get("text_excerpt") or fact.get("summary") or ""), "page": fact["url"]})
        for p in photos(find[n]["places"], [iso] if iso else [], folder, n + 100, used_photos, PLACES[short], (1920, 1080)):
            stills.append({"kind": "photo", "file": Path(p["src"]).name, "credit": f"File, {p['full_credit']}", "page": p["page"]})
        print(f"{n + 1}. {w['headline_ne']}: {len(clips)} clips, {len(stills)} stills", flush=True)
        return order(clips, stills)

    shots, seen = {}, set()  # two stories looked at the same time can pick one post
    with tempfile.TemporaryDirectory() as kept, ThreadPoolExecutor(2) as pool:
        loader.KEEP = Path(kept)
        for sid, row in zip(ids, pool.map(one, range(len(ids)))):
            shots[sid] = [s for s in row if s["kind"] in ("map", "article") or (s["page"], s.get("start")) not in seen]
            seen |= {(s["page"], s.get("start")) for s in shots[sid] if "page" in s}
            (dossier / "production/shots.json").write_text(json.dumps(shots, indent=1, ensure_ascii=False))  # after each story: a time limit keeps what is there
    print(sum(s["kind"] == "clip" for r in shots.values() for s in r), "moving shots,", sum(s["kind"] != "clip" for r in shots.values() for s in r), "stills for", len(ids), "stories")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
