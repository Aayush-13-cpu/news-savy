"""Uploads to YouTube, Facebook and TikTok. watchdog.py calls it; by hand it only makes the logins, on a computer with a browser.

python upload.py login youtube     needs client_id and client_secret of a Google "Desktop app"
python upload.py login tiktok      needs client_key and client_secret; register the redirect http://127.0.0.1:8723/callback/
python upload.py login facebook    needs app_id, app_secret, page_id and a fresh user_token from the Graph API Explorer

They stay in secrets.json: {"youtube": {...}, "tiktok": {...}, "facebook": {...}}. A platform without a login is skipped.
"""
import base64
import hashlib
import json
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import requests

SECRETS = Path(__file__).resolve().parent / "secrets.json"
YOUTUBE = "https://www.googleapis.com/upload/youtube/v3"
GRAPH, GRAPH_VIDEO = "https://graph.facebook.com/v27.0", "https://graph-video.facebook.com/v27.0"
TIKTOK = "https://open.tiktokapis.com/v2"
CHUNK = 10_000_000
OAUTH = {
    "youtube": {"page": "https://accounts.google.com/o/oauth2/v2/auth", "token": "https://oauth2.googleapis.com/token", "id": "client_id", "back": "http://127.0.0.1:8723",
                "ask": {"scope": "https://www.googleapis.com/auth/youtube", "access_type": "offline", "prompt": "consent"}},
    "tiktok": {"page": "https://www.tiktok.com/v2/auth/authorize/", "token": f"{TIKTOK}/oauth/token/", "id": "client_key", "back": "http://127.0.0.1:8723/callback/",
               "ask": {"scope": "video.upload"}},
}


class Unsure(Exception):
    """The platform may have published it. Trying again could publish it twice, so a person has to look."""


def load() -> dict:
    return json.loads(SECRETS.read_text()) if SECRETS.exists() else {}


def save(name: str, **new: str) -> None:
    data = load()
    data[name] |= new
    part = SECRETS.with_name("secrets.json.part")  # TikTok's old token is dead once the new one is here: never lose it halfway
    part.touch(0o600)
    part.write_text(json.dumps(data, indent=2))
    part.replace(SECRETS)


def ready(name: str) -> bool:
    return bool(load().get(name, {}).get("page_token" if name == "facebook" else "refresh_token"))


def ok(r: requests.Response) -> dict:
    """Never raise_for_status: its text has the URL, and a URL can hold a token."""
    if not r.ok:
        raise RuntimeError(f"{urlparse(r.url).netloc} answered {r.status_code}: {r.text[:300]}")
    return r.json() if r.content else {}


def final(url: str, **kwargs) -> dict:
    """The one call that publishes."""
    try:
        r = requests.post(url, timeout=900, **kwargs)
    except requests.RequestException as e:
        raise Unsure(f"no answer to the publishing call: {type(e).__name__}") from None
    if r.status_code >= 500:
        raise Unsure(f"the publishing call ended with {r.status_code}")
    return ok(r)


# ---------- logins ----------

def tokens(name: str, **form: str) -> str:
    o, me = OAUTH[name], load()[name]
    got = ok(requests.post(o["token"], timeout=60, data={o["id"]: me[o["id"]], "client_secret": me["client_secret"], **form}))
    if "access_token" not in got:  # TikTok reports errors with status 200
        raise RuntimeError(f"{name} login: {got.get('error')}: {got.get('error_description')}")
    if got.get("refresh_token"):
        save(name, refresh_token=got["refresh_token"])
    return got["access_token"]


def access(name: str) -> str:
    return tokens(name, grant_type="refresh_token", refresh_token=load()[name]["refresh_token"])


