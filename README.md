# News Savy: the daily world news videos

One command makes the long bulletin (8 to 20 minutes, 1920×1080) and the daily reel (1080×1920) with five news posts, all from the last hours of world news.

```bash
python3 generate.py                      # the long bulletin and the reel with its posts, side by side
python3 generate.py long --hours 24      # only the bulletin (12 hours by default)
python3 generate.py long --redo ID       # voice and render an existing bulletin again
python3 generate.py short                # only the reel and posts
python3 generate.py short --redo TAG     # render a reel and its posts again
python3 generate.py review TAG           # download and review a finished release, for example after a restart
python3 generate.py publish LONG REEL    # publish the package again, for example after --redo
python3 generate.py short --story F      # render the hand-written story shorts/stories/F
```

The only public release is the package `news-savy-<id>`, and it appears when the bulletin, the reel and at least four posts are all there. Until then each half waits in a draft release that only the owner sees: `bulletin-<id>` and `news-<date>-<time>`. A copy lands in `output/<release>/`.

## Who does what

| Step | Long bulletin | Reel and posts | Where |
|---|---|---|---|
| Scrape | `news_24h/scripts/news_24h.py` | `shorts/pipeline/scrape.py` | GitHub / this computer |
| Rank, write, choose pictures | **ChatGPT** by the rules in `news_24h/DESK.md` | **ChatGPT**, through `shorts/pipeline/write.py` | this computer |
| Check facts and format | `desk_open.py build`, `verify_dossier.py` | the checks in `write.py` | this computer |
| Clips, photos, articles | `shorts/pipeline/footage.py` for both kinds of story; **ChatGPT** looks at each one | `shorts/pipeline/clips.py` | this computer |
| Voice | Microsoft neural voice (`voice_open.py`) | Kokoro, open source (`audio.py`) | GitHub |
| Render | `render_bulletin.py`, `package_youtube.py` | `build.py`, `posts.py`, `render.mjs` | GitHub |
| Thumbnail | **ChatGPT** picks the picture and the words (`footage.py`), `package_youtube.py` draws it; the same picture opens the video | no, YouTube takes a frame | this computer / GitHub |
| Last look and corrections | **ChatGPT** writes `CODEX_REVIEW.md` | the same | this computer |
| Publish, upload, repair | `watchdog.py`, `upload.py` | the same | this computer |

If codex cannot write (usage limit, no login), an open model on GitHub writes that day's script: Gemma 4 for the bulletin, Qwen 3.5 for the reel. The program says so.

The ChatGPT login stays on this computer. Never put it into this public repository, not even as a secret.

## Set up a computer or server

Needs Python 3.13, `git`, `ffmpeg`, the GitHub CLI and Codex. No graphics card; the heavy work is on GitHub.

```bash
gh auth login && codex login
python3 -m venv .venv && .venv/bin/pip install -r shorts/requirements.txt   # enough to run generate.py
```

### Move it to a server

Any Linux server with systemd, 2 processors, 4 GB of memory and 10 GB of free disk; it may have other work. News Savy gets its own user without administrator rights, and half of the machine at most. Once, as root, with your computer's public key:

```bash
useradd -m -s /bin/bash newssavy && chmod 700 /home/newssavy
install -d -m 700 -o newssavy -g newssavy /home/newssavy/.ssh
echo 'ssh-ed25519 YOUR-PUBLIC-KEY' > /home/newssavy/.ssh/authorized_keys && chown newssavy: /home/newssavy/.ssh/authorized_keys
d=/etc/systemd/system/user-$(id -u newssavy).slice.d && mkdir -p $d
printf '[Slice]\nCPUQuota=%s%%\nCPUWeight=20\nIOWeight=20\nMemoryMax=50%%\nTasksMax=500\n' $(($(nproc) * 50)) > $d/news-savy.conf
systemctl daemon-reload && loginctl enable-linger newssavy
```

Everything else as that user:

