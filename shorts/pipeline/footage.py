"""The pictures that run under the long bulletin: clips of each event, the newsroom's photo, the article itself, a map and free photos of the place.

WRITER=codex python -m pipeline.footage <dossier>      after ChatGPT wrote production/written.json
Writes production/shots.json (story id -> shots in playing order) and the files in production/shots/. ChatGPT looks at every clip and photo first,
with the same rules as for the reel: the right event, filmed for real, no blood, bodies, wounded or grieving people.
"""
import base64
import io
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import requests
from PIL import Image

from . import clips as loader
from .clips import FPS, SITES, fetch_media, posts
from .common import countries, locate
from .media import open_photo, photos
from .write import ask, event_photo, invented, obj, pick, text

DEEP = 5                      # like desk_open.py: these stories have up to three beats, the others one
CLIPS, PLACES = (6, 2), (3, 1)  # for a story in depth, for a short one
PIECE = 5.5                   # seconds that one shot needs; a clip twice as long gives two

FIND = """These are the stories of today's world news bulletin:
{stories}

For each story, in this order, give what finds videos of it:
search: 3 short search phrases, 2 to 4 words each, that people who post a video of this very event would write. Names of places and people, no general words.
places: {most} places in the story to show in a photo, the exact city, building, port or landmark first. Each with its city or country in the name."""


FITS = """These {n} pictures are file photos for a news bulletin, in this order. The story that each one is for:
{stories}

For each picture: fits is true only if a viewer sees at once what it has to do with its story: the place of the event, the building of the institution, the thing or the people the story is about.
False for a photo of another event: older damage for today's attack, a festival or a protest at the building. False for another city than the one of the event, and for another building than the one named.
False for a general view that could stand for anything, for another matter in the same city, such as buses for a theft or a harbour for banks, and for a satellite picture in which the subject cannot be seen."""
COVER = """One of these {n} pictures will stand behind the title of today's world news bulletin on YouTube and open the video. The top story:
{story}

pick: the number of the best picture, or 0 if none will do. A real photograph of this story, strong and clear on a small phone screen: the event itself, or a whole face with open eyes. The lower third gets covered by the title.
Never one with a caption, a title or a graphic in it, a blurred one, or one that shows blood, a body, or wounded or grieving people. Never one with another channel's logo or watermark, also a small one. A file photo of the very place or person is better than that.
words: the title on the picture, 2 to 5 words that say what happened, true and exact, with the names and words of the story. No question, no exclamation mark, nothing that the story does not say."""


def shown(picture: Image.Image) -> str:
    small, data = picture.convert("RGB"), io.BytesIO()
    small.thumbnail((960, 960))
    small.save(data, "JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(data.getvalue()).decode()


def drop_strangers(shots: dict, written: dict, folder: Path) -> None:
    """File photos are found by a name alone, so ChatGPT looks whether they mean anything in their story. Not looked at: not used."""
    files = [(sid, s) for sid, row in shots.items() for s in row if s.get("credit", "").startswith("File")]
    if not files:
        return
    try:
        told = "\n".join(f"{i}. {written['stories'][sid]['headline_ne']}. {written['stories'][sid]['beat1'][:250]}" for i, (sid, _) in enumerate(files, 1))
        row = {"type": "array", "minItems": len(files), "maxItems": len(files), "items": obj(seen=text(80), fits={"type": "boolean"})}
        answers = ask(FITS.format(n=len(files), stories=told), obj(pictures=row), 60 * len(files), image=[shown(Image.open(folder / s["file"])) for _, s in files])["pictures"]
    except (RuntimeError, OSError, ValueError, KeyError) as e:
        print("file photos not looked at, so not used:", str(e)[:120])
        answers = [{"seen": "", "fits": False}] * len(files)
    for (sid, s), v in zip(files, answers):
        print(f"  file photo for {sid}:", v)
        if not v["fits"]:
            shots[sid].remove(s)


def cover(sid: str, shots: list[dict], images: list[dict], w: dict, dossier: Path) -> None:
    """The picture and the words of the thumbnail: production/cover.jpg and cover.json. Without them package_youtube.py takes the first photo."""
    folder, found = dossier / "production/shots", []
    for s in sorted((s for s in shots if s["kind"] == "photo"), key=lambda s: s["credit"].startswith("File")):
        found.append((Image.open(folder / s["file"]), s["credit"]))
    for r in [r for r in images if r.get("story_id") == sid and (dossier / "images" / r["filename"]).is_file()][:4]:
        found.append((Image.open(dossier / "images" / r["filename"]), r.get("outlet", "")))
    for s in [s for s in shots if s["kind"] == "clip" and not s.get("start")][:4]:
        for part in (0.15, 0.5, 0.85):
            jpg = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{s['seconds'] * part:.2f}", "-i", str(folder / s["file"]), "-frames:v", "1", "-q:v", "2", "-f", "mjpeg", "-"], capture_output=True, timeout=60).stdout
            if jpg:
                found.append((Image.open(io.BytesIO(jpg)), s["credit"]))
    found = [(p, c) for p, c in found if p.width >= 640 and p.width > p.height][:14]
    if not found:
        return
    told = w["headline_ne"] + "\n" + " ".join(w[b] for b in ("beat1", "beat2", "beat3") if w.get(b))
    got = ask(COVER.format(n=len(found), story=told), obj(seen=text(120), pick={"type": "integer", "minimum": 0, "maximum": len(found)}, words=text(40)), 120, image=[shown(p) for p, _ in found])
    print("cover:", len(found), "pictures", got)
    if not got["pick"]:
        return
    picture, credit = found[got["pick"] - 1]
    picture.convert("RGB").save(dossier / "production/cover.jpg", quality=95)
    good = 2 <= len(got["words"].split()) <= 6 and not invented(got["words"], told)
    (dossier / "production/cover.json").write_text(json.dumps({"words": got["words"].strip(" .!") if good else "", "credit": credit}, ensure_ascii=False))


def order(clips: list[dict], stills: list[dict]) -> list[dict]:
    """Footage first and most, with a still after the first clip and then after every second one. Second halves of clips come late."""
    moving = [c | {"start": 0.0} for c in clips] + [c | {"start": round(c["seconds"] - PIECE, 2)} for c in clips if c["seconds"] >= 2 * PIECE]
    still, out = list(stills), []
    for i, c in enumerate(moving):
        out.append(c)
        if i % 2 == 0 and still:
            out.append(still.pop(0))
    return out + still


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
        stills.append({"kind": "article", "outlet": fact["outlet"], "headline": fact["headline"], "published": fact["published_npt"][:10], "page": fact["url"]})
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
    drop_strangers(shots, written, folder)
    (dossier / "production/shots.json").write_text(json.dumps(shots, indent=1, ensure_ascii=False))
    try:
        fact = facts[ids[0]]
        cover(ids[0], shots[ids[0]], [r | {"outlet": fact["outlet"]} for r in images], written["stories"][ids[0]], dossier)
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
        print("no cover chosen, the thumbnail takes the first photo:", str(e)[:120])
    print(sum(s["kind"] == "clip" for r in shots.values() for s in r), "moving shots,", sum(s["kind"] != "clip" for r in shots.values() for s in r), "stills for", len(ids), "stories")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