def login(name: str) -> None:
    if name == "facebook":
        me = load()[name]
        user = ok(requests.post(f"{GRAPH}/oauth/access_token", timeout=60, data={"grant_type": "fb_exchange_token", "client_id": me["app_id"], "client_secret": me["app_secret"],
                                                                                 "fb_exchange_token": me["user_token"]}))["access_token"]
        # a Page token made from a long-lived user token does not expire
        page = ok(requests.get(f"{GRAPH}/{me['page_id']}", timeout=60, params={"fields": "name,access_token"}, headers={"Authorization": f"Bearer {user}"}))
        save(name, page_token=page["access_token"], user_token="")
        return print(f"Facebook is ready for the page {page['name']}")
    o, state, verifier, answer = OAUTH[name], secrets.token_urlsafe(16), secrets.token_urlsafe(48), {}
    digest = hashlib.sha256(verifier.encode())
    challenge = digest.hexdigest() if name == "tiktok" else base64.urlsafe_b64encode(digest.digest()).decode().rstrip("=")  # TikTok wants hex

    class Back(BaseHTTPRequestHandler):
        def do_GET(self):
            q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            if q.get("state") == state:
                answer.update(q)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"You can close this page.")

        def log_message(self, *args):  # the address holds the login code
            pass

    url = f"{o['page']}?" + urlencode({o["id"]: load()[name][o["id"]], "response_type": "code", "redirect_uri": o["back"], "state": state,
                                       "code_challenge": challenge, "code_challenge_method": "S256", **o["ask"]})
    print(f"Log in with the News Savy account:\n{url}")
    with HTTPServer(("127.0.0.1", 8723), Back) as server:
        webbrowser.open(url)
        while not answer:
            server.handle_request()
    if "code" not in answer:
        raise SystemExit(f"{name} refused: {answer.get('error')}")
    token = tokens(name, grant_type="authorization_code", code=answer["code"], redirect_uri=o["back"], code_verifier=verifier)
    if name == "youtube":
        mine = ok(requests.get("https://www.googleapis.com/youtube/v3/channels", params={"part": "snippet", "mine": "true"}, headers={"Authorization": f"Bearer {token}"}, timeout=60))
        print("Channel:", *(c["snippet"]["title"] for c in mine.get("items", [])))
    print(f"{name} is ready")


# ---------- platforms ----------