```bash
ssh -L 8724:127.0.0.1:8724 newssavy@server                  # from your computer; the tunnel is for the vidIQ login
git clone https://github.com/Aayush-13-cpu/news-savy.git && cd news-savy
bash server.sh && export PATH="$HOME/.local/bin:$PATH"      # installs everything inside the home folder
gh auth login --web                                         # opens nothing; type its code on your computer
codex login --device-auth                                   # the same
codex mcp add vidiq --url https://mcp.vidiq.com/mcp
codex -c mcp_oauth_callback_port=8724 mcp login vidiq       # open its link on your computer
```

Then, in a second terminal on your computer: `scp secrets.json newssavy@server:news-savy/`. Last, on the server: `bash server.sh start`. It tests every login and starts nothing while one is missing. `bash server.sh stop` stops it. Run the watchdog in one place only, or everything is uploaded twice.

`CODEX_MODEL` chooses another ChatGPT model than the one in `codex.py`. To develop the scraper or the long renderer locally, install `requirements.txt` and the system tools it names.

## Every day by itself

`watchdog.py` makes one edition a day from 9:30 New York time (the last 24 hours of news), publishes the package on GitHub when all of it is there, and uploads it for the times below. On a server, `server.sh start` sets a timer for every 30 minutes; elsewhere cron does it. Each round goes on with what is not done. cron does not know your shell's PATH, so the first line names the folders of `codex`, `gh` and `ffmpeg` (`which codex gh ffmpeg`):

```
PATH=/folder/of/codex:/usr/local/bin:/usr/bin:/bin
*/30 * * * * cd "/path/to/news channel" && mkdir -p logs && flock -n -o .lock timeout 20h .venv/bin/python watchdog.py >> logs/watchdog.log 2>&1
```

A step that fails three times opens a GitHub issue, and GitHub mails you. `python watchdog.py retry STEP` tries it again; `done STEP` skips it. An upload that broke off while it was being published is never sent again by itself, because it could be online already. `gh variable set WATCHDOG --body on` also lets GitHub raise the alarm when the server itself is down.

| | YouTube | Facebook page | TikTok |
|---|---|---|---|
| Bulletin | public, with thumbnail | no | no |
| Reel | public Short | public | draft in the inbox, you tap publish |
| Posts | no API for them | one photo every two hours, with its caption | one slideshow, draft in the inbox |

### When

The viewers with the highest ad prices are in the US, then the UK, Canada and Australia, so all times are New York time and follow its summer time. Change them at the top of `watchdog.py`.

| New York | London | Kathmandu (winter) | |
|---|---|---|---|
| 9:30 | 14:30 | 20:15 | work starts; about two hours, more when something is corrected |
| 12:30, then every 2 hours | 17:30 | 23:15 | posts on Facebook |
| 14:00 | 19:00 | 00:45 | bulletin on YouTube |
| 18:00 | 23:00 | 04:45 | reel on Facebook |
| 19:00 | 00:00 | 05:45 | Short on YouTube |

Why: no study gives hours for news alone. vidIQ (40 million US uploads, 2026) recommends 14:00 to 16:00 Eastern for long videos and evenings for Shorts, and finds that timing matters more for news than for most subjects; Buffer (1.8 million videos) has 19:00 to 20:00 on most days for Shorts. On Facebook, Sprout Social has weekdays from 12:00 to 20:00. 14:00 also reaches London at 19:00. After four weeks, YouTube Studio's *When your viewers are on YouTube* knows better than any study.

Every day has the same times, also the weekend, so an edition begins exactly 24 hours after the last one (an hour more or less on the two days a year when New York changes its clocks). An edition that has not begun six hours after its start is left out, so a server that starts at night publishes nothing old.

### Title, text and tags

