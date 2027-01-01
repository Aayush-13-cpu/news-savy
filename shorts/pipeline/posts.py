"""The day's five news posts, one for each of the first stories of the video: a real photo of the event and the title.
Writes work/posts.json for engine/post.html, and the captions to paste.

python -m pipeline.posts stories/x.json      after pipeline.build
"""
import json
import re
import sys
from pathlib import Path

import requests

from .common import CHANNEL, ROOT, WORK, countries
from .media import open_photo

POSTS, LEAST = 5, 4  # a package needs at least four


def picture(story: dict, made: dict, dest: Path) -> dict | None:
    """The newsroom's photo of the event, else the best moment of a clip of it, else a file photo of the place that says so."""
    if p := story.get("photo"):
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            open_photo(p["url"]).save(dest, quality=95)
            return {"src": f"/work/{dest.relative_to(WORK)}", "credit": p["source"], "by": f"{p['source']} {p['page']}", "event": True}
        except (requests.RequestException, OSError, ValueError) as e:
            print(f"article photo failed {p['url']}: {str(e)[:80]}")
    cards = [c for b in made["beats"] for c in b["cards"] if c["kind"] == "news"]
    for c in sorted(cards, key=lambda c: not c.get("frames")):
        src = c["src"] + "/still.jpg" if c.get("frames") else c["src"]
        if (ROOT / src.lstrip("/")).is_file() and "/flags/" not in src and "/reports/" not in src:
            return {"src": src, "credit": c["credit"], "by": c["by"], "event": bool(c.get("frames"))}
    if card := next((c for c in cards if "/reports/" in c["src"]), None):
        return {"src": card["src"], "credit": story["source"], "by": "", "event": False, "report": True}
    return None


def posts(plan: dict, script: dict) -> list[dict]:
    """Stories with a picture of the event come first, then in the order of the video."""
    out = []
    for n, (s, made) in enumerate(zip(script["stories"], plan["stories"])):
        if not (found := picture(s, made, WORK / "posts" / f"{n}.jpg")):
            print(f"no picture for {s['headline']}")
            continue
        title = re.sub(r"\s+([:;,.?!])", r"\1", s.get("strap") or s["headline"])
        out.append(found | {"n": n, "title": title, "tags": [countries()[i]["name"] for i in s["countries"][:2]],
                            "caption": "\n\n".join([title, " ".join(b["text"] for b in s["beats"]), f"Source: {s['source']} {s['url']}"])})
    real = sorted((p for p in out if not p.get("report")), key=lambda p: (not p["event"], p["n"]))[:POSTS]
    cards = [p for p in out if p.get("report")][:max(0, LEAST - len(real))]  # a headline only when there are too few pictures
    chosen = sorted(real + cards, key=lambda p: p["n"])
    return [p | {"file": f"post-{i}.jpg"} for i, p in enumerate(chosen, 1)]


def caption(post: dict) -> str:
    tags = " ".join("#" + re.sub(r"\W", "", t) for t in [CHANNEL["name"], *post["tags"], "WorldNews", "News"])
    return "\n\n".join(filter(None, [post["caption"], f"Picture: {post['by']}" if post["by"] else "", f"Watch the full bulletin on YouTube and follow {CHANNEL['name']}.", tags]))


if __name__ == "__main__":
    made = posts(json.loads((WORK / "plan.json").read_text()), json.loads(Path(sys.argv[1]).read_text()))
    (WORK / "posts.json").write_text(json.dumps({"theme": CHANNEL["theme"], "posts": made}, ensure_ascii=False))
    (WORK / "post-captions.txt").write_text("\n\n\n".join(f"===== {p['file']} =====\n\n{caption(p)}" for p in made) + "\n")
    print(len(made), "posts")