def youtube(video: Path, title: str, text: str, thumbnail: Path | None = None, tags: list[str] = (), at: datetime | None = None) -> str:
    """at: YouTube publishes it itself at that time, and has the HD version ready by then."""
    auth, size, sent = {"Authorization": f"Bearer {access('youtube')}"}, video.stat().st_size, 0
    while len(text.encode()) > 4900:  # YouTube takes 5000 bytes
        text = text.rstrip().rpartition("\n")[0]
    body = {"snippet": {"title": re.sub("[<>]", "", title)[:100], "description": re.sub("[<>]", "", text), "categoryId": "25", "defaultLanguage": "en", "defaultAudioLanguage": "en", "tags": list(tags)},
            "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True}}
    if at:
        body["status"] |= {"privacyStatus": "private", "publishAt": f"{at.astimezone(timezone.utc):%Y-%m-%dT%H:%M:%SZ}"}
    r = requests.post(f"{YOUTUBE}/videos", params={"uploadType": "resumable", "part": "snippet,status"}, json=body, timeout=60,
                      headers=auth | {"X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"})
    ok(r)
    session = r.headers["Location"]
    for wait in (10, 60, 300, 900, 0):
        try:
            with video.open("rb") as f:
                f.seek(sent)
                r = requests.put(session, data=f, headers={"Content-Range": f"bytes {sent}-{size - 1}/{size}"}, timeout=3600)
            broken = r.status_code >= 500
        except requests.RequestException:
            broken = True
        if broken:  # ask how much arrived: perhaps all of it
            time.sleep(wait)
            try:
                r = requests.put(session, headers={"Content-Range": f"bytes */{size}"}, timeout=60)
            except requests.RequestException:
                continue
        if r.status_code == 308:
            sent = int(r.headers["Range"].split("-")[1]) + 1 if "Range" in r.headers else 0
        elif r.status_code < 500:
            break
    else:
        raise Unsure("the connection dropped again and again")
    made = ok(r)["id"]
    if thumbnail:
        try:
            ok(requests.post(f"{YOUTUBE}/thumbnails/set", params={"videoId": made}, data=thumbnail.read_bytes(), headers=auth | {"Content-Type": "image/png"}, timeout=120))
        except (requests.RequestException, RuntimeError) as e:  # the video is out, so this must not start it again
            print(f"youtube: no thumbnail, add it by hand: {type(e).__name__}", flush=True)
    return made


def facebook(video: Path, title: str, text: str, thumbnail: Path | None = None, tags: list[str] = (), at: datetime | None = None) -> str:
    """Page videos, for the reel too: the Reels endpoint refuses more than 90 seconds."""
    me = load()["facebook"]
    url, auth = f"{GRAPH_VIDEO}/{me['page_id']}/videos", {"access_token": me["page_token"]}
    want = ok(requests.post(url, data=auth | {"upload_phase": "start", "file_size": video.stat().st_size}, timeout=60))
    made, session = want["video_id"], want["upload_session_id"]
    with video.open("rb") as f:
        while want["start_offset"] != want["end_offset"]:
            f.seek(int(want["start_offset"]))
            piece = f.read(int(want["end_offset"]) - int(want["start_offset"]))
            want = ok(requests.post(url, data=auth | {"upload_phase": "transfer", "upload_session_id": session, "start_offset": want["start_offset"]}, files={"video_file_chunk": piece}, timeout=900))
    final(url, data=auth | {"upload_phase": "finish", "upload_session_id": session, "title": title.replace(" #shorts", ""), "description": text}
          | ({"published": "false", "scheduled_publish_time": int(at.timestamp())} if at else {}))
    if thumbnail:
        try:
            ok(requests.post(f"{GRAPH}/{made}/thumbnails", data=auth | {"is_preferred": "true"}, files={"source": thumbnail.read_bytes()}, timeout=120))
        except (requests.RequestException, RuntimeError) as e:
            print(f"facebook: no thumbnail, add it by hand: {type(e).__name__}", flush=True)
    return made


def facebook_photo(picture: Path, text: str) -> str:
    me = load()["facebook"]
    return final(f"{GRAPH}/{me['page_id']}/photos", data={"access_token": me["page_token"], "caption": text}, files={"source": picture.read_bytes()})["id"]


def tiktok(video: Path) -> str:
    """A draft in the TikTok inbox, finished by hand in the app: TikTok lets only audited apps post in public, and does not audit tools for one's own account."""
    size = video.stat().st_size
    chunk, count = (CHUNK, size // CHUNK) if size >= CHUNK else (size, 1)  # the last piece takes the rest
    r = ok(requests.post(f"{TIKTOK}/post/publish/inbox/video/init/", headers={"Authorization": f"Bearer {access('tiktok')}"}, timeout=60,
                         json={"source_info": {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk, "total_chunk_count": count}}))
    with video.open("rb") as f:
        for i in range(count):
            piece = f.read(chunk if i < count - 1 else -1)
            sent = requests.put(r["data"]["upload_url"], data=piece, timeout=900, headers={"Content-Type": "video/mp4", "Content-Range": f"bytes {i * chunk}-{i * chunk + len(piece) - 1}/{size}"})
            if not sent.ok:
                raise RuntimeError(f"tiktok refused piece {i + 1} of {count}: {sent.status_code}")
    return r["data"]["publish_id"]


def slideshow(pictures: list[Path], out: Path) -> None:
    """Four seconds for each picture, upright, with a silent track."""
    with tempfile.TemporaryDirectory() as tmp:
        for i, p in enumerate(pictures):
            shutil.copy(p, f"{tmp}/{i}.jpg")
        subprocess.run(["ffmpeg", "-v", "error", "-framerate", "1/4", "-i", f"{tmp}/%d.jpg", "-f", "lavfi", "-t", str(4 * len(pictures)), "-i", "anullsrc=r=48000:cl=stereo", "-r", "30", "-c:v", "libx264", "-c:a", "aac",
                        "-vf", "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=0x0a1c48,setsar=1,format=yuv420p", "-movflags", "+faststart", str(out)], check=True, timeout=600)


def tiktok_posts(pictures: list[Path]) -> str:
    """TikTok takes photos only from a verified web domain, so the posts go as one slideshow."""
    with tempfile.TemporaryDirectory() as tmp:
        slideshow(pictures, Path(tmp) / "posts.mp4")
        return tiktok(Path(tmp) / "posts.mp4")


# ---------- texts ----------

def texts(folder: Path) -> tuple[str, str, list[str]]:
    """Title, description and tags. upload.json gives the title and the first lines; chapters, sources and credits always stay."""
    if reel := (folder / "description.md").exists():
        title, _, text = (folder / "description.md").read_text().partition("\n")
        title = title.replace("**Title:**", "")
    else:
        title, text = (folder / "youtube_title.txt").read_text(), (folder / "youtube_description.md").read_text()
    title, text, tags = title.strip(), text.strip(), []
    if (file := folder / "upload.json").exists():
        new = json.loads(file.read_text())
        title = new["title"].strip() + (" #shorts" if reel else " | News Savy")
        text = f"{new['intro'].strip()}\n\n{' '.join(new['hashtags'])}\n\n{text}"
        for t in new["tags"]:
            if len(",".join([*tags, t])) + 2 * len(tags) + 2 <= 480:  # YouTube takes 500, and counts quotes around phrases
                tags.append(t)
    return title, text, tags


def captions(folder: Path) -> dict[str, str]:
    parts = re.split(r"^===== (\S+) =====$", (folder / "post-captions.txt").read_text(), flags=re.M)
    return {name: text.strip() for name, text in zip(parts[1::2], parts[2::2])}


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "login" or sys.argv[2] not in load():
        sys.exit(__doc__)
    login(sys.argv[2])