`pack.py` lets ChatGPT look at similar channels with vidIQ and write `upload.json`: title, first lines, tags, and the videos it learned from. Numbers and names that are not in the script are sent back. Chapters, sources and credits stay as they are. Set up once: `codex mcp add vidiq --url https://mcp.vidiq.com/mcp && codex mcp login vidiq`. It is asked for at most 6 calls for each video, about 60 credits a day. When vidIQ does not answer, the plain title is used and the log says so. ChatGPT gets only vidIQ's research tools, none that publish or change anything.

When the last look says no, ChatGPT corrects what it found, the video is rendered and looked at again, twice at most (`python3 generate.py correct TAG` does it by hand). Nothing is uploaded unless `CODEX_REVIEW.md` says `UPLOAD: YES`, and a post only with `POST`. To overrule it, change that line in `output/<release>/CODEX_REVIEW.md`, then `python watchdog.py retry approved-long` (or `approved-reel`).

Logins, once, on a computer with a browser. Write what `upload.py` asks for into `secrets.json`, then `python upload.py login youtube` (`facebook`, `tiktok`), and move the file to the server. Use it in one place only: TikTok changes its key at every use. The Google app must be *In production*, because a login of an app in *Testing* ends after 7 days.

## Change things

GitHub builds what is on `main`, so commit and push after a change.

| I want to change | Edit |
|---|---|
| News sources | `news_24h/sources/feeds_24h.json` (stop one with `"enabled": false` and a `disabled_reason`), `shorts/sources.json`, `shorts/accounts.json` |
| Rules for the long script | `news_24h/DESK.md`; story counts and length also in `scripts/verify_dossier.py` and `desk_open.py` |
| Rules for the reel | the prompts in `shorts/pipeline/write.py` |
| What the last look checks | `REVIEW` in `generate.py` |
| Pronunciation | `news_24h/sources/lexicon_ne.json`, `say` in `shorts/channel.json` |
| Voice | `NEWS_EDGE_VOICE` and `TONES` in `voice_open.py`; `voice` in `shorts/channel.json` |
| Colours and brand | top of `render_bulletin.py`; `shorts/channel.json`, `shorts/engine/post.html` |
| Start time, number of tries | `START`, `TRIES` in `watchdog.py` |
| Music of the bulletin | the one MP3 in `bgm/` and the `BGM_*` cut points in `render_bulletin.py`, which are measured for it |

More about the reel: [`shorts/README.md`](shorts/README.md).

## Tests

```bash
.venv/bin/python -m unittest discover -s tests
.venv/bin/python -m unittest discover -s news_24h/tests
cd shorts && ../.venv/bin/python -m pytest -q
```

## How a bulletin travels

1. `daily-bulletin.yml` with `desk=codex` scrapes, checks the files, and stores the material as `dossier.tgz` in the release `bulletin-<id>`. Git keeps only the day's story list (`facts/breaking_24h_segmented.json`), so that the next three days do not repeat a story.
2. `generate.py` fetches it, ChatGPT writes `production/written.json`, the checks answer until it passes, and the dossier goes back into the release.
3. `daily-bulletin.yml` with `date=<id>` voices and renders it, and adds the video, title, description and thumbnail to the release.

`production/storyboard.json` is the contract between script, voice and picture: a list of beats with `narration_text_ne`, `visual_type`, `asset_ref`, lower thirds and `audio_cue`. Field names keep an old `_ne` suffix; the text is English.

| Problem | Do |
|---|---|
| A build failed | `gh run view <run> --log-failed` |
| `edge-tts failed` | The voice service was busy: `python3 generate.py long --redo <id>` |
| Voice fine, render failed | `gh workflow run daily-bulletin.yml -f date=<id> -f audio_run=<run>` |
| The render runs out of memory | Keep it on `ubuntu-24.04`: ffmpeg 8.0 on newer images needs 15 GB |

## Before you publish

The watchdog uploads without waiting for you. When you upload by hand, read `CODEX_REVIEW.md` and watch the video. Clips and photos belong to their publishers; a credit is not permission. Set YouTube's *Altered or synthetic content* to **Yes**, because the voices are synthetic. Everything in this repository and its releases is public.
