"""Free photos of the places in a reel, looked at before the video is made.

WRITER=codex python -m pipeline.places story.json      adds "places" to every story that has none
A photo is found by a name alone: in January 2027 a wastewater plant stood for Washington and the US embassy for a shipyard.
Not looked at, or not right: not used. The story then has its clips, the press photo and the map.
"""
import json
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

from .footage import FITS, shown
from .media import photos, wanted
from .write import ask, obj, text

MOST = 3  # candidates for a story


def look(s: dict, n: int, folder: Path, used: set[str]) -> list[dict]:
    if len(s.get("clips", [])) > 1:  # build.py shows no photos then
        return []
    found = photos([q for q in wanted(s) if q not in s.get("avoid", [])], s["countries"][:3], folder, n, used, MOST)
    if not found:
        return []
    story = f"{s['strap']}. " + " ".join(b["text"] for b in s["beats"])
    told = "\n".join(f"{i}. {story} The screen calls this picture \"{p['title']}\"; the archive calls it {p['page'].rpartition('File:')[2]}" for i, p in enumerate(found, 1))
    row = {"type": "array", "minItems": len(found), "maxItems": len(found), "items": obj(seen=text(80), fits={"type": "boolean"})}
    try:
        answers = ask(FITS.format(n=len(found), stories=told), obj(pictures=row), 60 * len(found), image=[shown(Image.open(folder / Path(p["src"]).name)) for p in found])["pictures"]
    except (RuntimeError, OSError, ValueError, KeyError) as e:
        print("place photos not looked at, so not used:", str(e)[:120], flush=True)
        return []
    for p, v in zip(found, answers):
        print(f"  place for {s['strap']}: {p['title']}:", v, flush=True)
    return [{k: p[k] for k in ("title", "credit", "full_credit", "page", "image")} for p, v in zip(found, answers) if v["fits"]]


def main(file: Path) -> None:
    script, used = json.loads(file.read_text()), set()
    todo = [(n, s) for n, s in enumerate(script["stories"]) if "places" not in s]
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(3) as pool:
        for (_, s), kept in zip(todo, pool.map(lambda job: look(job[1], job[0], Path(tmp), used), todo)):
            s["places"] = kept
    file.write_text(json.dumps(script, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
